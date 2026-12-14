"""Parameter sweeps and the cost trade-off they expose.

A single run answers "what happened". A sweep answers "what would happen if" —
and, more usefully, "where is the turning point".

The trade-off is the whole story. Raising safety stock reduces stockouts and
raises holding cost. Neither number is interesting alone; their sum is, because
it has a minimum, and the minimum is what a planner is actually trying to find.

Nothing here optimises. The sweep evaluates a grid and reports it; the shape of
the curve is the result, not a recommendation.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .spec import ScenarioSpec, build_model


# --------------------------------------------------------------------------- #
# Cost model
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class CostModel:
    """Two costs, deliberately simple.

    Defaults are illustrative, not a claim about anyone's accounts: holding one
    unit for one period costs 1; failing to serve one costs 15. The 15:1 ratio is
    what makes the curve interesting — at 1:1 holding always dominates and the
    sweep is a straight line, which teaches nothing.

    The ratio, not the absolute numbers, is what shapes the result, so it is
    exposed and reported alongside the points.
    """

    holding_per_unit: float = 1.0
    stockout_per_unit: float = 15.0
    #: Cost of one unit of installed throughput per period.  Only meaningful when
    #: sweeping capacity, where it is the counterweight that makes the curve
    #: bend back up.
    capacity_per_unit: float = 2.0

    def total(
        self,
        *,
        inventory_mean: float,
        backlog_mean: float,
        capacity_total: float = 0.0,
    ) -> float:
        return (
            self.holding_per_unit * inventory_mean
            + self.stockout_per_unit * backlog_mean
            + self.capacity_per_unit * capacity_total
        )

    def as_dict(self) -> dict[str, float]:
        return {
            "holding_per_unit": self.holding_per_unit,
            "stockout_per_unit": self.stockout_per_unit,
            "capacity_per_unit": self.capacity_per_unit,
        }


@dataclass(slots=True)
class SweepPoint:
    value: float
    service_mean: float
    fill_mean: float
    inventory_mean: float
    backlog_mean: float
    holding_cost: float
    stockout_cost: float
    capacity_cost: float
    total_cost: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "value": round(self.value, 4),
            "service_mean": round(self.service_mean, 4),
            "fill_mean": round(self.fill_mean, 4),
            "inventory_mean": round(self.inventory_mean, 2),
            "backlog_mean": round(self.backlog_mean, 2),
            "holding_cost": round(self.holding_cost, 2),
            "stockout_cost": round(self.stockout_cost, 2),
            "capacity_cost": round(self.capacity_cost, 2),
            "total_cost": round(self.total_cost, 2),
        }


@dataclass(slots=True)
class SweepResult:
    parameter: str
    ticks: int
    costs: CostModel
    points: list[SweepPoint] = field(default_factory=list)
    error: str | None = None

    @property
    def best(self) -> SweepPoint | None:
        if not self.points:
            return None
        return min(self.points, key=lambda point: point.total_cost)

    def as_dict(self) -> dict[str, Any]:
        best = self.best
        return {
            "parameter": self.parameter,
            "ticks": self.ticks,
            "costs": self.costs.as_dict(),
            "points": [point.as_dict() for point in self.points],
            "best": best.as_dict() if best else None,
            "error": self.error,
        }


# --------------------------------------------------------------------------- #
# Parameter patching
# --------------------------------------------------------------------------- #
SIMPLE_KNOBS = {
    "safety_stock",
    "lead_time",
    "lead_jitter",
    "yield_mean",
    "capacity",
    "init_inventory",
}

DEMAND_KNOBS = {"demand.base", "demand.peak", "demand.shock_length"}


def apply_parameter(spec: ScenarioSpec, parameter: str, value: float) -> ScenarioSpec:
    """Return a copy of ``spec`` with one knob set to ``value``.

    Two addressing forms:

    * a bare knob name — applied to every stage that supports it, which is what
      "what if we doubled safety stock everywhere" means;
    * ``stages[i].knob`` — applied to one stage, for "what if only the factory".

    A knob that no stage supports is an error rather than a silent no-op: a
    sweep of zero effect looks exactly like a robust parameter.
    """
    clone = ScenarioSpec.from_dict(spec.to_dict())

    if parameter in DEMAND_KNOBS:
        name = parameter.split(".", 1)[1]
        setattr(clone.demand, name, int(value))
        return clone

    if parameter.startswith("stages["):
        head, _, knob = parameter.partition(".")
        index = int(head[len("stages[") : -1])
        if not 0 <= index < len(clone.stages):
            raise ValueError(f"stage index out of range: {index}")
        _set_knob(clone.stages[index], knob, value)
        return clone

    if parameter in SIMPLE_KNOBS:
        touched = 0
        for stage in clone.stages:
            if _set_knob(stage, parameter, value, strict=False):
                touched += 1
        if touched == 0:
            raise ValueError(f"no stage supports {parameter!r}")
        return clone

    raise ValueError(f"unknown sweep parameter: {parameter!r}")


def _set_knob(stage: Any, knob: str, value: float, *, strict: bool = True) -> bool:
    if knob == "safety_stock":
        if stage.policy.name != "order_up_to":
            if strict:
                raise ValueError("safety_stock only applies to the order_up_to policy")
            return False
        stage.policy.params["safety_stock"] = float(value)
        return True

    if knob in ("lead_time", "lead_jitter", "capacity", "init_inventory"):
        setattr(stage, knob, int(value))
        return True

    if knob == "yield_mean":
        stage.yield_mean = float(value)
        return True

    if strict:
        raise ValueError(f"unknown stage knob: {knob!r}")
    return False


# --------------------------------------------------------------------------- #
# The sweep
# --------------------------------------------------------------------------- #
def sweep(
    spec: ScenarioSpec,
    parameter: str,
    values: Iterable[float],
    *,
    ticks: int = 30,
    costs: CostModel | None = None,
) -> SweepResult:
    """Run ``spec`` once per value and report the cost trade-off.

    The demand signal is materialised once from the *base* spec and replayed into
    every run, so a difference between points is attributable to the parameter.

    The exception is a demand knob itself: there the signal *is* the parameter, so
    it is materialised per point. Holding it fixed would produce a flat curve and
    a sweep that silently does nothing.
    """
    cost_model = costs or CostModel()
    grid = list(values)
    result = SweepResult(parameter=parameter, ticks=ticks, costs=cost_model)

    if not grid:
        result.error = "empty value grid"
        return result

    demand_is_parameter = parameter.startswith("demand.")
    fixed_signal = None if demand_is_parameter else spec.demand.series(ticks)

    for value in grid:
        try:
            varied = apply_parameter(spec, parameter, value)
        except (ValueError, KeyError) as exc:
            result.error = str(exc)
            return result

        signal = varied.demand.series(ticks) if demand_is_parameter else fixed_signal
        assert signal is not None  # one branch always supplies it
        model = build_model(varied)
        model.set_demand_series(signal)
        model.run(ticks)

        stages = model.topology.chain_order()
        if not stages:
            result.error = "scenario has no stages"
            return result

        service = []
        fill = []
        inventory_mean = 0.0
        backlog_mean = 0.0

        from .metrics import summary

        tiers = summary(model, demand=signal)["tiers"]
        for row in tiers:
            service.append(row["service_level"])
            fill.append(row["fill_rate"])
            inventory_mean += row["inventory_mean"]
            backlog_mean += row["backlog_mean"]

        count = max(1, len(tiers))
        inventory_mean /= count
        backlog_mean /= count

        holding = cost_model.holding_per_unit * inventory_mean
        stockout = cost_model.stockout_per_unit * backlog_mean
        capacity_total = sum(
            stage.capacity for stage in varied.stages if stage.capacity is not None
        )
        capacity_cost = cost_model.capacity_per_unit * capacity_total

        result.points.append(
            SweepPoint(
                value=float(value),
                service_mean=sum(service) / count,
                fill_mean=sum(fill) / count,
                inventory_mean=inventory_mean,
                backlog_mean=backlog_mean,
                holding_cost=holding,
                stockout_cost=stockout,
                capacity_cost=capacity_cost,
                total_cost=holding + stockout + capacity_cost,
            )
        )

    return result


def linspace(start: float, stop: float, steps: int) -> list[float]:
    """Evenly spaced grid, inclusive of both ends."""
    steps = max(1, int(steps))
    if steps == 1:
        return [float(start)]
    step = (stop - start) / (steps - 1)
    return [float(start + step * index) for index in range(steps)]


def default_grid(spec: ScenarioSpec, parameter: str, *, steps: int = 8) -> list[float]:
    """A sensible range for ``parameter`` given a scenario.

    Chosen so the first and last points are usually bad in opposite directions —
    which is what makes a U-shaped answer visible. A grid that starts and ends at
    the optimum teaches nothing.
    """
    if parameter == "capacity":
        ceilings = [stage.capacity for stage in spec.stages if stage.capacity is not None]
        anchor = sum(ceilings) / len(ceilings) if ceilings else 10.0
        return linspace(max(1.0, anchor * 0.5), anchor * 2.25, steps)

    if parameter == "safety_stock":
        values = [
            float(stage.policy.params.get("safety_stock", 4.0))
            for stage in spec.stages
            if stage.policy.name == "order_up_to"
        ]
        anchor = sum(values) / len(values) if values else 4.0
        return linspace(0.0, anchor * 4.0, steps)

    if parameter == "lead_time":
        anchor = sum(stage.lead_time for stage in spec.stages) / max(1, len(spec.stages))
        return linspace(1, max(3, round(anchor) + 4), steps)

    if parameter == "lead_jitter":
        return linspace(0, 3, steps)

    if parameter == "yield_mean":
        return linspace(0.6, 1.0, steps)

    if parameter.startswith("demand."):
        base = spec.demand.base or 4
        return linspace(base * 0.5, base * 2.0, steps)

    return linspace(0, 20, steps)
