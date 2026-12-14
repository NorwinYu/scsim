"""Payload assembly for the HTTP API, independent of HTTP.

Every JSON body the server returns is built here rather than inside a request
handler. Two things follow, and both matter:

* the same payloads can be produced offline — a static export, a fixture in a
  test, a cached artefact — without a socket or a request object;
* there is one definition of each response shape, so a client cannot be served
  two subtly different documents depending on how the data was obtained.

Functions raise :class:`ValueError` for a request the payload cannot satisfy;
turning that into a status code is the transport's job.
"""

from __future__ import annotations

from typing import Any

from ..domains.supply import (
    VARIANT_LABELS,
    CostModel,
    ScenarioSpec,
    build_report,
    compare_paired,
    default_grid,
    linspace,
    variant,
)
from ..domains.supply import compare as run_compare
from ..domains.supply import replicate as run_replicate
from ..domains.supply import sweep as run_sweep


def meta_payload(spec: ScenarioSpec, *, state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Scenario, catalogs, editor limits and variants.

    ``state`` is the live playback state when the caller has one; an offline
    consumer gets a plausible opening state, which is what the editor needs to
    render itself before the first frame arrives.
    """
    if state is None:
        state = {
            "week": 0,
            "playing": False,
            "speed": 1.0,
            "tick_seconds": float(spec.tick_seconds or 0.85),
            "activation": spec.activation,
            "stages": len(spec.stages),
        }

    from ..registry import (
        allocation_catalog,
        forecaster_catalog,
        fulfilment_catalog,
        kind_catalog,
        policy_catalog,
    )

    return {
        "spec": spec.to_dict(),
        "catalogs": {
            "policies": policy_catalog(),
            "forecasters": forecaster_catalog(),
            "allocations": allocation_catalog(),
            "fulfilments": fulfilment_catalog(),
            "kinds": kind_catalog(),
        },
        "limits": {"min_stages": 2, "max_stages": 8, "max_lead_time": 8},
        "variants": [{"name": name, "label": label} for name, label in VARIANT_LABELS.items()],
        "state": state,
    }


def compare_payload(spec: ScenarioSpec, *, variant_name: str, ticks: int) -> dict[str, Any]:
    """Run the scenario against a named variant and describe both arms."""
    other = variant(spec, variant_name)
    result = run_compare(spec, other, ticks=ticks)

    payload = result.as_dict()
    payload["variant"] = variant_name
    payload["variant_label"] = VARIANT_LABELS.get(variant_name, variant_name)
    payload["variants"] = [{"name": name, "label": label} for name, label in VARIANT_LABELS.items()]
    return payload


def sweep_payload(
    spec: ScenarioSpec,
    *,
    parameter: str,
    start: float,
    stop: float,
    steps: int,
    ticks: int,
    stockout_per_unit: float = 15.0,
    capacity_per_unit: float = 2.0,
) -> dict[str, Any]:
    """Evaluate one knob over a grid and return the cost curve."""
    costs = CostModel(
        stockout_per_unit=stockout_per_unit,
        capacity_per_unit=capacity_per_unit,
    )
    result = run_sweep(
        spec,
        parameter,
        linspace(start, stop, steps),
        ticks=ticks,
        costs=costs,
    )
    if result.error:
        raise ValueError(result.error)
    return result.as_dict()


def replicate_payload(
    spec: ScenarioSpec, *, seeds: int, ticks: int, variant_name: str | None = None
) -> dict[str, Any]:
    """Either a replication of one scenario or a paired comparison against a variant.

    With a variant the arms share each seed, so the reported interval is the
    interval of the *difference*.
    """
    if variant_name:
        other = variant(spec, variant_name)
        payload = compare_paired(spec, other, seeds=seeds, ticks=ticks).as_dict()
        payload["mode"] = "paired"
    else:
        payload = run_replicate(spec, seeds=seeds, ticks=ticks).as_dict()
        payload["mode"] = "replication"
    return payload


def report_payload(
    spec: ScenarioSpec,
    *,
    ticks: int,
    variant_name: str | None = None,
    sweep_parameter: str | None = None,
) -> dict[str, Any]:
    """Markdown, CSV and JSON artefacts for one run, plus a stable digest."""
    comparison = None
    if variant_name:
        comparison = run_compare(spec, variant(spec, variant_name), ticks=ticks)

    sensitivity = None
    if sweep_parameter:
        grid = default_grid(spec, sweep_parameter, steps=8)
        sensitivity = run_sweep(spec, sweep_parameter, grid, ticks=ticks)
        if sensitivity.error:
            raise ValueError(sensitivity.error)

    report = build_report(spec, ticks=ticks, comparison=comparison, sweep=sensitivity)
    return {
        "digest": report.scenario_digest,
        "markdown": report.to_markdown(),
        "json": report.to_json(),
        "csv": report.to_csv(),
        "filename": slug(spec.name),
    }


def slug(name: str) -> str:
    """A filesystem- and URL-safe identifier derived from a scenario name."""
    cleaned = [character.lower() if character.isalnum() else "-" for character in name]
    collapsed = "".join(cleaned)
    while "--" in collapsed:
        collapsed = collapsed.replace("--", "-")
    return collapsed.strip("-") or "scenario"
