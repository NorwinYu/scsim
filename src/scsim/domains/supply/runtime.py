"""Scenario-driven runtime for the supply domain.

Adds three things to the generic runtime:

* a live :class:`ScenarioSpec` that can be hot-swapped while the server runs,
* a demand function derived from the spec (base level plus injectable surges),
* the metadata the editor needs to render itself.

Hot-swapping means the low-code editor and a JSON file are the same code path:
both end up in :meth:`apply_spec`.
"""

from __future__ import annotations

from typing import Any

from ...core import Model
from .compare import VARIANT_LABELS
from .demand import DemandSchedule
from .events import frame_events
from ...registry import (
    allocation_catalog,
    forecaster_catalog,
    fulfilment_catalog,
    kind_catalog,
    policy_catalog,
)
from ...viz.runtime import SimRuntime
from .spec import ScenarioSpec, SpecError, build_model


def enrich_frame(frame: dict[str, Any], spec: ScenarioSpec) -> dict[str, Any]:
    """Add the scenario-level fields a client needs, without touching playback state.

    Split out of :meth:`ScenarioRuntime.decorate` so an offline recording produces
    byte-identical frames to the live stream: one definition, two producers.
    """
    enriched = dict(frame)
    enriched["activation"] = spec.activation
    enriched["events"] = frame_events(enriched)
    return enriched


class ScenarioRuntime(SimRuntime):
    """A :class:`SimRuntime` that is driven by a serialisable scenario."""

    def __init__(
        self, spec: ScenarioSpec | None = None, *, tick_seconds: float | None = None
    ) -> None:
        self.spec: ScenarioSpec = spec or ScenarioSpec.default()
        self._schedule = DemandSchedule(self.spec.demand)
        effective = tick_seconds if tick_seconds is not None else (self.spec.tick_seconds or 0.85)
        super().__init__(self._build, tick_seconds=effective)

    # -- construction ------------------------------------------------------- #
    def _build(self) -> Model:
        return build_model(self.spec)

    def configure(self, model: Model) -> None:
        model.demand_fn = self._schedule

    # -- scenario management ------------------------------------------------ #
    def apply_spec(self, document: dict[str, Any]) -> dict[str, Any]:
        """Validate a scenario document and hot-swap the running model."""
        spec = ScenarioSpec.from_dict(document)
        with self._lock:
            self.spec = spec
            self.tick_seconds = float(spec.tick_seconds)
            # A new schedule, so a replayed run sees the surge at the same week
            # as the first one did.
            self._schedule = DemandSchedule(spec.demand)
            self.model = self._create()
            self.playing = True
            frame = self.model.snapshot()
        self._broadcast(frame)
        return self.state()

    def apply_patch(self, operations: list[dict[str, Any]]) -> dict[str, Any]:
        """Apply structural edits without round-tripping the whole document.

        Supported operations::

            {"op": "move",   "from": 0, "to": 2}
            {"op": "remove", "index": 3}
            {"op": "add",    "index": 1, "stage": {...}}

        Raises :class:`~scsim.domains.supply.spec.SpecError` on an invalid
        result, leaving the running scenario untouched.
        """
        spec = self.spec
        for operation in operations:
            op = str(operation.get("op", "")).lower()
            if op == "move":
                spec = spec.moved_stage(int(operation["from"]), int(operation["to"]))
            elif op == "remove":
                if len(spec.stages) <= 2:
                    raise SpecError("a chain needs at least two stages", field_path="stages")
                spec = spec.without_stage(int(operation["index"]))
            elif op == "add":
                from .spec import StageSpec

                stage = StageSpec.from_dict(operation.get("stage") or {}, path="stage")
                spec = spec.with_stage(stage, operation.get("index"))
            else:
                raise SpecError(f"unknown operation: {op!r}", field_path="op")
        return self.apply_spec(spec.to_dict())

    # -- playback extensions ------------------------------------------------ #
    def reset(self) -> None:
        with self._lock:
            self._schedule = DemandSchedule(self.spec.demand)
        super().reset()

    def inject_shock(self) -> None:
        """Begin a demand surge now, for ``shock_length`` weeks."""
        with self._lock:
            self._schedule.trigger(from_tick=self.model.t)

    # -- payloads ----------------------------------------------------------- #
    def decorate(self, frame: dict[str, Any]) -> dict[str, Any]:
        return enrich_frame(super().decorate(frame), self.spec)

    def state(self) -> dict[str, Any]:
        state = super().state()
        state["activation"] = self.spec.activation
        state["stages"] = len(self.spec.stages)
        return state

    def meta(self) -> dict[str, Any]:
        """Everything the editor needs to render itself.

        Delegates to :func:`scsim.viz.api.meta_payload` so the live server and an
        offline export cannot disagree about the shape of this document.
        """
        from ...viz.api import meta_payload

        return meta_payload(self.spec, state=self.state())
