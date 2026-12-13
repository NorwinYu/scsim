"""Sweep tests: parameter addressing, cost arithmetic, and curve shape."""

from __future__ import annotations

import json

import pytest

from scsim.domains.supply import (
    CostModel,
    ScenarioSpec,
    linspace,
    sweep,
)
from scsim.domains.supply.sweep import apply_parameter


# --------------------------------------------------------------------------- #
# Grid
# --------------------------------------------------------------------------- #
def test_linspace_is_inclusive_of_both_ends() -> None:
    grid = linspace(0, 10, 5)
    assert grid == [0.0, 2.5, 5.0, 7.5, 10.0]


def test_linspace_handles_a_single_step() -> None:
    assert linspace(3, 9, 1) == [3.0]


# --------------------------------------------------------------------------- #
# Parameter addressing
# --------------------------------------------------------------------------- #
def _spec() -> ScenarioSpec:
    document = ScenarioSpec.default().to_dict()
    for index, stage in enumerate(document["stages"]):
        stage["capacity"] = 6 + index
    return ScenarioSpec.from_dict(document)


def test_bare_knob_applies_to_every_stage() -> None:
    varied = apply_parameter(_spec(), "capacity", 9)
    assert all(stage.capacity == 9 for stage in varied.stages)


def test_indexed_knob_applies_to_one_stage() -> None:
    varied = apply_parameter(_spec(), "stages[1].capacity", 12)
    assert varied.stages[1].capacity == 12
    assert varied.stages[0].capacity == 6


def test_demand_knob_is_addressable() -> None:
    varied = apply_parameter(_spec(), "demand.base", 11)
    assert varied.demand.base == 11


def test_unknown_parameter_raises() -> None:
    with pytest.raises(ValueError):
        apply_parameter(_spec(), "does_not_exist", 1)


def test_out_of_range_stage_index_raises() -> None:
    with pytest.raises(ValueError):
        apply_parameter(_spec(), "stages[9].capacity", 1)


def test_patching_never_mutates_the_source() -> None:
    spec = _spec()
    apply_parameter(spec, "capacity", 99)
    assert [stage.capacity for stage in spec.stages] == [6, 7, 8, 9, 10]


# --------------------------------------------------------------------------- #
# Costs
# --------------------------------------------------------------------------- #
def test_cost_model_sums_three_components() -> None:
    model = CostModel(holding_per_unit=1, stockout_per_unit=10, capacity_per_unit=2)
    total = model.total(inventory_mean=5, backlog_mean=3, capacity_total=4)
    assert total == pytest.approx(5 + 30 + 8)


def test_sweep_reports_component_costs_per_point() -> None:
    result = sweep(_spec(), "capacity", [6, 12], ticks=12)
    for point in result.points:
        assert point.total_cost == pytest.approx(
            point.holding_cost + point.stockout_cost + point.capacity_cost, abs=1e-6
        )


# --------------------------------------------------------------------------- #
# Curve shape
# --------------------------------------------------------------------------- #
def test_capacity_sweep_has_an_interior_optimum() -> None:
    """Buying capacity costs money and prevents stockouts; the curve must bend.

    This is the property the feature exists to show. If it regresses, the UI is
    drawing a straight line and calling it a trade-off.
    """
    result = sweep(_spec(), "capacity", linspace(2, 26, 10), ticks=24)
    best = result.best
    assert best is not None

    first = result.points[0]
    last = result.points[-1]
    assert best.value > first.value, "optimum sits at the bottom of the range"
    assert best.total_cost < last.total_cost, "cost must rise again past the optimum"


def test_more_capacity_never_reduces_service() -> None:
    result = sweep(_spec(), "capacity", [4, 8, 12, 16], ticks=24)
    services = [point.service_mean for point in result.points]
    assert services == sorted(services)


def test_sweep_is_deterministic() -> None:
    first = sweep(_spec(), "capacity", [6, 10], ticks=12).as_dict()
    second = sweep(_spec(), "capacity", [6, 10], ticks=12).as_dict()
    assert first == second


def test_demand_knob_moves_the_signal_it_sweeps() -> None:
    """Sweeping demand must change the demand — otherwise the curve is flat."""
    spec = _spec()
    result = sweep(spec, "demand.base", [4, 8, 12], ticks=20)
    backlogs = [point.backlog_mean for point in result.points]
    assert len(set(round(value, 3) for value in backlogs)) > 1


def test_sweep_matches_a_manual_replay() -> None:
    """One grid point must equal an equivalent hand-rolled run, exactly.

    If the sweep quietly used a different signal or horizon, this is where it
    would show up.
    """
    from scsim.domains.supply import build_model, summary

    spec = _spec()
    signal = spec.demand.series(20)

    varied = apply_parameter(spec, "capacity", 10)
    model = build_model(varied)
    model.set_demand_series(signal)
    model.run(len(signal))
    rows = summary(model, demand=signal)["tiers"]
    manual_inventory = sum(row["inventory_mean"] for row in rows) / len(rows)

    point = sweep(spec, "capacity", [10], ticks=20).points[0]
    assert point.inventory_mean == pytest.approx(manual_inventory, abs=1e-6)
    assert point.service_mean == pytest.approx(
        sum(row["service_level"] for row in rows) / len(rows), abs=1e-6
    )


def test_sweep_is_json_safe() -> None:
    payload = sweep(_spec(), "capacity", [6, 10], ticks=10).as_dict()
    json.dumps(payload)


def test_empty_grid_is_reported_as_an_error() -> None:
    result = sweep(_spec(), "capacity", [], ticks=10)
    assert result.error == "empty value grid"
    assert result.best is None
