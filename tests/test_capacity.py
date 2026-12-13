"""Capacity-constraint tests.

The property worth protecting is the counter-intuitive one: when the bottleneck
is throughput rather than stock, **inventory and backlog rise together**. A node
piles up goods it cannot move while its customers wait.
"""

from __future__ import annotations

import pytest

from scsim.domains.supply import ScenarioSpec, SpecError, build_model, summary
from scsim.core import Model
from scsim.domains.supply.nodes import SupplyNode
from scsim.domains.supply.policies import Constant, OrderUpTo


def _node(capacity, *, inventory=100, lead_time=1) -> tuple[Model, SupplyNode]:
    model = Model()
    node = SupplyNode(
        model,
        "N",
        lead_time=lead_time,
        init_inventory=inventory,
        capacity=capacity,
        policy=Constant(quantity=0),
    )
    model.register(node)
    return model, node


def test_capacity_limits_shipments() -> None:
    model, node = _node(3)
    node.receive_order(10)
    node.decide()
    node.commit()
    assert node.ship_out == 3
    assert node.backlog_total == 7


def test_unconstrained_node_ships_everything_it_has() -> None:
    model, node = _node(None)
    node.receive_order(10)
    node.decide()
    node.commit()
    assert node.ship_out == 10
    assert node.backlog_total == 0


def test_zero_capacity_ships_nothing() -> None:
    model, node = _node(0)
    node.receive_order(5)
    node.decide()
    node.commit()
    assert node.ship_out == 0
    assert node.backlog_total == 5


def test_inventory_and_backlog_rise_together_at_a_bottleneck() -> None:
    """A throughput ceiling piles up stock *and* unfilled orders at once."""
    model, node = _node(2, inventory=0)
    node.policy = Constant(quantity=5)  # keep replenishing faster than shipping

    for _ in range(6):
        node.receive_order(5)
        node.decide()
        node.commit()
        model.t += 1

    assert node.inventory > 0
    assert node.backlog_total > 0


def test_capacity_is_applied_before_allocation() -> None:
    """Two customers share the ceiling; neither is promised stock that cannot move."""
    model = Model()
    node = SupplyNode(
        model,
        "N",
        lead_time=1,
        init_inventory=100,
        capacity=4,
        policy=Constant(quantity=0),
    )
    model.register(node)

    node.receive_order(10, customer="A")
    node.receive_order(10, customer="B")
    node.decide()
    node.commit()

    assert node.ship_out == 4
    assert node.backlog_total == 16
    # fair share: both customers are equally short, not one served and one starved
    assert node.backlog["A"] == pytest.approx(node.backlog["B"])


def test_capacity_hit_rate_is_reported() -> None:
    document = ScenarioSpec.default().to_dict()
    document["stages"][1]["capacity"] = 2
    model = build_model(ScenarioSpec.from_dict(document))
    model.demand_fn = lambda t: 8
    model.run(10)

    row = next(r for r in summary(model)["tiers"] if r["id"] == "Wholesale")
    assert row["capacity_hit_rate"] is not None
    assert 0.0 <= row["capacity_hit_rate"] <= 1.0


def test_capacity_omitted_stays_none() -> None:
    spec = ScenarioSpec.default()
    assert all(stage.capacity is None for stage in spec.stages)


def test_spec_rejects_negative_capacity() -> None:
    document = ScenarioSpec.default().to_dict()
    document["stages"][0]["capacity"] = -1
    with pytest.raises(SpecError) as excinfo:
        ScenarioSpec.from_dict(document)
    assert "capacity" in excinfo.value.field_path


def test_capacity_survives_spec_round_trip() -> None:
    document = ScenarioSpec.default().to_dict()
    document["stages"][2]["capacity"] = 7
    spec = ScenarioSpec.from_dict(document)
    assert spec.stages[2].capacity == 7
    assert spec.to_dict()["stages"][2]["capacity"] == 7
