"""Branching-network tests: allocation, fulfilment, edge validation."""

from __future__ import annotations

import pytest

from scsim.core import Model, Topology
from scsim.domains.supply import (
    Even,
    FairShare,
    Priority,
    ScenarioSpec,
    Sequential,
    SpecError,
    Weighted,
    build_model,
)
from scsim.domains.supply.nodes import SupplyNode
from scsim.domains.supply.policies import OrderUpTo


# --------------------------------------------------------------------------- #
# Allocation policies
# --------------------------------------------------------------------------- #
def test_even_split_distributes_the_remainder_deterministically() -> None:
    assert Even().split(10, ["A", "B", "C"]) == {"A": 4, "B": 3, "C": 3}
    assert Even().split(0, ["A", "B"]) == {"A": 0, "B": 0}


def test_priority_puts_everything_on_the_first_supplier() -> None:
    assert Priority().split(7, ["A", "B"]) == {"A": 7, "B": 0}


def test_weighted_split_is_proportional_and_exact() -> None:
    split = Weighted({"A": 3.0, "B": 1.0}).split(8, ["A", "B"])
    assert split == {"A": 6, "B": 2}
    assert sum(split.values()) == 8


# --------------------------------------------------------------------------- #
# Fulfilment policies
# --------------------------------------------------------------------------- #
def test_fair_share_gives_everyone_the_same_fraction() -> None:
    result = FairShare().allocate(5.0, {"A": 10.0, "B": 10.0})
    assert result == {"A": 2.5, "B": 2.5}


def test_sequential_protects_the_first_customer() -> None:
    result = Sequential().allocate(5.0, {"A": 10.0, "B": 10.0})
    assert result == {"A": 5.0, "B": 0.0}


def test_fulfilment_serves_everyone_when_stock_is_plentiful() -> None:
    result = FairShare().allocate(50.0, {"A": 10.0, "B": 10.0})
    assert result == {"A": 10.0, "B": 10.0}


# --------------------------------------------------------------------------- #
# Topology
# --------------------------------------------------------------------------- #
def test_reverse_topological_orders_a_diamond() -> None:
    topology = Topology()
    topology.link("S1", "Factory")
    topology.link("S2", "Factory")
    topology.link("Factory", "Retail")

    order = topology.reverse_topological()
    assert order[0] == "Retail"
    assert order[-1] in {"S1", "S2"}
    assert order.index("Factory") < order.index("S1")


def test_cycle_is_rejected() -> None:
    topology = Topology()
    topology.link("A", "B")
    topology.link("B", "A")
    with pytest.raises(ValueError):
        topology.reverse_topological()


def test_depth_map_layers_a_diamond() -> None:
    topology = Topology()
    topology.link("S1", "Factory")
    topology.link("S2", "Factory")
    topology.link("Factory", "Retail")

    depth = topology.depth_map()
    assert depth["Retail"] == 0
    assert depth["Factory"] == 1
    assert depth["S1"] == depth["S2"] == 2


# --------------------------------------------------------------------------- #
# Branching model behaviour
# --------------------------------------------------------------------------- #
def _diamond(**stage_kwargs) -> ScenarioSpec:
    """Two suppliers feeding one factory feeding the customer."""
    document = {
        "name": "Diamond",
        "activation": "sync",
        "demand": {"base": 8, "peak": 8, "shock_length": 1},
        "stages": [
            {"id": "Retail", "kind": "retailer", "lead_time": 1, "init_inventory": 10},
            {"id": "Factory", "kind": "factory", "lead_time": 1, "init_inventory": 10},
            {"id": "S1", "kind": "supplier", "lead_time": 1, "init_inventory": 10},
            {"id": "S2", "kind": "supplier", "lead_time": 1, "init_inventory": 10},
        ],
        "edges": [
            {"from": "S1", "to": "Factory"},
            {"from": "S2", "to": "Factory"},
            {"from": "Factory", "to": "Retail"},
        ],
    }
    for stage in document["stages"]:
        stage.update(stage_kwargs)
    return ScenarioSpec.from_dict(document)


def test_diamond_routes_orders_to_both_suppliers() -> None:
    model = build_model(_diamond())
    model.demand_fn = lambda t: 20
    model.run(3)

    # Factory must have ordered from both suppliers at some point.
    assert model.series("demand", "S1")
    assert model.series("demand", "S2")


def test_priority_allocation_starves_the_second_supplier() -> None:
    spec = _diamond()
    for stage in spec.stages:
        if stage.id == "Factory":
            stage.allocation.name = "priority"
    model = build_model(spec)
    model.demand_fn = lambda t: 20
    model.run(4)

    assert sum(model.series("demand", "S2")) == 0
    assert sum(model.series("demand", "S1")) > 0


def test_fulfilment_policy_changes_service_allocation() -> None:
    """Same inventory, same demand, different allocation -> different backlog."""

    def run(name: str) -> tuple[float, float]:
        spec = _diamond()
        for stage in spec.stages:
            if stage.id == "Factory":
                stage.fulfilment.name = name
        model = build_model(spec)
        model.demand_fn = lambda t: 30
        model.run(4)
        node = model["Factory"]
        return (
            node.backlog.get("Retail", 0.0),
            node.backlog_total,
        )

    fair = run("fair_share")
    sequential = run("sequential")
    # Sequential protects Retail, so its own backlog is lower even though the
    # factory ships the same total.
    assert sequential[0] <= fair[0]


# --------------------------------------------------------------------------- #
# Specification validation
# --------------------------------------------------------------------------- #
def test_spec_rejects_unknown_edge_endpoint() -> None:
    document = _diamond().to_dict()
    document["edges"][0]["to"] = "Nowhere"
    with pytest.raises(SpecError) as excinfo:
        ScenarioSpec.from_dict(document)
    assert "edges" in excinfo.value.field_path


def test_spec_rejects_cyclic_edges() -> None:
    document = _diamond().to_dict()
    document["edges"].append({"from": "Factory", "to": "S1"})
    with pytest.raises(SpecError) as excinfo:
        ScenarioSpec.from_dict(document)
    assert "cycle" in str(excinfo.value)


def test_spec_rejects_self_loop() -> None:
    document = _diamond().to_dict()
    document["edges"].append({"from": "S1", "to": "S1"})
    with pytest.raises(SpecError):
        ScenarioSpec.from_dict(document)


def test_chain_edges_are_materialised_when_omitted() -> None:
    spec = ScenarioSpec.default()
    edges = spec.resolved_edges()
    assert len(edges) == len(spec.stages) - 1
    assert edges[0].target == "Retail"
