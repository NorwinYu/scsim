"""Metrics: bullwhip coefficient, amplification, service level.

Deliberately small.  Supply-chain dashboards accumulate indicators until
nobody looks at them; three numbers that are actually read beat thirty that
are not.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .policies import bullwhip as _bullwhip
from .policies import mean


@dataclass(slots=True)
class TierMetric:
    """Per-stage summary over a completed run."""

    aid: str
    kind: str
    order_peak: float
    order_mean: float
    inventory_mean: float
    backlog_mean: float
    service_level: float        # fraction of ticks with every order filled
    fill_rate: float            # units shipped / units ordered, cumulative
    bullwhip: float
    capacity_hit_rate: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.aid,
            "kind": self.kind,
            "order_peak": round(self.order_peak, 2),
            "order_mean": round(self.order_mean, 2),
            "inventory_mean": round(self.inventory_mean, 2),
            "backlog_mean": round(self.backlog_mean, 3),
            "service_level": round(self.service_level, 4),
            "fill_rate": round(self.fill_rate, 4),
            "bullwhip": None if self.bullwhip != self.bullwhip else round(self.bullwhip, 3),
            "capacity_hit_rate": (
                None
                if self.capacity_hit_rate is None
                else round(self.capacity_hit_rate, 3)
            ),
        }


def _series(model, key: str, aid: str) -> list[float]:
    return list(model.log.get(f"{aid}.{key}", []))


def _demand_series(model, override: Sequence[float] | None) -> list[float]:
    if override is not None:
        return list(override)
    order = model.topology.chain_order()
    if not order:
        return []
    return _series(model, "demand", order[0])


def tier_metrics(
    model, *, demand: Sequence[float] | None = None
) -> list[TierMetric]:
    """Compute one :class:`TierMetric` per stage, downstream first."""
    order = model.topology.chain_order()
    if not order:
        return []

    baseline = _demand_series(model, demand)
    results: list[TierMetric] = []

    for aid in order:
        node = model[aid]
        orders = _series(model, "order", aid)
        inventories = _series(model, "inventory", aid)
        backlogs = _series(model, "backlog", aid)
        received = _series(model, "demand", aid)

        # Two different questions, two different numbers:
        #
        # * service level  — in what fraction of ticks was every order filled?
        #   This is the operational measure, and the one a planner is judged on.
        # * fill rate      — of everything ordered over the run, how much was
        #   eventually delivered?  A backlog that is served next month always
        #   pushes this to 1.0, which is why it cannot be the headline number.
        shipped_series = _series(model, "ship", aid)
        total_demand = sum(received)
        service = 1.0
        if backlogs:
            service = 1.0 - (sum(1 for value in backlogs if value > 1e-9) / len(backlogs))
        fill = 1.0
        if total_demand > 0 and shipped_series:
            fill = max(0.0, min(1.0, sum(shipped_series) / total_demand))

        coefficient = _bullwhip(orders, baseline) if len(orders) > 1 else float("nan")

        # Fraction of ticks spent at the throughput ceiling.  A high hit rate
        # with a low service level means the stage is a bottleneck, not a
        # victim of its own ordering policy.
        capacity = node.probe().get("capacity")
        hit_rate: float | None = None
        if capacity:
            shipments = _series(model, "ship", aid)
            if shipments:
                hit = sum(1 for value in shipments if value >= capacity - 1e-9)
                hit_rate = hit / len(shipments)

        results.append(
            TierMetric(
                aid=aid,
                kind=str(node.probe().get("kind", "")),
                order_peak=max(orders) if orders else 0.0,
                order_mean=mean(orders),
                inventory_mean=mean(inventories),
                backlog_mean=mean(backlogs),
                service_level=service,
                fill_rate=fill,
                bullwhip=coefficient,
                capacity_hit_rate=hit_rate,
            )
        )
    return results


def amplification(
    model, *, demand: Sequence[float] | None = None
) -> dict[str, float]:
    """Peak order quantity at each stage relative to peak end-customer demand.

    The most legible amplifier of all: "demand doubled, upstream orders
    quintupled".
    """
    order = model.topology.chain_order()
    if not order:
        return {}

    baseline = _demand_series(model, demand)
    peak = max(baseline) if baseline else 0.0
    if peak <= 0:
        return {aid: float("nan") for aid in order}

    result: dict[str, float] = {}
    for aid in order:
        orders = _series(model, "order", aid)
        result[aid] = (max(orders) / peak) if orders else 0.0
    return result


def summary(
    model, *, demand: Sequence[float] | None = None
) -> dict[str, Any]:
    """JSON-serialisable run summary."""
    tiers = tier_metrics(model, demand=demand)
    amp = amplification(model, demand=demand)
    return {
        "weeks": model.t,
        "tiers": [tier.as_dict() for tier in tiers],
        "amplification": {
            key: (None if math.isnan(value) else round(value, 3))
            for key, value in amp.items()
        },
    }


def format_table(model, *, demand: Sequence[float] | None = None) -> str:
    """Plain-text table of weekly orders, one column per stage."""
    order = model.topology.chain_order()
    if not order:
        return "(no nodes registered)"

    baseline = _demand_series(model, demand)
    labels = [aid[:10].rjust(10) for aid in order]
    header = f"{'week':>4} {'demand':>7} |" + " ".join(labels)
    lines = [header, "-" * len(header)]

    rows = min(
        [len(baseline)] + [len(_series(model, "order", aid)) for aid in order]
    )
    for tick in range(rows):
        cells = " ".join(
            f"{int(_series(model, 'order', aid)[tick]):>10}" for aid in order
        )
        lines.append(f"{tick + 1:>4} {int(baseline[tick]):>7} |{cells}")

    amp = amplification(model, demand=demand)
    lines.append("")
    lines.append("peak amplification versus end-customer demand:")
    for aid in order:
        lines.append(f"  {aid:<14} {amp[aid]:.2f}x")
    return "\n".join(lines)
