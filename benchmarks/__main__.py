"""Benchmarks.

The point of publishing these is not to claim a number is fast; it is to show
that the cost is where it should be — linear in ticks and stages, with no hidden
blow-up as the network grows or the analysis multiplies the runs.

Run with::

    python -m benchmarks
"""

from __future__ import annotations

import statistics
import time
from typing import Callable

from scsim.domains.supply import (
    ScenarioSpec,
    build_model,
    compare_paired,
    replicate,
    variant,
)


def _chain(stages: int, *, demand: int = 6) -> ScenarioSpec:
    """A chain of ``stages`` nodes with uniform settings."""
    kinds = ["retailer", "wholesaler", "distributor", "factory", "supplier"]
    document = {
        "name": f"{stages}-stage chain",
        "activation": "sync",
        "demand": {"base": demand, "peak": demand + 4, "shock_length": 4, "auto_shock_week": 8},
        "stages": [
            {
                "id": f"S{i:02d}",
                "kind": kinds[min(i, len(kinds) - 1)],
                "lead_time": 2,
                "init_inventory": 20,
                "policy": {"name": "order_up_to", "params": {"safety_stock": 6.0}},
            }
            for i in range(stages)
        ],
    }
    return ScenarioSpec.from_dict(document)


def _timed(label: str, work: Callable[[], object], *, repeats: int = 5) -> tuple[str, float]:
    """Best-of-N wall time, to reduce scheduler noise on a laptop."""
    samples: list[float] = []
    for _ in range(repeats):
        started = time.perf_counter()
        work()
        samples.append(time.perf_counter() - started)
    return label, min(samples)


def run() -> list[tuple[str, float, str]]:
    """Return (label, seconds, derived note) rows."""
    rows: list[tuple[str, float, str]] = []

    for stages in (5, 20, 50):
        spec = _chain(stages)
        ticks = 200

        def work(spec=spec, ticks=ticks) -> None:
            model = build_model(spec)
            model.set_demand_series(spec.demand.series(ticks))
            model.run(ticks)

        label, seconds = _timed(f"run {stages} stages x {ticks} ticks", work)
        rows.append((label, seconds, f"{ticks / seconds:,.0f} ticks/s"))

    # a single tick at the largest size, for per-tick attribution
    spec = _chain(50)
    model = build_model(spec)
    model.set_demand_series(spec.demand.series(1))
    started = time.perf_counter()
    model.step()
    per_tick = time.perf_counter() - started
    rows.append(("single tick, 50 stages", per_tick, f"{per_tick * 1e6:,.0f} µs"))

    # analysis multiplies the runs: replication is the expensive one
    noisy = ScenarioSpec.from_dict(_chain(5).to_dict())
    for stage in noisy.stages:
        stage.lead_jitter = 1
        stage.yield_mean = 0.92
        stage.yield_sd = 0.05

    label, seconds = _timed(
        "replicate 24 seeds x 120 ticks", lambda: replicate(noisy, seeds=24, ticks=120), repeats=3
    )
    rows.append((label, seconds, f"{24 * 120 / seconds:,.0f} ticks/s"))

    label, seconds = _timed(
        "paired compare, 24 seeds x 120 ticks",
        lambda: compare_paired(noisy, variant(noisy, "reliable"), seeds=24, ticks=120),
        repeats=3,
    )
    rows.append((label, seconds, f"{2 * 24 * 120 / seconds:,.0f} ticks/s"))

    return rows


def main() -> int:
    rows = run()
    width = max(len(row[0]) for row in rows)
    print(f"{'workload'.ljust(width)}  {'seconds':>9}  {'throughput':>12}")
    print("-" * (width + 25))
    for label, seconds, note in rows:
        print(f"{label.ljust(width)}  {seconds:>9.4f}  {note:>12}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
