"""Reference agent: ``SupplyNode``.

A supply node holds inventory and makes two decisions each tick:

* **fulfilment** — how to divide what it can ship among waiting customers,
* **replenishment** — how much to order, and from which suppliers.

Both are delegated to policies, which is what lets the same node model a linear
chain and a branching network without a second class.  The node itself only
owns state and the arithmetic that cannot be policy-dependent.
"""

from __future__ import annotations

from collections import deque
from enum import Enum
from typing import Any, Sequence

from .allocation import AllocationPolicy, Even, FairShare, FulfilmentPolicy
from ...core import Agent, Model
from .policies import Forecaster, MovingAverage, OrderPolicy, OrderUpTo

#: Key used for exogenous end-customer demand (as opposed to a named downstream).
EXTERNAL = "__demand__"


class NodeKind(str, Enum):
    """Stage label.  Used for presentation and metrics grouping only."""

    SUPPLIER = "supplier"
    FACTORY = "factory"
    DISTRIBUTOR = "distributor"
    WHOLESALER = "wholesaler"
    RETAILER = "retailer"


class SupplyNode(Agent):
    """One inventory-holding stage of a supply network.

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
    allocation:
        How an order is split when several suppliers are available.
    fulfilment:
        How shippable units are divided when several customers are waiting.
    capacity:
        Throughput ceiling in units per tick.  ``None`` means unconstrained.
        A binding ceiling is the most common real-world cause of rationing:
        the stage has the stock but cannot move it fast enough.

    Notes
    -----
    Demand and backlog are tracked **per downstream customer**.  A single total
    would make fair-share fulfilment impossible to express, and fair-share is
    the difference between "everyone is slightly short" and "one account is
    protected while the rest starve".
    """

    __slots__ = (
        "kind",
        "lead_time",
        "policy",
        "forecaster",
        "allocation",
        "fulfilment",
        "inventory",
        "on_order",
        "capacity",
        "lead_jitter",
        "yield_mean",
        "yield_sd",
        "outages",
        "backlog",           # per-customer dict, mirrors ``backlog_total``
        "transit",
        "inbox",             # per-customer dict, orders received this tick
        "history",
        "order_out",
        "ship_out",
        "arrived",
        "upstreams",
        "downstreams",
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
        allocation: AllocationPolicy | None = None,
        fulfilment: FulfilmentPolicy | None = None,
        capacity: float | None = None,
        lead_jitter: int = 0,
        yield_mean: float = 1.0,
        yield_sd: float = 0.0,
        outages: Sequence[tuple[int, int, float]] = (),
    ) -> None:
        super().__init__(model, aid)
        self.kind = kind
        self.lead_time = max(1, int(lead_time))
        self.policy: OrderPolicy = policy or OrderUpTo(safety_stock=4.0)
        self.forecaster: Forecaster = forecaster or MovingAverage(window=4)
        self.allocation: AllocationPolicy = allocation or Even()
        self.fulfilment: FulfilmentPolicy = fulfilment or FairShare()

        self.inventory: float = float(init_inventory)
        #: Ordered but not yet shipped. Counts toward the inventory position —
        #: without it a node keeps re-ordering goods that are already on the
        #: way, and the chain runs away.
        self.on_order: float = 0.0
        self.capacity: float | None = None if capacity is None else float(capacity)
        self.lead_jitter = max(0, int(lead_jitter))
        #: Scheduled disruptions as ``(start, end, availability)``.  Unlike
        #: continuous noise, these are discrete: a plant stops, then restarts.
        self.outages: list[tuple[int, int, float]] = list(outages)
        self.yield_mean = max(0.0, min(1.0, float(yield_mean)))
        self.yield_sd = max(0.0, float(yield_sd))
        self.backlog: dict[str, float] = {}
        #: Pending receipts as ``(due_tick, quantity)``.  A fixed-length ring
        #: buffer cannot express a stochastic lead time, so arrivals are dated
        #: instead of counted.
        self.transit: list[tuple[int, float]] = []
        self.inbox: dict[str, float] = {}
        self.history: list[float] = []

        self.order_out: int = 0
        self.ship_out: int = 0
        self.arrived: int = 0

        self.upstreams: list[SupplyNode] = []
        self.downstreams: list[SupplyNode] = []

    # -- legacy singular accessors ------------------------------------------ #
    @property
    def upstream(self) -> "SupplyNode | None":
        return self.upstreams[0] if self.upstreams else None

    @property
    def downstream(self) -> "SupplyNode | None":
        return self.downstreams[0] if self.downstreams else None

    @property
    def backlog_total(self) -> float:
        return sum(self.backlog.values())

    # -- messaging ---------------------------------------------------------- #
    def schedule_arrival(self, due: int, quantity: float) -> None:
        """Book goods that will physically arrive at ``due``.

        Called by the *supplier*, not by the node itself. That direction matters:
        a node cannot conjure stock by ordering, it can only receive what an
        upstream stage actually shipped.
        """
        if quantity > 0:
            self.transit.append((int(due), float(quantity)))
            self.on_order = max(0.0, self.on_order - float(quantity))

    def receive_order(self, quantity: float, customer: str = EXTERNAL) -> None:
        """Enqueue demand from one customer (default: the end customer)."""
        if quantity <= 0:
            return
        self.inbox[customer] = self.inbox.get(customer, 0.0) + float(quantity)

    # -- disruptions -------------------------------------------------------- #
    def availability(self, tick: int) -> float:
        """Throughput multiplier at ``tick`` given the scheduled outages.

        Overlapping windows multiply, so two concurrent half-speed events
        compound rather than being averaged — the pessimistic reading, and the
        one that matches how a shutdown actually behaves.
        """
        factor = 1.0
        for start, end, level in self.outages:
            if start <= tick < end:
                factor *= level
        return factor

    # -- two-phase lifecycle ------------------------------------------------ #
    def decide(self) -> None:
        now = self.model.t
        arrived = sum(quantity for due, quantity in self.transit if due <= now)
        available = self.inventory + arrived

        # Demand this tick = outstanding backlog + what arrived in the inbox.
        customers = set(self.backlog) | set(self.inbox)
        needs = {
            customer: self.backlog.get(customer, 0.0) + self.inbox.get(customer, 0.0)
            for customer in customers
        }
        required = sum(needs.values())

        # Capacity binds *before* allocation: a stage that can only move 6 units
        # must decide who gets those 6, not promise all 20 and fail later.
        shippable = min(available, required)
        if self.capacity is not None:
            shippable = min(shippable, self.capacity)

        # A scheduled outage scales whatever throughput was available. An
        # availability of zero is a full stop; 0.5 is a half-speed restart.
        availability = self.availability(now)
        if availability < 1.0:
            shippable *= availability
        shipped = self.fulfilment.allocate(shippable, needs) if needs else {}
        new_backlog = {
            customer: needs[customer] - shipped.get(customer, 0.0)
            for customer in needs
        }

        new_inventory = available - sum(shipped.values())
        in_transit = sum(quantity for due, quantity in self.transit if due > now)
        position = (
            new_inventory + in_transit + self.on_order - sum(new_backlog.values())
        )

        forecast = self.forecaster.predict(self.history)
        total_order = self.policy.order(
            forecast=forecast, position=position, lead_time=self.lead_time
        )

        # A stopped plant does not order parts either. Applying availability to
        # the order as well as to the shipment is what stops a shutdown from
        # being masked by phantom replenishment during the outage.
        if availability < 1.0:
            total_order = int(total_order * availability)

        supplier_ids = [supplier.aid for supplier in self.upstreams]
        split = (
            self.allocation.split(total_order, supplier_ids)
            if supplier_ids
            else {}
        )

        self._intent = {
            "arrived": arrived,
            "shipped": shipped,
            "inventory": new_inventory,
            "backlog": new_backlog,
            "order": total_order,
            "split": split,
            "forecast": forecast,
            "demand": sum(self.inbox.values()),
            "shippable": shippable,
            "required": required,
            # Exactly what this tick consumed from the inbox.  Anything that
            # arrives during the commit phase must survive to the next tick.
            "consumed": dict(self.inbox),
        }

    def commit(self) -> None:
        intent = self._intent

        self.arrived = int(intent["arrived"])
        self.ship_out = int(sum(intent["shipped"].values()))
        self.inventory = intent["inventory"]
        self.backlog = {k: v for k, v in intent["backlog"].items() if v > 0}
        self.order_out = int(intent["order"])
        self.history.append(intent["demand"])

        # Drop the receipts that landed this tick.
        now = self.model.t
        self.transit = [(due, qty) for due, qty in self.transit if due > now]

        # Goods flow downstream: whatever was actually shipped becomes an
        # arrival at that customer, after the customer's lead time. The end
        # customer has no node, so those units simply leave the system.
        for customer_id, quantity in intent["shipped"].items():
            if quantity <= 0 or customer_id == EXTERNAL:
                continue
            recipient = self.model.find(customer_id)
            if recipient is None:
                # A named customer that was never registered cannot receive
                # anything; treat it like the end customer rather than crashing.
                continue
            due = now + getattr(recipient, "lead_time", self.lead_time)
            recipient.schedule_arrival(due, quantity)  # type: ignore[attr-defined]

        # Orders flow upstream. A stage with no suppliers is the top of the
        # modelled world and replenishes from an unmodelled external source.
        if not self.upstreams and intent["order"] > 0:
            jitter = self.model.rng.randint(0, self.lead_jitter) if self.lead_jitter else 0
            delivered = float(intent["order"])
            if self.yield_sd > 0:
                # Truncated normal: a supplier can under- or over-deliver a
                # little, but can neither deliver nothing nor conjure stock.
                sample = self.model.rng.gauss(self.yield_mean, self.yield_sd)
                delivered *= max(0.0, min(1.0, sample))
            elif self.yield_mean < 1.0:
                delivered *= self.yield_mean
            self.schedule_arrival(now + self.lead_time + jitter, delivered)

        # Consume only what this tick's decision used.  Clearing the dict here
        # would erase orders that a downstream stage pushed moments earlier in
        # the same commit phase — which is exactly what synchronous activation
        # does when the downstream stage commits first.
        for customer, amount in intent["consumed"].items():
            remaining = self.inbox.get(customer, 0.0) - amount
            if remaining > 0:
                self.inbox[customer] = remaining
            else:
                self.inbox.pop(customer, None)

        for supplier, quantity in intent["split"].items():
            if quantity:
                self.on_order += float(quantity)
                self.model[supplier].receive_order(quantity, customer=self.aid)  # type: ignore[attr-defined]

        # A stage at the top of the modelled world replenishes from an
        # unmodelled source, so its open orders are with that source.
        if not self.upstreams:
            self.on_order += float(intent["order"])

        log = self.model.log
        log.setdefault(f"{self.aid}.order", []).append(intent["order"])
        log.setdefault(f"{self.aid}.demand", []).append(intent["demand"])
        log.setdefault(f"{self.aid}.ship", []).append(self.ship_out)
        log.setdefault(f"{self.aid}.inventory", []).append(self.inventory)
        log.setdefault(f"{self.aid}.backlog", []).append(self.backlog_total)
        log.setdefault(f"{self.aid}.forecast", []).append(intent["forecast"])

    # -- observation -------------------------------------------------------- #
    def probe(self) -> dict[str, Any]:
        return {
            "id": self.aid,
            "kind": self.kind.value,
            "inventory": round(self.inventory, 2),
            "backlog": round(self.backlog_total, 2),
            "order_out": self.order_out,
            "ship_out": self.ship_out,
            "arrived": self.arrived,
            "in_transit": round(sum(quantity for _, quantity in self.transit), 2),
            "on_order": round(self.on_order, 2),
            "demand_in": round(self.history[-1], 2) if self.history else 0.0,
            "lead_time": self.lead_time,
            "lead_jitter": self.lead_jitter,
            "yield_mean": round(self.yield_mean, 3),
            "availability": round(self.availability(self.model.t), 3),
            "capacity": self.capacity,
            "utilization": (
                None
                if not self.capacity
                else round(min(1.0, float(self.ship_out) / self.capacity), 3)
            ),
            "upstreams": [node.aid for node in self.upstreams],
            "downstreams": [node.aid for node in self.downstreams],
        }

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"<SupplyNode {self.aid} kind={self.kind.value} "
            f"inventory={self.inventory:.0f} backlog={self.backlog_total:.0f} "
            f"order={self.order_out}>"
        )


def wire(nodes: Sequence[SupplyNode]) -> None:
    """Link a sequence ordered downstream -> upstream into a chain."""
    for downstream, upstream in zip(nodes, nodes[1:]):
        downstream.upstreams.append(upstream)
        upstream.downstreams.append(downstream)


def link(upstream: SupplyNode, downstream: SupplyNode) -> None:
    """Connect one supplier to one customer (idempotent)."""
    if upstream not in downstream.upstreams:
        downstream.upstreams.append(upstream)
    if downstream not in upstream.downstreams:
        upstream.downstreams.append(downstream)
