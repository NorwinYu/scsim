"""Comparison tests: fairness of the shared signal, and variant behaviour."""

from __future__ import annotations

import json

import pytest

from scsim.domains.supply import (
    ScenarioSpec,
    compare,
    variant,
)
from scsim.domains.supply.spec import DemandSpec


# --------------------------------------------------------------------------- #
# The demand signal
# --------------------------------------------------------------------------- #
def test_demand_series_positions_the_surge() -> None:
    demand = DemandSpec(base=4, peak=9, shock_length=3, auto_shock_week=5)
    values = demand.series(10)
    assert values == [4, 4, 4, 4, 4, 9, 9, 9, 4, 4]


def test_demand_series_without_a_surge_is_flat() -> None:
    values = DemandSpec(base=6, peak=6, auto_shock_week=0).series(5)
    assert values == [6] * 5


# --------------------------------------------------------------------------- #
# Comparison mechanics
# --------------------------------------------------------------------------- #
def test_identical_scenarios_produce_zero_deltas() -> None:
    spec = ScenarioSpec.default()
    result = compare(spec, ScenarioSpec.from_dict(spec.to_dict()), ticks=20)
    for tier in result.tiers:
        assert tier.service_b == pytest.approx(tier.service_a)
        assert (tier.bullwhip_b or 0) == pytest.approx(tier.bullwhip_a or 0)


def test_both_arms_replay_the_same_signal() -> None:
    spec = ScenarioSpec.default()
    result = compare(spec, variant(spec, "async"), ticks=18)
    assert len(result.demand) == 18
    # every tier series has one entry per tick, for both arms
    for series in result.orders_a.values():
        assert len(series) == 18
    for series in result.orders_b.values():
        assert len(series) == 18


def test_comparison_is_json_safe() -> None:
    spec = ScenarioSpec.default()
    payload = compare(spec, variant(spec, "long_lead"), ticks=12).as_dict()
    json.dumps(payload)  # must not raise


def test_delta_is_b_minus_a() -> None:
    spec = ScenarioSpec.default()
    result = compare(spec, variant(spec, "long_lead"), ticks=24)
    for row in result.as_dict()["tiers"]:
        if row["service_delta"] is None:
            continue
        assert row["service_delta"] == pytest.approx(
            row["service_b"] - row["service_a"], abs=1e-3
        )


# --------------------------------------------------------------------------- #
# Variants
# --------------------------------------------------------------------------- #
def _capacity_spec() -> ScenarioSpec:
    document = ScenarioSpec.default().to_dict()
    document["name"] = "capped"
    for stage in document["stages"]:
        stage["capacity"] = 6
    document["demand"] = {"base": 8, "peak": 14, "shock_length": 4, "auto_shock_week": 6}
    return ScenarioSpec.from_dict(document)


def test_no_capacity_variant_removes_every_ceiling() -> None:
    derived = variant(_capacity_spec(), "no_capacity")
    assert all(stage.capacity is None for stage in derived.stages)


def test_variant_does_not_mutate_the_original() -> None:
    base = _capacity_spec()
    variant(base, "no_capacity")
    assert all(stage.capacity == 6 for stage in base.stages)


def test_removing_capacity_improves_service() -> None:
    """The constrained arm must be the worse one — that is the whole point."""
    base = _capacity_spec()
    result = compare(base, variant(base, "no_capacity"), ticks=30)
    factory = next(tier for tier in result.tiers if tier.aid == "Factory")
    assert factory.service_b > factory.service_a


def test_longer_lead_time_does_not_improve_service() -> None:
    base = _capacity_spec()
    result = compare(base, variant(base, "long_lead"), ticks=30)
    deltas = [tier.service_b - tier.service_a for tier in result.tiers]
    assert min(deltas) <= 0


def test_unknown_variant_raises() -> None:
    with pytest.raises(ValueError):
        variant(ScenarioSpec.default(), "does_not_exist")


def test_variant_round_trips_through_a_document() -> None:
    derived = variant(ScenarioSpec.default(), "sequential")
    assert all(stage.fulfilment.name == "sequential" for stage in derived.stages)
    ScenarioSpec.from_dict(derived.to_dict())  # must validate
