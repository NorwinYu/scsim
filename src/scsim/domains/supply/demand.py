"""End-customer demand as a schedule.

The demand seen by the customer node is a base level with one optional scheduled
surge. Keeping it in a small object rather than a method on the runtime matters
for one reason: the same schedule has to drive a live run and an offline
recording, and two implementations of "when does the surge start" would drift.

The schedule is stateful because the surge is *triggered* by a tick, not
described by one: a run that is rewound or replayed from a different start must
see the surge at the same week, so the state lives with the schedule and is
reset by creating a new one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import cycle guard
    from .spec import DemandSpec


def jitter(tick: int, half_width: int) -> int:
    """A deterministic integer in ``[-half_width, +half_width]`` for ``tick``.

    Deterministic on purpose: the surge makes a run reproducible, so the noise
    on top of it must be too. A run recorded offline and replayed in a browser
    has to show the same customer demand, and a second run of the same scenario
    has to be identical — a seeded RNG would give neither without threading
    state through every caller.
    """
    if half_width <= 0:
        return 0
    x = (tick * 0x9E3779B1 + 0x85EBCA6B) & 0xFFFFFFFF
    x ^= x >> 16
    x = (x * 0x7FEB352D) & 0xFFFFFFFF
    x ^= x >> 15
    x = (x * 0x846CA68B) & 0xFFFFFFFF
    x ^= x >> 16
    return (x % (2 * half_width + 1)) - half_width


class DemandSchedule:
    """``base`` every week, except ``peak`` for ``shock_length`` weeks after the surge.

    >>> schedule = DemandSchedule(DemandSpec(base=4, peak=8, shock_length=2, auto_shock_week=3))
    >>> [schedule(t) for t in range(6)]
    [4, 4, 4, 8, 8, 4]

    ``noise`` adds a deterministic jitter, so the same week always carries the
    same demand: two runs of one scenario are identical, and a recording replays
    exactly.
    """

    __slots__ = ("_shock_until", "auto_shock_week", "base", "noise", "peak", "shock_length")

    def __init__(self, demand: DemandSpec) -> None:
        self.base = int(demand.base)
        self.peak = int(demand.peak)
        self.shock_length = int(demand.shock_length)
        self.auto_shock_week = int(demand.auto_shock_week)
        self.noise = int(getattr(demand, "noise", 0))
        self._shock_until = -1

    def __call__(self, tick: int) -> int:
        if self.auto_shock_week and tick == self.auto_shock_week and self._shock_until < 0:
            self._shock_until = tick + self.shock_length
        value = self.peak if tick < self._shock_until else self.base
        return max(0, value + jitter(tick, self.noise))

    def trigger(self, *, from_tick: int, length: int | None = None) -> None:
        """Start a surge at ``from_tick``, as the UI's "demand surge" button does.

        Composes with a scheduled surge: the schedule keeps whichever window ends
        later, so pressing the button during a scheduled surge extends it rather
        than silently cancelling it.
        """
        span = self.shock_length if length is None else int(length)
        self._shock_until = max(self._shock_until, int(from_tick) + span)

    def reset(self) -> None:
        """Forget a triggered surge, so the schedule can drive a fresh run."""
        self._shock_until = -1

    def series(self, ticks: int) -> list[int]:
        """The demand a fresh run of ``ticks`` weeks would see."""
        self.reset()
        return [self(t) for t in range(ticks)]

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"DemandSchedule(base={self.base}, peak={self.peak}, shock_at={self.auto_shock_week})"
