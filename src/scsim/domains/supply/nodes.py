"""Reference agent: ``SupplyNode``.

A supply node holds inventory and makes a replenishment decision each tick:

    receive orders -> ship what it can -> accrue backlog -> order upstream

State is plain ``float``/``int`` with no external dependencies, so a run of a
hundred thousand ticks stays cheap.
"""

from __future__ import annotations

from collections import deque
from enum import Enum
from itertools import islice
from typing import Any, Sequence

from ...core import Agent, Model
from .policies import Forecaster, MovingAverage, OrderPolicy, OrderUpTo


class NodeKind(str, Enum):
    """Stage label.  Used for presentation and metrics grouping only."""

    SUPPLIER = "supplier"
    FACTORY = "factory"
    DISTRIBUTOR = "distributor"
    WHOLESALER = "wholesaler"
    RETAILER = "retailer"


class SupplyNode(Agent):
    """One inventory-holding stage of a supply chain.

    Parameters
    ----------
    lead_time:
        Ticks between placing an order and receiving it.  Also the length of
        the in-transit pipeline.
    init_inventory:
        Opening stock.
    policy:
        Replenishment rule.  Defaults to :class:`OrderUpTo`.
    forecaster:
        Demand estimator.  Defaults to a 4-period moving average.

    Notes
    -----
    ``pipeline`` is a ring buffer of length ``lead_time``.  An order placed in
    tick *t* is appended at commit and reaches the head exactly ``lead_time``
    ticks later, which keeps the timing trivial to reason about and to test.
    """

    __slots__ = (
        "kind",
        "lead_time",
        "policy",
        "forecaster",
        "inventory",
        "backlog",
        "pipeline",
        "inbox",
        "history",
        "order_out",
        "ship_out",
        "arrived",
        "upstream",
        "downstream",
    )

    def __init__(
        self,
        model: Model,
        aid: str,
        *,
        kind: NodeKind = NodeKind.RETAILER,
        lead_time: int = 2,
        init_inventory: int = 20,
        policy: OrderPolicy | None = None,
        forecaster: Forecaster | None = None,
    ) -> None:
        super().__init__(model, aid)
        self.kind = kind
        self.lead_time = max(1, int(lead_time))
        self.policy: OrderPolicy = policy or OrderUpTo(safety_stock=4.0)
        self.forecaster: Forecaster = forecaster or MovingAverage(window=4)

        self.inventory: float = float(init_inventory)
        self.backlog: float = 0.0
        self.pipeline: deque[float] = deque([0.0] * self.lead_time)
        self.inbox: float = 0.0
        self.history: list[float] = []

        self.order_out: int = 0
        self.ship_out: int = 0
        self.arrived: int = 0

        self.upstream: SupplyNode | None = None
        self.downstream: SupplyNode | None = None

    # -- messaging ---------------------------------------------------------- #
    def receive_order(self, quantity: float) -> None:
        """Enqueue demand arriving from the downstream stage."""
        if quantity > 0:
            self.inbox += float(quantity)

    # -- two-phase lifecycle ------------------------------------------------ #
    def decide(self) -> None:
        arrived = self.pipeline[0] if self.pipeline else 0.0
        available = self.inventory + arrived
        required = self.backlog + self.inbox
        shipped = min(available, required)

        new_inventory = available - shipped
        new_backlog = required - shipped

        # Inventory position = on-hand + in-transit (excluding the batch that
        # just landed) - backlog.
        in_transit = sum(islice(self.pipeline, 1, None))
        position = new_inventory + in_transit - new_backlog

        forecast = self.forecaster.predict(self.history)
        order = self.policy.order(
            forecast=forecast, position=position, lead_time=self.lead_time
        )

        self._intent = {
            "arrived": arrived,
            "ship": shipped,
            "inventory": new_inventory,
            "backlog": new_backlog,
            "order": order,
            "forecast": forecast,
            "demand": self.inbox,
        }

    def commit(self) -> None:
        intent = self._intent

        self.arrived = int(intent["arrived"])
        self.ship_out = int(intent["ship"])
        self.inventory = intent["inventory"]
        self.backlog = intent["backlog"]
        self.order_out = int(intent["order"])
        self.history.append(intent["demand"])

        if self.pipeline:
            self.pipeline.popleft()
        self.pipeline.append(float(intent["order"]))

        # Consume only what this tick's decision actually used.  Orders that
        # arrive *during* the commit phase (possible under asynchronous
        # activation, or when the downstream stage commits first) must survive
        # into the next tick rather than be erased here.
        self.inbox = max(0.0, self.inbox - intent["demand"])

        # Place the order upstream.  Under synchronous activation the upstream
        # node only observes it on the following tick.
        if self.upstream is not None:
            self.upstream.receive_order(intent["order"])

        log = self.model.log
        log.setdefault(f"{self.aid}.order", []).append(intent["order"])
        log.setdefault(f"{self.aid}.demand", []).append(intent["demand"])
        log.setdefault(f"{self.aid}.inventory", []).append(self.inventory)
        log.setdefault(f"{self.aid}.backlog", []).append(self.backlog)
        log.setdefault(f"{self.aid}.forecast", []).append(intent["forecast"])

    # -- observation -------------------------------------------------------- #
    def probe(self) -> dict[str, Any]:
        return {
            "id": self.aid,
            "kind": self.kind.value,
            "inventory": round(self.inventory, 2),
            "backlog": round(self.backlog, 2),
            "order_out": self.order_out,
            "ship_out": self.ship_out,
            "arrived": self.arrived,
            "in_transit": round(sum(self.pipeline), 2),
            "demand_in": round(self.history[-1], 2) if self.history else 0.0,
            "lead_time": self.lead_time,
        }

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"<SupplyNode {self.aid} kind={self.kind.value} "
            f"inventory={self.inventory:.0f} backlog={self.backlog:.0f} "
            f"order={self.order_out}>"
        )


def wire(nodes: Sequence[SupplyNode]) -> None:
    """Link a sequence ordered downstream -> upstream."""
    for downstream, upstream in zip(nodes, nodes[1:]):
        downstream.upstream = upstream
        upstream.downstream = downstream
