"""Offline recording of a scenario.

A recording is the same sequence of frames the live server pushes, produced
without a server and without wall-clock time. That makes it useful in three
places:

* publishing a run to a static host, where there is no Python process to ask;
* attaching the exact frames behind a figure to a report or a bug report;
* golden tests — a recorded frame is a checkable artefact, an animation is not.

The frames are produced through :func:`enrich_frame`, the same function the live
runtime uses, so a recording cannot drift from what the client would have seen.

    >>> recording = record(ScenarioSpec.default(), ticks=8)
    >>> len(recording.frames)
    8
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .demand import DemandSchedule
from .runtime import enrich_frame
from .spec import ScenarioSpec, build_model


@dataclass(slots=True)
class Recording:
    """A scenario plus every frame a client would have received."""

    spec: ScenarioSpec
    frames: list[dict[str, Any]] = field(default_factory=list)
    tick_seconds: float = 0.85

    def __len__(self) -> int:
        return len(self.frames)

    @property
    def weeks(self) -> int:
        """Simulated weeks, one per frame."""
        return len(self.frames)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "spec": self.spec.to_dict(),
            "tick_seconds": self.tick_seconds,
            "frames": self.frames,
        }

    def to_json(self, *, indent: int | None = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, separators=None if indent else (",", ":"))


def record(spec: ScenarioSpec, *, ticks: int | None = None, tick_seconds: float | None = None) -> Recording:
    """Run ``spec`` offline and capture every frame.

    ``ticks`` is the number of weeks to simulate; frame ``i`` is the state after
    week ``i``, so a 30-week recording holds 30 frames.
    """
    steps = int(ticks if ticks is not None else 40)
    if steps < 1:
        raise ValueError("ticks must be >= 1")

    model = build_model(spec)
    schedule = DemandSchedule(spec.demand)
    model.demand_fn = schedule

    # Only stepped frames: each one is the state after that week, labelled with
    # the week it processed. A separate opening snapshot would duplicate week 0
    # and give a chart two samples at the same x.
    frames = [enrich_frame(_idle(model.step()), spec) for _ in range(steps)]

    return Recording(
        spec=spec,
        frames=frames,
        tick_seconds=float(tick_seconds if tick_seconds is not None else (spec.tick_seconds or 0.85)),
    )


def _idle(frame: dict[str, Any]) -> dict[str, Any]:
    """Stamp the playback fields a live frame carries; a recording is never playing."""
    return {**frame, "playing": False, "speed": 1.0}


def load(payload: str | bytes) -> Recording:
    """Rebuild a recording from :meth:`Recording.to_json` output."""
    data = json.loads(payload)
    spec = ScenarioSpec.from_dict(data["spec"])
    return Recording(
        spec=spec,
        frames=data["frames"],
        tick_seconds=float(data.get("tick_seconds", 0.85)),
    )
