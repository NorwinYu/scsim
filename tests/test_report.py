"""Report tests: reproducibility, format integrity, and the caveats it carries."""

from __future__ import annotations

import csv
import io
import json

import pytest

from scsim.domains.supply import ScenarioSpec, build_report, compare, variant


def _spec() -> ScenarioSpec:
    return ScenarioSpec.from_dict(
        {
            "name": "Report fixture",
            "activation": "sync",
            "demand": {"base": 6, "peak": 11, "shock_length": 4, "auto_shock_week": 6},
            "stages": [
                {"id": "Retail", "kind": "retailer", "lead_time": 2, "init_inventory": 20},
                {"id": "Factory", "kind": "factory", "lead_time": 2, "init_inventory": 20, "capacity": 7},
                {"id": "Supplier", "kind": "supplier", "lead_time": 2, "init_inventory": 30},
            ],
        }
    )


def test_report_carries_a_reproducible_digest() -> None:
    first = build_report(_spec(), ticks=12)
    second = build_report(ScenarioSpec.from_dict(_spec().to_dict()), ticks=12)
    assert first.scenario_digest == second.scenario_digest


def test_different_scenarios_have_different_digests() -> None:
    a = build_report(_spec(), ticks=12)
    b = build_report(variant(_spec(), "no_capacity"), ticks=12)
    assert a.scenario_digest != b.scenario_digest


def test_json_round_trips_and_is_complete() -> None:
    report = build_report(_spec(), ticks=10)
    payload = json.loads(report.to_json())

    assert payload["ticks"] == 10
    assert payload["scenario"]["name"] == "Report fixture"
    assert len(payload["demand"]) == 10
    assert set(payload["series"]) == {"Retail", "Factory", "Supplier"}
    for columns in payload["series"].values():
        assert set(columns) >= {"order", "ship", "inventory", "backlog"}


def test_csv_is_tidy_one_row_per_stage_per_week() -> None:
    report = build_report(_spec(), ticks=8)
    rows = list(csv.DictReader(io.StringIO(report.to_csv())))

    assert len(rows) == 8 * 3
    assert rows[0]["week"] == "0"
    assert {row["stage"] for row in rows} == {"Retail", "Factory", "Supplier"}
    # every stage appears exactly once per week
    per_week = [row for row in rows if row["week"] == "3"]
    assert len(per_week) == 3


def test_markdown_states_the_metric_caveat() -> None:
    text = build_report(_spec(), ticks=10).to_markdown()
    assert "service" in text and "fill" in text
    assert "temporary" in text  # the caveat that fill hides outages


def test_markdown_includes_a_capacity_note() -> None:
    text = build_report(_spec(), ticks=10).to_markdown()
    assert "capacity ceilings on" in text
    assert "Factory" in text


def test_comparison_section_appears_only_when_requested() -> None:
    plain = build_report(_spec(), ticks=10)
    assert "## Comparison" not in plain.to_markdown()

    spec = _spec()
    enriched = build_report(
        spec, ticks=10, comparison=compare(spec, variant(spec, "no_capacity"), ticks=10)
    )
    assert "## Comparison" in enriched.to_markdown()
    assert enriched.to_dict()["comparison"] is not None


def test_report_is_deterministic_apart_from_the_timestamp() -> None:
    """Same scenario, same horizon, same numbers — every time."""
    first = build_report(_spec(), ticks=12).to_dict()
    second = build_report(_spec(), ticks=12).to_dict()
    first.pop("generated_at")
    second.pop("generated_at")
    assert first == second


def test_amplification_is_reported_for_each_stage() -> None:
    payload = build_report(_spec(), ticks=14).to_dict()
    amplification = payload["summary"]["amplification"]
    assert set(amplification) == {"Retail", "Factory", "Supplier"}
    assert all(value is None or value >= 0 for value in amplification.values())


@pytest.mark.parametrize("ticks", [1, 5, 40])
def test_report_handles_short_and_long_horizons(ticks: int) -> None:
    report = build_report(_spec(), ticks=ticks)
    assert report.ticks == ticks
    assert len(report.demand) == ticks
    csv_rows = list(csv.DictReader(io.StringIO(report.to_csv())))
    assert len(csv_rows) == ticks * 3


def test_report_records_the_scheduled_events() -> None:
    """A dip in the series is unreadable without the schedule that caused it."""
    document = _spec().to_dict()
    document["disruptions"] = [
        {"stage": "Factory", "start": 4, "weeks": 3, "factor": 0.0},
        {"stage": "Supplier", "start": 10, "weeks": 2, "factor": 0.4},
    ]
    text = build_report(ScenarioSpec.from_dict(document), ticks=16).to_markdown()

    assert "## Schedule" in text
    assert "week 4–6" in text and "Factory" in text
    assert "full stop" in text
    assert "40% throughput" in text


def test_report_omits_the_schedule_when_nothing_is_scheduled() -> None:
    document = _spec().to_dict()
    document["disruptions"] = []
    document["demand"]["auto_shock_week"] = 0
    text = build_report(ScenarioSpec.from_dict(document), ticks=12).to_markdown()
    assert "## Schedule" not in text


def test_report_mentions_a_demand_surge() -> None:
    document = _spec().to_dict()
    document["disruptions"] = []
    document["demand"]["auto_shock_week"] = 5
    document["demand"]["shock_length"] = 3
    text = build_report(ScenarioSpec.from_dict(document), ticks=14).to_markdown()
    assert "demand surge" in text


def test_report_embeds_a_sensitivity_table() -> None:
    from scsim.domains.supply import default_grid, sweep

    spec = _spec()
    grid = default_grid(spec, "capacity", steps=5)
    sensitivity = sweep(spec, "capacity", grid, ticks=16)

    report = build_report(spec, ticks=16, sweep=sensitivity)
    text = report.to_markdown()

    assert "## Sensitivity — capacity" in text
    assert "Lowest total cost at" in text
    assert report.to_dict()["sweep"] is not None
    # every grid point appears in the table
    for point in sensitivity.points:
        assert f"| {point.value:g} |" in text


def test_report_without_a_sweep_has_no_sensitivity_section() -> None:
    text = build_report(_spec(), ticks=10).to_markdown()
    assert "## Sensitivity" not in text


def test_default_grid_brackets_the_current_setting() -> None:
    """A grid that starts and ends at the optimum teaches nothing."""
    from scsim.domains.supply import default_grid

    document = _spec().to_dict()
    document["stages"][1]["capacity"] = 7
    spec = ScenarioSpec.from_dict(document)

    grid = default_grid(spec, "capacity", steps=6)
    assert grid[0] < 7 < grid[-1]
    assert grid == sorted(grid)

    stock = default_grid(spec, "safety_stock", steps=5)
    assert stock[0] == 0.0 and stock[-1] > 4.0
