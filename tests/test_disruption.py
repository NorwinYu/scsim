"""Disruption tests: discrete stops, propagation, and recovery.

Continuous noise and a discrete outage are different animals. Noise shifts the
distribution of outcomes; a stop produces a *duration* — how long the customer
waits, and how long the chain takes to settle afterwards. These tests pin both.
"""

from __future__ import annotations

import json

import pytest

from scsim.core import Model
from scsim.domains.supply import ScenarioSpec, SpecError, build_model


def _spec(*, stage="Factory", start=8, weeks=4, factor=0.0, demand=6) -> ScenarioSpec:
    document = ScenarioSpec.default().to_dict()
    document["demand"] = {
        "base": demand,
        "peak": demand,
        "shock_length": 1,
        "auto_shock_week": 0,
    }
    document["disruptions"] = [
        {"stage": stage, "start": start, "weeks": weeks, "factor": factor}
    ]
    return ScenarioSpec.from_dict(document)


def _run(spec: ScenarioSpec, ticks: int = 30) -> Model:
    model = build_model(spec)
    model.demand_fn = lambda t: spec.demand.base
    model.run(ticks)
    return model


# --------------------------------------------------------------------------- #
# Availability windows
# --------------------------------------------------------------------------- #
def test_availability_is_one_outside_the_window() -> None:
    model = _run(_spec(start=8, weeks=4), ticks=20)
    factory = model["Factory"]
    assert factory.availability(7) == 1.0
    assert factory.availability(20) == 1.0


def test_availability_drops_to_the_declared_factor_inside() -> None:
    model = _run(_spec(start=8, weeks=4, factor=0.0), ticks=20)
    factory = model["Factory"]
    assert all(factory.availability(tick) == 0.0 for tick in range(8, 12))


def test_partial_disruption_keeps_some_throughput() -> None:
    model = _run(_spec(start=8, weeks=4, factor=0.4), ticks=20)
    assert model["Factory"].availability(9) == pytest.approx(0.4)


def test_overlapping_windows_compound() -> None:
    model = Model()
    from scsim.domains.supply.nodes import SupplyNode

    node = SupplyNode(model, "N", lead_time=1, outages=[(0, 10, 0.5), (5, 15, 0.5)])
    assert node.availability(2) == pytest.approx(0.5)
    assert node.availability(7) == pytest.approx(0.25)  # both windows active


# --------------------------------------------------------------------------- #
# Behaviour during a stop
# --------------------------------------------------------------------------- #
def test_a_stopped_stage_ships_nothing() -> None:
    model = _run(_spec(start=8, weeks=4), ticks=14)
    ships = model.series("ship", "Factory")
    assert all(value == 0 for value in ships[8:12])


def test_a_stopped_stage_does_not_order_either() -> None:
    """Otherwise the chain is replenished from nowhere while the plant is down."""
    model = _run(_spec(start=8, weeks=4), ticks=14)
    orders = model.series("order", "Factory")
    assert all(value == 0 for value in orders[8:12])


def test_disruption_propagates_to_the_customer() -> None:
    """The whole point: a stop upstream must eventually reach the end customer."""
    with_outage = _run(_spec(stage="Supplier", start=10, weeks=6), ticks=32)
    without = _run(_spec(stage="Supplier", start=10, weeks=6), ticks=32)

    disrupted_backlog = max(with_outage.series("backlog", "Retail")[10:])
    # sanity: the clean arm is the same scenario with the outage removed below
    baseline_doc = _spec(stage="Supplier", start=10, weeks=6).to_dict()
    baseline_doc["disruptions"] = []
    baseline = _run(ScenarioSpec.from_dict(baseline_doc), ticks=32)
    clean_backlog = max(baseline.series("backlog", "Retail")[10:])

    assert disrupted_backlog > clean_backlog
    assert disrupted_backlog > 0
    assert without is not None  # both runs completed


def test_the_chain_settles_back_near_its_baseline() -> None:
    """Recovery means returning to the steady state, not to zero.

    This chain carries a small permanent backlog at the customer even with no
    disruption, so "backlog reaches zero" would be the wrong assertion. The
    honest one is that the excursion ends and the level returns to where it
    started.
    """
    base_doc = _spec(stage="Supplier", start=10, weeks=4).to_dict()
    clean_doc = {**base_doc, "disruptions": []}

    clean = _run(ScenarioSpec.from_dict(clean_doc), ticks=40)
    disrupted = _run(ScenarioSpec.from_dict(base_doc), ticks=40)

    baseline = clean.series("backlog", "Retail")
    shaken = disrupted.series("backlog", "Retail")

    assert max(shaken[10:]) > max(baseline[10:]) + 5, "the outage left no trace"
    assert shaken[-1] <= baseline[-1] + 2, "the chain never settled back"


# --------------------------------------------------------------------------- #
# Specification
# --------------------------------------------------------------------------- #
def test_spec_rejects_an_unknown_stage() -> None:
    document = ScenarioSpec.default().to_dict()
    document["disruptions"] = [{"stage": "Nowhere", "start": 3, "weeks": 2}]
    with pytest.raises(SpecError) as excinfo:
        ScenarioSpec.from_dict(document)
    assert "disruptions" in excinfo.value.field_path


def test_spec_rejects_a_negative_start() -> None:
    document = ScenarioSpec.default().to_dict()
    document["disruptions"] = [{"stage": "Factory", "start": -1, "weeks": 2}]
    with pytest.raises(SpecError):
        ScenarioSpec.from_dict(document)


def test_spec_rejects_a_zero_length_window() -> None:
    document = ScenarioSpec.default().to_dict()
    document["disruptions"] = [{"stage": "Factory", "start": 3, "weeks": 0}]
    with pytest.raises(SpecError):
        ScenarioSpec.from_dict(document)


def test_spec_rejects_a_factor_above_one() -> None:
    document = ScenarioSpec.default().to_dict()
    document["disruptions"] = [{"stage": "Factory", "start": 3, "weeks": 2, "factor": 1.5}]
    with pytest.raises(SpecError):
        ScenarioSpec.from_dict(document)


def test_disruptions_survive_a_round_trip() -> None:
    spec = _spec(stage="Wholesale", start=6, weeks=3, factor=0.25)
    restored = ScenarioSpec.from_dict(spec.to_dict())
    item = restored.disruptions[0]
    assert (item.stage, item.start, item.weeks, item.factor) == ("Wholesale", 6, 3, 0.25)


def test_spec_without_disruptions_is_unchanged() -> None:
    spec = ScenarioSpec.default()
    assert spec.disruptions == []
    assert spec.to_dict()["disruptions"] == []
