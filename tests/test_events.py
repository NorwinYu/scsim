"""The event layer a viewer animates from: pipeline, per-edge flows, events."""

from __future__ import annotations

import json

from scsim.core import Model
from scsim.domains.supply import (
    EXTERNAL,
    UNMODELLED,
    Constant,
    OrderUpTo,
    ScenarioRuntime,
    ScenarioSpec,
    SupplyNode,
    build_model,
    frame_events,
    link,
)


def _pair(lead: int = 2) -> tuple[Model, SupplyNode, SupplyNode]:
    """A two-stage chain: the downstream node orders five a tick from upstream.

    Under synchronous activation the upstream stage sees the order one tick
    after it was placed, so a consignment dispatched in tick t is due in
    t + lead and shows an eta of lead in that tick's frame.
    """
    model = Model()
    down = SupplyNode(model, "Down", lead_time=lead, init_inventory=10, policy=Constant(quantity=5))
    up = SupplyNode(model, "Up", lead_time=lead, init_inventory=50, policy=OrderUpTo(safety_stock=0))
    model.register(down)
    model.register(up)
    link(up, down)
    model.topology.link("Up", "Down", lead_time=up.lead_time)
    model.demand_sink = down.receive_order
    model.demand_fn = lambda t: 5
    return model, down, up


def test_pipeline_names_its_source_and_counts_down() -> None:
    model, _down, _up = _pair(lead=2)
    model.step()  # tick 0: the order is placed, the supplier has not seen it yet

    second = model.step()
    assert second["nodes"][0]["pipeline"] == [{"src": "Up", "qty": 5.0, "due": 3, "eta": 2}]

    third = model.step()
    item = third["nodes"][0]["pipeline"][0]
    assert item["eta"] == 1
    assert item["due"] == item["eta"] + third["week"]

    fourth = model.step()
    node = fourth["nodes"][0]
    assert node["arrived_from"] == {"Up": 5.0}, "the first consignment has docked"
    # the stage orders every tick, so the road is never empty: what is left is
    # the next two consignments, still counting down
    assert [item["eta"] for item in node["pipeline"]] == [1, 2]


def test_shipped_and_ordered_are_recorded_per_partner() -> None:
    model, _down, _up = _pair(lead=2)
    frame = model.step()

    by_id = {node["id"]: node for node in frame["nodes"]}
    assert by_id["Down"]["orders_in"] == {EXTERNAL: 5.0}
    assert by_id["Down"]["shipped_to"] == {EXTERNAL: 5.0}, "the end customer is not a node"
    assert by_id["Up"]["shipped_to"] == {}

    frame = model.step()
    by_id = {node["id"]: node for node in frame["nodes"]}
    assert by_id["Up"]["shipped_to"] == {"Down": 5.0}
    assert by_id["Up"]["orders_in"] == {"Down": 5.0}


def test_top_of_world_receives_from_the_unmodelled_source() -> None:
    model = Model()
    node = SupplyNode(model, "Top", lead_time=1, init_inventory=0, policy=OrderUpTo(safety_stock=0))
    model.register(node)
    node.receive_order(4)
    node.decide()
    node.commit()

    assert node.probe()["pipeline"] == [
        {"src": UNMODELLED, "qty": 4.0, "due": 1, "eta": 1}
    ]


def test_frame_events_flatten_the_tick() -> None:
    model, _down, _up = _pair(lead=2)
    events = frame_events(model.step())
    assert events["shipments"] == [], "nothing moves between stages on the first tick"
    assert events["orders"] == [{"from": EXTERNAL, "to": "Down", "qty": 5.0}]
    assert events["receipts"] == []

    events = frame_events(model.step())
    assert events["shipments"] == [{"src": "Up", "dst": "Down", "qty": 5.0}]
    assert events["orders"] == [
        {"from": EXTERNAL, "to": "Down", "qty": 5.0},
        {"from": "Down", "to": "Up", "qty": 5.0},
    ]

    model.step()
    events = frame_events(model.step())
    assert events["receipts"] == [{"dst": "Down", "src": "Up", "qty": 5.0}]


def test_frame_events_tolerate_a_bare_frame() -> None:
    assert frame_events({"nodes": []}) == {"shipments": [], "orders": [], "receipts": []}
    assert frame_events({}) == {"shipments": [], "orders": [], "receipts": []}


def test_every_shipment_is_in_its_customer_pipeline() -> None:
    """What leaves a stage this tick must show up in its customer's pipeline."""
    spec = ScenarioSpec.default()
    model = build_model(spec)
    model.demand_fn = lambda t: 8 if 8 <= t < 12 else 4

    for _ in range(30):
        frame = model.step()
        by_id = {node["id"]: node for node in frame["nodes"]}
        for event in frame_events(frame)["shipments"]:
            pipeline = by_id[event["dst"]]["pipeline"]
            matching = [
                item for item in pipeline
                if item["src"] == event["src"] and item["qty"] == event["qty"]
            ]
            assert matching, f"{event} missing from the pipeline of {event['dst']}"


def test_runtime_frames_carry_events_and_survive_json() -> None:
    runtime = ScenarioRuntime(ScenarioSpec.default(), tick_seconds=999)
    try:
        runtime.step_once()
        frame = runtime.current_frame()
        assert set(frame["events"]) == {"shipments", "orders", "receipts"}
        assert frame["events"]["orders"], "demand reaches the retailer on the first tick"
        json.dumps(frame)  # the stream sends this verbatim
    finally:
        runtime.close()
