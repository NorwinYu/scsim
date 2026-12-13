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
from ...registry import (
    allocation_catalog,
    forecaster_catalog,
    fulfilment_catalog,
    kind_catalog,
    policy_catalog,
)
from ...viz.runtime import SimRuntime
from .spec import ScenarioSpec, SpecError, build_model


class ScenarioRuntime(SimRuntime):
    """A :class:`SimRuntime` that is driven by a serialisable scenario."""

    def __init__(
        self, spec: ScenarioSpec | None = None, *, tick_seconds: float | None = None
    ) -> None:
        self.spec: ScenarioSpec = spec or ScenarioSpec.default()
        self._shock_until = -1
        effective = tick_seconds if tick_seconds is not None else (self.spec.tick_seconds or 0.85)
        super().__init__(self._build, tick_seconds=effective)

    # -- construction ------------------------------------------------------- #
    def _build(self) -> Model:
        return build_model(self.spec)

    def configure(self, model: Model) -> None:
        model.demand_fn = self._demand

    def _demand(self, tick: int) -> int:
        """End-customer demand: base level, or the surge level during a shock.

        A scenario may schedule one surge (``demand.auto_shock_week``) so that a
        freshly opened run demonstrates amplification without user input.
        """
        scheduled = self.spec.demand.auto_shock_week
        if scheduled and tick == scheduled and self._shock_until < 0:
            self._shock_until = tick + self.spec.demand.shock_length
        if tick < self._shock_until:
            return self.spec.demand.peak
        return self.spec.demand.base

    # -- scenario management ------------------------------------------------ #
    def apply_spec(self, document: dict[str, Any]) -> dict[str, Any]:
        """Validate a scenario document and hot-swap the running model."""
        spec = ScenarioSpec.from_dict(document)
        with self._lock:
            self.spec = spec
            self.tick_seconds = float(spec.tick_seconds)
            self._shock_until = -1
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
            self._shock_until = -1
        super().reset()

    def inject_shock(self) -> None:
        """Begin a demand surge on the next tick."""
        with self._lock:
            self._shock_until = self.model.t + self.spec.demand.shock_length

    # -- payloads ----------------------------------------------------------- #
    def decorate(self, frame: dict[str, Any]) -> dict[str, Any]:
        enriched = super().decorate(frame)
        enriched["activation"] = self.spec.activation
        return enriched

    def state(self) -> dict[str, Any]:
        state = super().state()
        state["activation"] = self.spec.activation
        state["stages"] = len(self.spec.stages)
        return state

    def meta(self) -> dict[str, Any]:
        """Everything the editor needs to render itself."""
        return {
            "spec": self.spec.to_dict(),
            "catalogs": {
                "policies": policy_catalog(),
                "forecasters": forecaster_catalog(),
                "allocations": allocation_catalog(),
                "fulfilments": fulfilment_catalog(),
                "kinds": kind_catalog(),
            },
            "limits": {"min_stages": 2, "max_stages": 8, "max_lead_time": 8},
            "variants": [
                {"name": name, "label": label}
                for name, label in VARIANT_LABELS.items()
            ],
            "state": self.state(),
        }
