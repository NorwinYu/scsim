"""Per-tick event lists derived from a frame's node probes.

A viewer that wants to *animate* a supply chain — trucks leaving a dock, an
order travelling upstream, goods landing in a yard — needs to know what
happened this tick, not just the state after it.  The state is already in the
probes; this module turns the per-node dictionaries into three flat lists so a
client does not have to re-derive them (and get the direction of an edge wrong).

The lists are derived, never stored: a frame stays a plain snapshot, and the
same function works on a frame replayed from a log.
"""

from __future__ import annotations

from typing import Any

from .nodes import EXTERNAL


def frame_events(frame: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Return this tick's shipments, orders and receipts.

    shipments
        {src, dst, qty} — goods dispatched downstream.  Deliveries to the
        end customer are excluded: the customer is not a node, so there is no
        edge to animate.  node["ship_out"] still counts them.
    orders
        {from, to, qty} — orders a stage consumed this tick.  "from" is the
        buying stage, or EXTERNAL for end-customer demand.
    receipts
        {dst, src, qty} — goods that landed this tick.  "src" is the
        shipping stage, or UNMODELLED for goods from outside the network.
    """
    shipments: list[dict[str, Any]] = []
    orders: list[dict[str, Any]] = []
    receipts: list[dict[str, Any]] = []

    for node in frame.get("nodes") or []:
        aid = node.get("id")
        if not aid:
            continue
        for dst, qty in (node.get("shipped_to") or {}).items():
            if qty > 0 and dst != EXTERNAL:
                shipments.append({"src": aid, "dst": dst, "qty": round(qty, 2)})
        for buyer, qty in (node.get("orders_in") or {}).items():
            if qty > 0:
                orders.append({"from": buyer, "to": aid, "qty": round(qty, 2)})
        for src, qty in (node.get("arrived_from") or {}).items():
            if qty > 0:
                receipts.append({"dst": aid, "src": src, "qty": round(qty, 2)})

    return {"shipments": shipments, "orders": orders, "receipts": receipts}
