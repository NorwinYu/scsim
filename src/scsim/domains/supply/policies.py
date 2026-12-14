"""Pluggable policy layer: forecasters and ordering rules.

Forecasting and ordering are kept as separate Protocols on purpose.  In a
real project "is the forecast accurate" and "given a forecast, how much do we
order" are independent improvement axes, and conflating them leads teams to
blame the forecast for what is actually an ordering-policy amplification.

``Forecaster``   maps a demand history to a next-period estimate.
``OrderPolicy``  maps (forecast, inventory position, lead time) to a quantity.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Protocol, runtime_checkable


# --------------------------------------------------------------------------- #
# Forecasting
# --------------------------------------------------------------------------- #
@runtime_checkable
class Forecaster(Protocol):
    """Estimate the next period's demand from observed history."""

    def predict(self, history: Sequence[float]) -> float: ...


class MovingAverage:
    """Mean of the last ``window`` observations.

    Lag originates here: after a step change the average needs roughly
    ``window / 2`` periods to close half the gap.  That lag, combined with the
    order policy's gain, is the dominant micro-cause of the bullwhip effect.
    """

    __slots__ = ("window",)

    def __init__(self, window: int = 4) -> None:
        if window < 1:
            raise ValueError("window must be >= 1")
        self.window = window

    def predict(self, history: Sequence[float]) -> float:
        if not history:
            return 0.0
        tail = history[-self.window :]
        return sum(tail) / len(tail)

    def __repr__(self) -> str:  # pragma: no cover
        return f"MovingAverage(window={self.window})"


class ExponentialSmoothing:
    """Exponentially weighted moving average.

    ``alpha`` trades responsiveness against noise rejection; ``alpha=1.0``
    degenerates to "last observation".
    """

    __slots__ = ("_state", "alpha")

    def __init__(self, alpha: float = 0.3) -> None:
        if not 0.0 < alpha <= 1.0:
            raise ValueError("alpha must be in (0, 1]")
        self.alpha = alpha
        self._state: float | None = None

    def predict(self, history: Sequence[float]) -> float:
        if self._state is None:
            self._state = float(history[-1]) if history else 0.0
        elif history:
            self._state = self.alpha * history[-1] + (1.0 - self.alpha) * self._state
        return self._state

    def __repr__(self) -> str:  # pragma: no cover
        return f"ExponentialSmoothing(alpha={self.alpha})"


# --------------------------------------------------------------------------- #
# Ordering
# --------------------------------------------------------------------------- #
@runtime_checkable
class OrderPolicy(Protocol):
    """Decide how much to order from the upstream stage."""

    def order(self, *, forecast: float, position: float, lead_time: int) -> int: ...


class OrderUpTo:
    """Base-stock (order-up-to) policy.

    Target level::

        target = forecast * (lead_time + 1) + safety_stock
        order  = max(0, target - position)

    The sensitivity of the order quantity to the forecast is ``lead_time + 1``.
    A longer lead time therefore does not merely delay replenishment, it
    *amplifies* the response to forecast error.  This is the second micro-cause
    of the bullwhip effect and the reason lead-time reduction is disproportionately
    valuable.
    """

    __slots__ = ("safety_stock",)

    def __init__(self, safety_stock: float = 4.0) -> None:
        self.safety_stock = safety_stock

    def order(self, *, forecast: float, position: float, lead_time: int) -> int:
        target = forecast * (lead_time + 1) + self.safety_stock
        return max(0, round(target - position))

    def __repr__(self) -> str:  # pragma: no cover
        return f"OrderUpTo(safety_stock={self.safety_stock})"


class SS:
    """Classic (s, S) policy: reorder to ``S`` when position drops to ``s``.

    Produces batching, which is the third micro-cause: orders arrive in
    pulses rather than smoothly, so upstream sees variance the customer
    never generated.
    """

    __slots__ = ("S", "s")

    def __init__(self, s: float = 10.0, S: float = 30.0) -> None:
        if S <= s:
            raise ValueError("S must be greater than s")
        self.s = s
        self.S = S

    def order(self, *, forecast: float, position: float, lead_time: int) -> int:
        if position <= self.s:
            return max(0, round(self.S - position))
        return 0

    def __repr__(self) -> str:  # pragma: no cover
        return f"SS(s={self.s}, S={self.S})"


class Constant:
    """Order a fixed quantity every period.

    Useful as a control arm: it ignores demand entirely, so any oscillation
    it produces is attributable to the environment, not to forecasting.
    """

    __slots__ = ("quantity",)

    def __init__(self, quantity: int = 4) -> None:
        self.quantity = quantity

    def order(self, *, forecast: float, position: float, lead_time: int) -> int:
        return self.quantity


# --------------------------------------------------------------------------- #
# Statistics helpers
# --------------------------------------------------------------------------- #
def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def variance(values: Sequence[float]) -> float:
    """Sample variance (Bessel-corrected)."""
    if len(values) < 2:
        return 0.0
    mu = mean(values)
    return sum((v - mu) ** 2 for v in values) / (len(values) - 1)


def coefficient_of_variation(values: Sequence[float]) -> float:
    """Standard deviation divided by mean.

    Preferred over raw variance for bullwhip measurement because it is
    scale-free: a tier ordering 1000 units with sigma 100 is as volatile as
    one ordering 10 with sigma 1.
    """
    mu = mean(values)
    if mu == 0:
        return 0.0
    return math.sqrt(variance(values)) / mu


def bullwhip(orders: Sequence[float], demand: Sequence[float]) -> float:
    """Bullwhip coefficient: CV(orders) / CV(demand).

    Values above 1.0 mean the tier amplifies demand variability.
    Returns ``nan`` when demand has no variation to amplify.
    """
    baseline = coefficient_of_variation(demand)
    if baseline == 0:
        return float("nan")
    return coefficient_of_variation(orders) / baseline
