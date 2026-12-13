"""Domain tests: lead-time accounting, policy behaviour, bullwhip reproduction."""

from __future__ import annotations

import pytest

from scsim.domains.supply import (
    Constant,
    MovingAverage,
    NodeKind,
    OrderUpTo,
    ScenarioSpec,
    SpecError,
    SupplyNode,
    SS,
    amplification,
    build_model,
    bullwhip,
    summary,
)
from scsim.core import Model


# --------------------------------------------------------------------------- #
# Policies
# --------------------------------------------------------------------------- #
def test_moving_average_lags_a_step_change() -> None:
    forecaster = MovingAverage(window=4)
    history = [4, 4, 4, 4, 8]
    assert forecaster.predict(history) == pytest.approx(5.0)
    assert forecaster.predict(history) < 8.0  # lag is the point


def test_order_up_to_gain_equals_lead_time_plus_one() -> None:
    policy = OrderUpTo(safety_stock=0)
    low = policy.order(forecast=10.0, position=0.0, lead_time=1)
    high = policy.order(forecast=11.0, position=0.0, lead_time=1)
    assert high - low == 1 + 1  # one extra unit of forecast -> (L+1) units ordered


def test_ss_policy_orders_only_below_threshold() -> None:
    policy = SS(s=10, S=30)
    assert policy.order(forecast=0, position=25, lead_time=2) == 0
    assert policy.order(forecast=0, position=5, lead_time=2) == 25


# --------------------------------------------------------------------------- #
# Node timing
# --------------------------------------------------------------------------- #
def test_order_arrives_exactly_after_lead_time() -> None:
    """An order placed in tick t must land in tick t + lead_time."""
    model = Model()
    node = SupplyNode(model, "N", lead_time=2, init_inventory=0, policy=OrderUpTo(safety_stock=0))
    model.register(node)

    # Receipts are dated against the model clock, so a manually driven node
    # must advance it explicitly — exactly what Model.step does.
    node.receive_order(10)          # tick 0: demand 10, no stock -> order 10
    node.decide()
    node.commit()
    assert node.order_out == 10
    model.t += 1

    # tick 1: the order must still be in transit
    node.decide()
    node.commit()
    assert node.arrived == 0
    model.t += 1

    # tick 2: it lands
    node.decide()
    node.commit()
    assert node.arrived == 10


def test_backlog_accumulates_when_stock_is_short() -> None:
    model = Model()
    node = SupplyNode(model, "N", lead_time=1, init_inventory=0, policy=Constant(quantity=0))
    model.register(node)

    node.receive_order(5)
    node.decide()
    node.commit()

    assert node.backlog_total == 5
    assert node.ship_out == 0


# --------------------------------------------------------------------------- #
# Bullwhip reproduction
# --------------------------------------------------------------------------- #
def test_bullwhip_amplifies_upstream() -> None:
    """The reference scenario must show monotonic amplification.

    This is the property the whole framework exists to demonstrate; if it
    regresses, the demo is silently lying to the user.
    """
    spec = ScenarioSpec.default()
    model = build_model(spec)
    model.demand_fn = lambda t: 8 if 8 <= t < 12 else 4
    model.run(20)

    amp = amplification(model)
    values = [amp[stage.id] for stage in spec.stages]

    assert values[0] >= 1.0
    assert values == sorted(values), f"amplification not monotonic: {values}"
    assert values[-1] > 2.0, f"upstream amplification too weak: {values[-1]:.2f}"


def test_bullwhip_coefficient_exceeds_one_upstream() -> None:
    spec = ScenarioSpec.default()
    model = build_model(spec)
    model.demand_fn = lambda t: 8 if 8 <= t < 12 else 4
    model.run(20)

    demand = model.series("demand", "Retail")
    supplier_orders = model.series("order", "Supplier")
    coefficient = bullwhip(supplier_orders, demand)

    assert coefficient > 1.0


def test_async_activation_dampens_amplification() -> None:
    """Switching activation order must change the emergent result.

    If this passes trivially, the two-phase design is not actually connected
    to the outcome and the distinction is decorative.
    """
    def run(activation: str) -> float:
        spec = ScenarioSpec.default()
        spec.activation = activation
        model = build_model(spec)
        model.demand_fn = lambda t: 8 if 8 <= t < 12 else 4
        model.run(20)
        return amplification(model)["Supplier"]

    assert run("sync") != run("async")


# --------------------------------------------------------------------------- #
# Scenario specification
# --------------------------------------------------------------------------- #
def test_spec_round_trips_through_dict() -> None:
    spec = ScenarioSpec.default()
    restored = ScenarioSpec.from_dict(spec.to_dict())
    assert restored.to_dict() == spec.to_dict()


def test_spec_rejects_duplicate_ids() -> None:
    document = ScenarioSpec.default().to_dict()
    document["stages"][1]["id"] = document["stages"][0]["id"]
    with pytest.raises(SpecError) as excinfo:
        ScenarioSpec.from_dict(document)
    assert "duplicate" in str(excinfo.value)


def test_spec_rejects_short_chain() -> None:
    document = ScenarioSpec.default().to_dict()
    document["stages"] = document["stages"][:1]
    with pytest.raises(SpecError):
        ScenarioSpec.from_dict(document)


def test_spec_rejects_unknown_policy() -> None:
    document = ScenarioSpec.default().to_dict()
    document["stages"][0]["policy"]["name"] = "does_not_exist"
    spec = ScenarioSpec.from_dict(document)  # validation of names happens at build time
    with pytest.raises(KeyError):
        build_model(spec)


def test_moved_stage_reorders_the_chain() -> None:
    spec = ScenarioSpec.default()
    moved = spec.moved_stage(0, 2)
    assert moved.stages[2].id == spec.stages[0].id
    assert len(moved.stages) == len(spec.stages)


def test_summary_is_json_safe() -> None:
    import json

    spec = ScenarioSpec.default()
    model = build_model(spec)
    model.run(10)
    json.dumps(summary(model))  # must not raise
