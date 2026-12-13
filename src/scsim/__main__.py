"""Command-line entry point.

    python -m scsim report --scenario five-stage.json --out build/
    python -m scsim report --scenario five-stage.json --compare no_capacity
    python -m scsim variants

The CLI exists so a report can be produced in CI with no browser and no server,
which is the difference between a demo and something a team can depend on.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .domains.supply import (
    VARIANT_LABELS,
    ScenarioSpec,
    build_report,
    compare,
    default_grid,
    sweep,
    variant,
)


def _load(path: str) -> ScenarioSpec:
    file = Path(path)
    if not file.exists():
        raise FileNotFoundError(f"scenario not found: {file}")
    with file.open(encoding="utf-8") as handle:
        return ScenarioSpec.from_dict(json.load(handle))


def _cmd_report(args: argparse.Namespace) -> int:
    try:
        spec = _load(args.scenario)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    sensitivity = None
    if args.sweep:
        grid = default_grid(spec, args.sweep, steps=args.steps)
        sensitivity = sweep(spec, args.sweep, grid, ticks=args.ticks)

    comparison = None
    if args.compare:
        try:
            comparison = compare(spec, variant(spec, args.compare), ticks=args.ticks)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    report = build_report(
        spec, ticks=args.ticks, comparison=comparison, sweep=sensitivity
    )

    out = Path(args.out)
    if args.stdout:
        print(report.to_markdown())
        return 0

    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(report.to_markdown(), encoding="utf-8")
    (out / "report.json").write_text(report.to_json(), encoding="utf-8")
    (out / "report.csv").write_text(report.to_csv(), encoding="utf-8")

    print(f"report written to {out.resolve()}")
    print(f"  scenario digest : {report.scenario_digest}")
    print(f"  horizon         : {report.ticks} periods")
    print(f"  stages          : {len(report.scenario.stages)}")
    if sensitivity and sensitivity.best:
        print(
            f"  sensitivity     : {args.sweep} — best {sensitivity.best.value:g} "
            f"(cost {sensitivity.best.total_cost:.0f})"
        )
    if comparison:
        moved = max(
            comparison.tiers,
            key=lambda tier: abs(tier.service_b - tier.service_a),
            default=None,
        )
        if moved is not None:
            print(
                f"  comparison      : {args.compare} "
                f"(largest service change: {moved.aid} "
                f"{moved.service_b - moved.service_a:+.2f})"
            )
    return 0


def _cmd_variants(_args: argparse.Namespace) -> int:
    for name, label in VARIANT_LABELS.items():
        print(f"{name:<14} {label}")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    try:
        spec = _load(args.scenario)
    except (FileNotFoundError, ValueError) as exc:
        print(f"invalid: {exc}", file=sys.stderr)
        return 1
    print(
        f"ok: {spec.name} — {len(spec.stages)} stages, "
        f"{len(spec.resolved_edges())} edges, activation={spec.activation}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scsim",
        description="Agent-based simulation of supply networks.",
    )
    parser.add_argument("--version", action="version", version="scsim 0.1.0")
    sub = parser.add_subparsers(dest="command", required=True)

    report = sub.add_parser("report", help="run a scenario and write report artefacts")
    report.add_argument("--scenario", required=True, help="path to a scenario JSON file")
    report.add_argument("--ticks", type=int, default=30, help="periods to simulate")
    report.add_argument("--out", default="report", help="output directory")
    report.add_argument("--compare", default=None, help="variant name to compare against")
    report.add_argument(
        "--sweep",
        default=None,
        metavar="PARAMETER",
        help="add a sensitivity table for a knob (capacity, safety_stock, lead_time, ...)",
    )
    report.add_argument(
        "--steps", type=int, default=8, help="grid points for --sweep (default: 8)"
    )
    report.add_argument("--stdout", action="store_true", help="print markdown, write nothing")
    report.set_defaults(func=_cmd_report)

    validate = sub.add_parser("validate", help="check a scenario document")
    validate.add_argument("--scenario", required=True)
    validate.set_defaults(func=_cmd_validate)

    variants = sub.add_parser("variants", help="list comparison variants")
    variants.set_defaults(func=_cmd_variants)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
