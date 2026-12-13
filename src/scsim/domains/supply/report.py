"""Run reports: a self-contained artifact you can hand to someone else.

A screenshot is not evidence. A report is: it carries the exact scenario, the
demand that was replayed, every per-tick series, and the aggregate metrics — so
a reader can recompute any number in it without access to the machine that
produced it.

Three renderings of the same data:

``to_dict`` / ``to_json``
    Machine-readable, complete, including the source scenario document.
``to_csv``
    Tidy long format — one row per (week, stage) — which is what a spreadsheet
    or a plotting library actually wants.
``to_markdown``
    The summary a human reads first: verdict, amplification, and the per-stage
    table with the caveat that the aggregate hides timing.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Sequence

from .compare import Comparison
from .metrics import summary
from .spec import ScenarioSpec, build_model
from .sweep import SweepResult

FRAMEWORK_VERSION = "0.1.0"


@dataclass(slots=True)
class Report:
    """A complete, reproducible record of one run."""

    scenario: ScenarioSpec
    ticks: int
    demand: list[int]
    summary: dict[str, Any]
    series: dict[str, dict[str, list[float]]]
    comparison: Comparison | None = None
    sweep: SweepResult | None = None
    generated_at: str = ""
    notes: list[str] = field(default_factory=list)

    # -- identity ----------------------------------------------------------- #
    @property
    def scenario_digest(self) -> str:
        """Stable hash of the scenario, so a report can be tied to its input."""
        canonical = json.dumps(self.scenario.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    # -- renderings --------------------------------------------------------- #
    def to_dict(self) -> dict[str, Any]:
        return {
            "framework": f"scsim {FRAMEWORK_VERSION}",
            "generated_at": self.generated_at or _now(),
            "scenario_digest": self.scenario_digest,
            "ticks": self.ticks,
            "scenario": self.scenario.to_dict(),
            "demand": list(self.demand),
            "summary": self.summary,
            "series": self.series,
            "comparison": self.comparison.as_dict() if self.comparison else None,
            "sweep": self.sweep.as_dict() if self.sweep else None,
            "notes": self.notes,
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    def to_csv(self) -> str:
        """Tidy long format: one row per week per stage."""
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(
            ["week", "demand", "stage", "order", "shipped", "inventory", "backlog"]
        )
        stages = list(self.series)
        for tick in range(self.ticks):
            demand = self.demand[tick] if tick < len(self.demand) else ""
            for stage in stages:
                columns = self.series[stage]
                writer.writerow(
                    [
                        tick,
                        demand,
                        stage,
                        _at(columns.get("order"), tick),
                        _at(columns.get("ship"), tick),
                        _at(columns.get("inventory"), tick),
                        _at(columns.get("backlog"), tick),
                    ]
                )
        return buffer.getvalue()

    def to_markdown(self) -> str:
        lines: list[str] = []
        lines.append(f"# Simulation report — {self.scenario.name}")
        lines.append("")
        lines.append(f"- generated: {self.generated_at or _now()}")
        lines.append(f"- framework: scsim {FRAMEWORK_VERSION}")
        lines.append(f"- scenario digest: `{self.scenario_digest}`")
        lines.append(f"- horizon: {self.ticks} periods")
        lines.append(f"- activation: {self.scenario.activation}")
        lines.append(f"- stages: {len(self.scenario.stages)}")
        lines.append("")

        lines.append("## Demand")
        lines.append("")
        lines.append("```")
        lines.append(" ".join(str(value) for value in self.demand))
        lines.append("```")
        lines.append("")

        # The schedule belongs in the artefact: a reader looking at a dip in the
        # series needs to know what was scheduled, and when.
        schedule = []
        for item in self.scenario.disruptions:
            state = (
                "full stop" if item.factor <= 0 else f"{round(item.factor * 100)}% throughput"
            )
            schedule.append(
                f"- week {item.start}–{item.start + item.weeks - 1}: "
                f"**{item.stage}** — {state}"
            )
        surge = self.scenario.demand.auto_shock_week
        if surge > 0:
            schedule.append(
                f"- week {surge}–{surge + self.scenario.demand.shock_length - 1}: "
                f"demand surge to {self.scenario.demand.peak}"
            )
        if schedule:
            lines.append("## Schedule")
            lines.append("")
            lines.extend(schedule)
            lines.append("")

        lines.append("## Per-stage results")
        lines.append("")
        lines.append(
            "| stage | service | fill | bullwhip | backlog (mean) | capacity hit | inventory (mean) |"
        )
        lines.append("|---|---|---|---|---|---|---|")
        for row in self.summary["tiers"]:
            lines.append(
                "| {id} | {service_level:.2f} | {fill_rate:.2f} | {bullwhip} | "
                "{backlog_mean:.2f} | {capacity_hit_rate} | {inventory_mean:.1f} |".format(
                    **{
                        **row,
                        "bullwhip": _fmt(row["bullwhip"]),
                        "capacity_hit_rate": _fmt(row["capacity_hit_rate"]),
                    }
                )
            )
        lines.append("")
        lines.append(
            "> `service` counts periods in which every order was filled; `fill` is the "
            "fraction of all ordered units eventually delivered. A clean `fill` with a "
            "poor `service` means the shortage was real but temporary."
        )
        lines.append("")

        amplification = self.summary.get("amplification") or {}
        if amplification:
            lines.append("## Peak amplification vs end-customer demand")
            lines.append("")
            for stage, factor in amplification.items():
                lines.append(f"- {stage}: {_fmt(factor)}x")
            lines.append("")

        if self.sweep and self.sweep.points:
            lines.append(f"## Sensitivity — {self.sweep.parameter}")
            lines.append("")
            lines.append(
                "| value | service | backlog (mean) | inventory (mean) | holding | stockout | capacity | total |"
            )
            lines.append("|---|---|---|---|---|---|---|---|")
            best = self.sweep.best
            for point in self.sweep.points:
                marker = " **←**" if best and point.value == best.value else ""
                lines.append(
                    f"| {point.value:g} | {point.service_mean:.2f} | {point.backlog_mean:.1f} | "
                    f"{point.inventory_mean:.1f} | {point.holding_cost:.0f} | "
                    f"{point.stockout_cost:.0f} | {point.capacity_cost:.0f} | "
                    f"**{point.total_cost:.0f}**{marker} |"
                )
            lines.append("")
            if best:
                lines.append(
                    f"> Lowest total cost at **{self.sweep.parameter} = {best.value:g}** "
                    f"({best.total_cost:.0f} vs {self.sweep.points[0].total_cost:.0f} at the "
                    f"bottom of the range). The curve is a trade-off, not a recommendation: "
                    f"the cost ratios that produced it are "
                    f"{self.sweep.costs.stockout_per_unit:g}:{self.sweep.costs.capacity_per_unit:g} "
                    f"(stockout:capacity)."
                )
            lines.append("")

        if self.comparison:
            lines.append(f"## Comparison — A: {self.comparison.label_a} / B: {self.comparison.label_b}")
            lines.append("")
            lines.append("| stage | A service | B service | delta | A bullwhip | B bullwhip |")
            lines.append("|---|---|---|---|---|---|")
            for tier in self.comparison.tiers:
                lines.append(
                    f"| {tier.aid} | {tier.service_a:.2f} | {tier.service_b:.2f} | "
                    f"{tier.service_b - tier.service_a:+.2f} | "
                    f"{_fmt(tier.bullwhip_a)} | {_fmt(tier.bullwhip_b)} |"
                )
            lines.append("")

        if self.notes:
            lines.append("## Notes")
            lines.append("")
            for note in self.notes:
                lines.append(f"- {note}")
            lines.append("")

        return "\n".join(lines)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _at(values: Sequence[float] | None, index: int) -> Any:
    if not values or index >= len(values):
        return ""
    value = values[index]
    return int(value) if float(value).is_integer() else round(float(value), 3)


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def build_report(
    spec: ScenarioSpec,
    *,
    ticks: int = 30,
    comparison: Comparison | None = None,
    sweep: SweepResult | None = None,
    notes: Sequence[str] | None = None,
) -> Report:
    """Run ``spec`` for ``ticks`` periods and capture everything about the run."""
    demand = spec.demand.series(ticks)
    model = build_model(spec)
    model.set_demand_series(demand)
    model.run(ticks)

    stages = model.topology.chain_order()
    series: dict[str, dict[str, list[float]]] = {}
    for aid in stages:
        series[aid] = {
            key: [float(value) for value in model.series(key, aid)]
            for key in ("order", "ship", "inventory", "backlog", "demand")
        }

    collected_notes = list(notes or [])
    capped = [stage.id for stage in spec.stages if stage.capacity is not None]
    if capped:
        collected_notes.append(
            "capacity ceilings on: " + ", ".join(capped)
        )

    return Report(
        scenario=spec,
        ticks=ticks,
        demand=demand,
        summary=summary(model, demand=demand),
        series=series,
        comparison=comparison,
        sweep=sweep,
        generated_at=_now(),
        notes=collected_notes,
    )
