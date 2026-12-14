"""Side-by-side comparison of two scenarios.

The point of a comparison is to answer "what changed, and by how much".  That
requires three disciplines:

* **One demand signal.**  Both runs replay the same exogenous curve, otherwise
  the difference measures the demand, not the model.
* **The same horizon.**  A backlog that clears in week 40 looks identical to one
  that clears in week 12 if you only read the final total.
* **A stated reference.**  Deltas are always ``b - a``, in the units of the
  metric, and the metric names are part of the payload so a caller cannot
  silently compare different things.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .metrics import summary
from .spec import ScenarioSpec, build_model


@dataclass(slots=True)
class TierDelta:
    """One stage, two runs, three metrics."""

    aid: str
    service_a: float
    service_b: float
    bullwhip_a: float | None
    bullwhip_b: float | None
    backlog_a: float
    backlog_b: float

    def as_dict(self) -> dict[str, Any]:
        # Round first, then subtract: a delta that disagrees with the two
        # numbers printed next to it is a bug the reader will notice.
        service_a = round(self.service_a, 3)
        service_b = round(self.service_b, 3)
        return {
            "id": self.aid,
            "service_a": service_a,
            "service_b": service_b,
            "service_delta": round(service_b - service_a, 3),
            "bullwhip_a": _clean(self.bullwhip_a),
            "bullwhip_b": _clean(self.bullwhip_b),
            "bullwhip_delta": _clean_delta(self.bullwhip_a, self.bullwhip_b),
            "backlog_a": round(self.backlog_a, 2),
            "backlog_b": round(self.backlog_b, 2),
        }


@dataclass(slots=True)
class Comparison:
    """Result of running two scenarios over one shared demand signal."""

    ticks: int
    label_a: str
    label_b: str
    demand: list[int] = field(default_factory=list)
    tiers: list[TierDelta] = field(default_factory=list)
    orders_a: dict[str, list[float]] = field(default_factory=dict)
    orders_b: dict[str, list[float]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ticks": self.ticks,
            "label_a": self.label_a,
            "label_b": self.label_b,
            "notes": self.notes,
            "demand": self.demand,
            "tiers": [tier.as_dict() for tier in self.tiers],
            "orders_a": self.orders_a,
            "orders_b": self.orders_b,
        }


def _clean(value: float | None) -> float | None:
    if value is None:
        return None
    return None if math.isnan(value) else round(value, 3)


def _clean_delta(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or math.isnan(a) or math.isnan(b):
        return None
    return round(b - a, 3)


def compare(
    a: ScenarioSpec,
    b: ScenarioSpec,
    *,
    ticks: int = 30,
    demand: Sequence[int] | None = None,
) -> Comparison:
    """Run both scenarios on the same demand and return per-stage deltas.

    The demand is taken from ``a`` unless supplied explicitly; ``b`` always
    replays the identical list so the comparison isolates the model change.
    """
    signal = list(demand) if demand is not None else a.demand.series(ticks)

    def run(spec: ScenarioSpec):
        model = build_model(spec)
        model.set_demand_series(signal)
        model.run(len(signal))
        return model

    model_a = run(a)
    model_b = run(b)

    tiers: list[TierDelta] = []
    rows_a = {row["id"]: row for row in summary(model_a, demand=signal)["tiers"]}
    rows_b = {row["id"]: row for row in summary(model_b, demand=signal)["tiers"]}

    for aid, row in rows_a.items():
        other = rows_b.get(aid)
        if other is None:
            continue
        tiers.append(
            TierDelta(
                aid=aid,
                service_a=row["service_level"],
                service_b=other["service_level"],
                bullwhip_a=row["bullwhip"],
                bullwhip_b=other["bullwhip"],
                backlog_a=row["backlog_mean"],
                backlog_b=other["backlog_mean"],
            )
        )

    unique_a = sorted({stage.id for stage in a.stages})
    unique_b = sorted({stage.id for stage in b.stages})
    notes: list[str] = []
    if unique_a != unique_b:
        only_a = sorted(set(unique_a) - set(unique_b))
        only_b = sorted(set(unique_b) - set(unique_a))
        if only_a or only_b:
            notes.append(
                "stages differ between scenarios; "
                f"missing from B: {only_a or 'none'}, missing from A: {only_b or 'none'}"
            )

    return Comparison(
        ticks=len(signal),
        label_a=a.name,
        label_b=b.name,
        demand=signal,
        tiers=tiers,
        orders_a={aid: [float(v) for v in model_a.series("order", aid)] for aid in rows_a},
        orders_b={aid: [float(v) for v in model_b.series("order", aid)] for aid in rows_b},
        notes=notes,
    )


# --------------------------------------------------------------------------- #
# Named A/B variants used by the demo
# --------------------------------------------------------------------------- #
def variant(spec: ScenarioSpec, name: str) -> ScenarioSpec:
    """Derive a comparison arm from a base scenario.

    Each variant isolates a single mechanism so a reader can attribute the
    difference to one decision rather than to a bundle of edits.
    """
    clone = ScenarioSpec.from_dict(spec.to_dict())
    clone.name = f"{spec.name} · {name}"

    if name == "async":
        clone.activation = "async"
    elif name == "no_capacity":
        for stage in clone.stages:
            stage.capacity = None
    elif name == "sequential":
        for stage in clone.stages:
            stage.fulfilment.name = "sequential"
    elif name == "even_split":
        for stage in clone.stages:
            stage.allocation.name = "even"
    elif name == "double_safety":
        for stage in clone.stages:
            if stage.policy.name == "order_up_to":
                base = float(stage.policy.params.get("safety_stock", 4.0))
                stage.policy.params["safety_stock"] = base * 2
    elif name == "reliable":
        for stage in clone.stages:
            stage.lead_jitter = 0
            stage.yield_mean = 1.0
            stage.yield_sd = 0.0
    elif name == "long_lead":
        for stage in clone.stages:
            stage.lead_time = min(8, stage.lead_time + 2)
    else:
        raise ValueError(f"unknown variant: {name!r}")

    return clone


#: Ordered by how often the question is asked, not alphabetically: removing a
#: bottleneck is the first thing anyone tests.
VARIANT_LABELS: dict[str, str] = {
    "no_capacity": "No capacity limits",
    "reliable": "Perfect supply (no jitter, no yield loss)",
    "async": "Async activation",
    "long_lead": "+2 weeks lead time",
    "double_safety": "2× safety stock",
    "sequential": "Sequential fulfilment",
    "even_split": "Even order split",
}
