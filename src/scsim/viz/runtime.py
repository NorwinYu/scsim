"""Generic playback runtime.

Owns one :class:`~scsim.core.Model` and everything about *watching* it: tick
cadence, pause/play, speed, and fan-out to subscribers.  It has no knowledge of
what the model simulates — an application supplies a factory callable and may
override :meth:`configure` to attach domain behaviour.

Keeping this layer domain-free is what allows the same HTTP host to stream a
supply chain, an epidemic, or a queueing network.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from typing import Any

from ..core import Model

ModelFactory = Callable[[], Model]

#: Per-subscriber frame buffer.  A slow browser tab must never stall the clock.
SUBSCRIBER_BUFFER = 64


class SimRuntime:
    """Plays a model back at a wall-clock cadence.

    Parameters
    ----------
    factory:
        Zero-argument callable returning a fresh, fully wired model.  Called on
        construction and on every :meth:`reset`.
    tick_seconds:
        Wall-clock seconds per tick at speed 1.0.
    """

    #: Set by runtimes that are driven by a scenario document. The generic
    #: runtime leaves it ``None``, and the HTTP layer uses that to decide whether
    #: the scenario, compare, sweep and report routes apply. Declared as a class
    #: attribute, not assigned in ``__init__``: a subclass sets it *before*
    #: calling ``super().__init__``, and an assignment here would erase it.
    spec: Any = None

    def __init__(self, factory: ModelFactory, *, tick_seconds: float = 0.85) -> None:
        self._factory = factory
        self._lock = threading.RLock()
        self._subscribers: list[queue.Queue[dict[str, Any]]] = []
        self._stop = threading.Event()

        self.tick_seconds = float(tick_seconds)
        self.speed = 1.0
        self.playing = True

        self.model: Model = self._create()

        self._thread = threading.Thread(
            target=self._loop, name=f"scsim-runtime-{id(self):x}", daemon=True
        )
        self._thread.start()

    # -- construction ------------------------------------------------------- #
    def _create(self) -> Model:
        model = self._factory()
        self.configure(model)
        return model

    def configure(self, model: Model) -> None:
        """Hook for subclasses to attach demand functions or instrumentation."""

    def apply_spec(self, document: dict[str, Any]) -> dict[str, Any]:
        """Replace the running scenario. Only scenario-driven runtimes support it."""
        raise NotImplementedError(f"{type(self).__name__} has no scenario")

    # -- playback ----------------------------------------------------------- #
    def reset(self) -> None:
        with self._lock:
            self.model = self._create()
            self.playing = True
            frame = self.model.snapshot()
        self._broadcast(frame)

    def set_playing(self, playing: bool) -> None:
        with self._lock:
            self.playing = bool(playing)

    def set_speed(self, speed: float) -> None:
        with self._lock:
            self.speed = max(0.25, min(8.0, float(speed)))

    def step_once(self) -> dict[str, Any]:
        with self._lock:
            frame = self.model.step()
        self._broadcast(frame)
        return frame

    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "week": self.model.t,
                "playing": self.playing,
                "speed": self.speed,
                "tick_seconds": self.tick_seconds,
            }

    # -- subscription ------------------------------------------------------- #
    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        channel: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=SUBSCRIBER_BUFFER)
        with self._lock:
            self._subscribers.append(channel)
        return channel

    def unsubscribe(self, channel: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            if channel in self._subscribers:
                self._subscribers.remove(channel)

    def _broadcast(self, frame: dict[str, Any]) -> None:
        payload = self.decorate(frame)
        with self._lock:
            targets = list(self._subscribers)
        for channel in targets:
            try:
                channel.put_nowait(payload)
            except queue.Full:
                try:  # drop the stale frame; the viewer only needs the newest
                    channel.get_nowait()
                    channel.put_nowait(payload)
                except queue.Empty:  # pragma: no cover - race with the reader
                    pass

    # -- payloads ----------------------------------------------------------- #
    def decorate(self, frame: dict[str, Any]) -> dict[str, Any]:
        """Attach playback state so a client never needs a second request."""
        with self._lock:
            enriched = dict(frame)
            enriched["playing"] = self.playing
            enriched["speed"] = self.speed
        return enriched

    def current_frame(self) -> dict[str, Any]:
        with self._lock:
            frame = self.model.frames[-1] if self.model.frames else self.model.snapshot()
            return self.decorate(frame)

    def meta(self) -> dict[str, Any]:
        """Application-specific metadata.  Overridden by domain runtimes."""
        return {"state": self.state()}

    # -- background loop ---------------------------------------------------- #
    def _loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                playing = self.playing
                interval = self.tick_seconds / max(0.25, self.speed)
            if playing:
                self.step_once()
            self._stop.wait(interval)

    def close(self) -> None:
        self._stop.set()
