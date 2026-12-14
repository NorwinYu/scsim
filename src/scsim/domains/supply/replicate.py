"""Replication and paired comparison across random seeds.

Once a model has stochastic lead times or yield, a single run is a sample, not a
result. Two comparisons that look decisive can differ by nothing more than the
seed, and a sweep can produce a curve whose "optimum" moves between runs.

Two things make a claim about noise honest:

* **Replication** — run many seeds and report an interval rather than a point.
* **Pairing** — give both arms the *same* seed, so the difference between them is
  measured within each replicate. This removes the seed-to-seed variance from the
  comparison instead of averaging it away.

The interval is a 95% Student t-interval on the mean. Nothing here is novel
statistics; the contribution is that the framework does it by default rather
than leaving it to whoever remembers.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .metrics import summary
from .spec import ScenarioSpec, build_model

#: Two-sided 95% critical values for Student's t, indexed by degrees of freedom.
#: A table beats a dependency: the framework has none, and this covers every
#: sample size anyone will use interactively.
_T95: tuple[float, ...] = (
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
)


def critical_t(degrees_of_freedom: int) -> float:
    """Two-sided 95% critical value; 1.96 beyond the table."""
    if degrees_of_freedom < 1:
        return float("nan")
    if degrees_of_freedom <= len(_T95):
        return _T95[degrees_of_freedom - 1]
    return 1.96


@dataclass(slots=True)
class Interval:
    """A mean with a confidence interval."""

    mean: float
    sd: float
    lo: float
    hi: float
    n: int

    @property
    def half_width(self) -> float:
        return (self.hi - self.lo) / 2

    def as_dict(self) -> dict[str, Any]:
        return {
            "mean": round(self.mean, 4),
            "sd": round(self.sd, 4),
            "lo": round(self.lo, 4),
            "hi": round(self.hi, 4),
            "n": self.n,
        }


def interval(values: Sequence[float]) -> Interval:
    """Mean and 95% t-interval for a sample."""
    n = len(values)
    if n == 0:
        return Interval(0.0, 0.0, 0.0, 0.0, 0)
    mean = sum(values) / n
    if n == 1:
        return Interval(mean, 0.0, mean, mean, 1)
    variance = sum((value - mean) ** 2 for value in values) / (n - 1)
    sd = math.sqrt(variance)
    half = critical_t(n - 1) * sd / math.sqrt(n)
    return Interval(mean, sd, mean - half, mean + half, n)


@dataclass(slots=True)
class StageReplication:
    """Per-stage metrics across seeds."""

    aid: str
    service: Interval
    fill: Interval
    bullwhip: Interval
    backlog: Interval

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.aid,
            "service": self.service.as_dict(),
            "fill": self.fill.as_dict(),
            "bullwhip": self.bullwhip.as_dict(),
            "backlog": self.backlog.as_dict(),
        }


@dataclass(slots=True)
class Replication:
    """One scenario, many seeds."""

    label: str
    seeds: int
    ticks: int
    stages: list[StageReplication] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "seeds": self.seeds,
            "ticks": self.ticks,
            "stages": [stage.as_dict() for stage in self.stages],
        }


@dataclass(slots=True)
class PairedDelta:
    """The same metric, two arms, measured within each seed."""

    aid: str
    delta: Interval
    significant: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.aid,
            "delta": self.delta.as_dict(),
            # An interval that excludes zero is the only claim worth making.
            "significant": self.significant,
        }


@dataclass(slots=True)
class PairedComparison:
    label_a: str
    label_b: str
    seeds: int
    ticks: int
    stages: list[PairedDelta] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "label_a": self.label_a,
            "label_b": self.label_b,
            "seeds": self.seeds,
            "ticks": self.ticks,
            "stages": [stage.as_dict() for stage in self.stages],
        }


def _run(spec: ScenarioSpec, seed: int, ticks: int, demand: Sequence[int]) -> dict[str, dict]:
    clone = ScenarioSpec.from_dict(spec.to_dict())
    clone.seed = seed
    model = build_model(clone)
    model.set_demand_series(demand)
    model.run(ticks)
    return {row["id"]: row for row in summary(model, demand=demand)["tiers"]}


def replicate(
    spec: ScenarioSpec,
    *,
    seeds: int = 12,
    ticks: int = 30,
    seed_values: Iterable[int] | None = None,
) -> Replication:
    """Run ``spec`` under several seeds and summarise each stage."""
    grid = list(seed_values) if seed_values is not None else list(range(seeds))
    demand = spec.demand.series(ticks)

    collected: dict[str, dict[str, list[float]]] = {}
    order: list[str] = []
    for seed in grid:
        rows = _run(spec, seed, ticks, demand)
        for aid, row in rows.items():
            if aid not in collected:
                collected[aid] = {"service": [], "fill": [], "bullwhip": [], "backlog": []}
                order.append(aid)
            collected[aid]["service"].append(row["service_level"])
            collected[aid]["fill"].append(row["fill_rate"])
            coefficient = row["bullwhip"]
            collected[aid]["bullwhip"].append(
                0.0 if coefficient is None or math.isnan(coefficient) else coefficient
            )
            collected[aid]["backlog"].append(row["backlog_mean"])

    stages = [
        StageReplication(
            aid=aid,
            service=interval(collected[aid]["service"]),
            fill=interval(collected[aid]["fill"]),
            bullwhip=interval(collected[aid]["bullwhip"]),
            backlog=interval(collected[aid]["backlog"]),
        )
        for aid in order
    ]

    return Replication(
        label=spec.name, seeds=len(grid), ticks=ticks, stages=stages
    )


def compare_paired(
    a: ScenarioSpec,
    b: ScenarioSpec,
    *,
    seeds: int = 12,
    ticks: int = 30,
    metric: str = "service_level",
) -> PairedComparison:
    """Compare two arms seed by seed, so the seed cancels out.

    Both arms replay the same demand *and* draw from the same random stream, so
    the per-seed difference is attributable to the model change rather than to
    which run happened to be luckier.
    """
    demand = a.demand.series(ticks)
    per_stage: dict[str, list[float]] = {}
    order: list[str] = []

    for seed in range(seeds):
        rows_a = _run(a, seed, ticks, demand)
        rows_b = _run(b, seed, ticks, demand)
        for aid, row_a in rows_a.items():
            if aid not in rows_b:
                continue
            if aid not in per_stage:
                per_stage[aid] = []
                order.append(aid)
            per_stage[aid].append(rows_b[aid][metric] - row_a[metric])

    stages = []
    for aid in order:
        delta = interval(per_stage[aid])
        # Significant when the whole interval sits on one side of zero.
        significant = delta.lo > 0 or delta.hi < 0
        stages.append(PairedDelta(aid=aid, delta=delta, significant=significant))

    return PairedComparison(
        label_a=a.name, label_b=b.name, seeds=seeds, ticks=ticks, stages=stages
    )
