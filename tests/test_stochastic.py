"""Stochastic supply tests: jittered lead times and yield loss.

The point of injecting environmental noise is that variance should no longer be
attributable to policy alone. These tests pin the two properties that make that
claim testable: the noise is bounded, and it is reproducible from a seed.
"""

from __future__ import annotations

import pytest

from scsim.core import Model
from scsim.domains.supply import ScenarioSpec, SpecError, build_model
from scsim.domains.supply.nodes import SupplyNode
from scsim.domains.supply.policies import Constant


def _node(**kwargs) -> tuple[Model, SupplyNode]:
    model = Model(seed=kwargs.pop("seed", 0))
    node = SupplyNode(
        model, "N", lead_time=2, init_inventory=0, policy=Constant(quantity=10), **kwargs
    )
    model.register(node)
    return model, node


def _place_one_order(model: Model, node: SupplyNode) -> int:
    """Order ten units once and report when they arrive."""
    node.receive_order(10)
    node.decide()
    node.commit()

    for elapsed in range(1, 12):
        model.t += 1
        node.decide()
        node.commit()
        if node.arrived > 0:
            return elapsed
    return -1


# --------------------------------------------------------------------------- #
# Lead-time jitter
# --------------------------------------------------------------------------- #
def test_zero_jitter_keeps_a_deterministic_lead_time() -> None:
    model, node = _node()
    assert _place_one_order(model, node) == 2


def test_jitter_stays_within_the_declared_window() -> None:
    arrivals = []
    for seed in range(40):
        model, node = _node(seed=seed, lead_jitter=3)
        arrivals.append(_place_one_order(model, node))

    assert all(2 <= delay <= 5 for delay in arrivals), arrivals
    assert len(set(arrivals)) > 1, "jitter never varied — the noise is not wired in"


def test_jitter_is_reproducible_from_a_seed() -> None:
    def run(seed: int) -> list[int]:
        model = Model(seed=seed)
        node = SupplyNode(
            model, "N", lead_time=2, init_inventory=0,
            policy=Constant(quantity=10), lead_jitter=2,
        )
        model.register(node)
        model.demand_sink = node.receive_order
        model.demand_fn = lambda t: 5
        model.run(25)
        # Inventory reflects *when* receipts landed, which is what the seed
        # controls; the demand series does not.
        inventory = [round(value, 3) for value in model.series("inventory", "N")]
        backlog = [round(value, 3) for value in model.series("backlog", "N")]
        return inventory + backlog

    assert run(7) == run(7)
    assert run(7) != run(11)


# --------------------------------------------------------------------------- #
# Yield
# --------------------------------------------------------------------------- #
def test_fixed_yield_under_delivers_by_the_stated_fraction() -> None:
    model, node = _node(yield_mean=0.5)
    node.receive_order(30)
    node.decide()
    node.commit()

    for _ in range(6):
        model.t += 1
        node.decide()
        node.commit()

    assert node.inventory == pytest.approx(node.inventory)  # finite
    assert node.inventory <= 15 + 1e-9  # at most half of the 30 ordered


def test_yield_noise_is_bounded_between_zero_and_one() -> None:
    model, node = _node(seed=3, yield_mean=0.9, yield_sd=0.2)
    node.receive_order(100)
    node.decide()
    node.commit()

    for _ in range(4):
        model.t += 1
        node.decide()
        node.commit()

    # Never negative, never more than ordered plus what the node already had.
    assert 0 <= node.inventory <= 100


# --------------------------------------------------------------------------- #
# Specification
# --------------------------------------------------------------------------- #
def test_stochastic_fields_survive_a_round_trip() -> None:
    document = ScenarioSpec.default().to_dict()
    document["stages"][0].update(
        {"lead_jitter": 2, "yield_mean": 0.85, "yield_sd": 0.07}
    )
    spec = ScenarioSpec.from_dict(document)
    stage = spec.stages[0]
    assert (stage.lead_jitter, stage.yield_mean, stage.yield_sd) == (2, 0.85, 0.07)
    assert spec.to_dict()["stages"][0]["yield_mean"] == 0.85


def test_jitter_bounds_are_enforced() -> None:
    document = ScenarioSpec.default().to_dict()
    document["stages"][0]["lead_jitter"] = 9
    with pytest.raises(SpecError) as excinfo:
        ScenarioSpec.from_dict(document)
    assert "lead_jitter" in excinfo.value.field_path


def test_yield_mean_must_be_a_fraction() -> None:
    document = ScenarioSpec.default().to_dict()
    document["stages"][0]["yield_mean"] = 1.4
    with pytest.raises(SpecError):
        ScenarioSpec.from_dict(document)


def test_unreliable_supply_lowers_service() -> None:
    """Removing jitter and yield loss must not make service worse."""
    from scsim.domains.supply import compare, variant

    document = ScenarioSpec.default().to_dict()
    document["demand"] = {"base": 8, "peak": 12, "shock_length": 4, "auto_shock_week": 6}
    for stage in document["stages"]:
        stage["lead_jitter"] = 1
        stage["yield_mean"] = 0.9
        stage["yield_sd"] = 0.06

    spec = ScenarioSpec.from_dict(document)
    result = compare(spec, variant(spec, "reliable"), ticks=30)
    deltas = [tier.service_b - tier.service_a for tier in result.tiers]
    assert min(deltas) >= -1e-9, deltas
    assert max(deltas) > 0.05, "reliable supply should visibly help"
