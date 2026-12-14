"""Allocation policies for branching networks.

A branching chain raises two questions that a linear chain never asks:

1. **Upstream (ordering):** a stage needs N units and has several suppliers.
   How is N split?
2. **Downstream (fulfilment):** a stage can ship S units and several customers
   are waiting. Who gets served?

Both are policy decisions, not engine mechanics — fair-share fulfilment and
priority fulfilment produce different service levels from identical inventory,
and a newsvendor split orders differently from a proportional one.  The engine
exposes the seams; the domain supplies the answer.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable


# --------------------------------------------------------------------------- #
# Ordering upstream
# --------------------------------------------------------------------------- #
@runtime_checkable
class AllocationPolicy(Protocol):
    """Split an order across several suppliers."""

    def split(self, quantity: int, targets: Sequence[str]) -> dict[str, int]: ...


class Even:
    """Divide as evenly as possible; the remainder goes to the earliest target.

    Deterministic by construction — random tie-breaking would make runs
    irreproducible for no modelling benefit.
    """

    __slots__ = ()

    def split(self, quantity: int, targets: Sequence[str]) -> dict[str, int]:
        if not targets or quantity <= 0:
            return {target: 0 for target in targets}
        base, remainder = divmod(int(quantity), len(targets))
        return {
            target: base + (1 if index < remainder else 0)
            for index, target in enumerate(targets)
        }


class Priority:
    """Fill the first supplier first, then the next, and so on.

    Models a qualified-supplier list ordered by preference — the usual
    arrangement when one supplier is cheaper or has a shorter lead time.
    """

    __slots__ = ()

    def split(self, quantity: int, targets: Sequence[str]) -> dict[str, int]:
        remaining = max(0, int(quantity))
        result: dict[str, int] = {}
        for target in targets:
            if remaining <= 0:
                result[target] = 0
            else:
                # A priority supplier absorbs the whole requirement; capacity
                # limits would be the natural next refinement.
                result[target] = remaining
                remaining = 0
        return result


class Weighted:
    """Split proportionally to fixed weights (e.g. contract share)."""

    __slots__ = ("weights",)

    def __init__(self, weights: dict[str, float] | None = None) -> None:
        self.weights = dict(weights or {})

    def split(self, quantity: int, targets: Sequence[str]) -> dict[str, int]:
        if not targets or quantity <= 0:
            return {target: 0 for target in targets}
        weight = {target: max(0.0, self.weights.get(target, 1.0)) for target in targets}
        total = sum(weight.values()) or 1.0
        raw = {target: int(quantity) * weight[target] / total for target in targets}
        result = {target: int(value) for target, value in raw.items()}
        # Hand the rounding remainder to the largest share so the total is exact.
        short = int(quantity) - sum(result.values())
        if short > 0:
            ranked = sorted(targets, key=lambda t: raw[t], reverse=True)
            for index in range(short):
                result[ranked[index % len(ranked)]] += 1
        return result


# --------------------------------------------------------------------------- #
# Fulfilment downstream
# --------------------------------------------------------------------------- #
@runtime_checkable
class FulfilmentPolicy(Protocol):
    """Distribute the units a stage can ship across waiting customers."""

    def allocate(self, available: float, needs: dict[str, float]) -> dict[str, float]: ...


class FairShare:
    """Give every customer the same fraction of what they asked for.

    The default because it is what most planners mean by "fair", and because it
    degrades gracefully: when stock is plentiful everyone is served in full.
    """

    __slots__ = ()

    def allocate(self, available: float, needs: dict[str, float]) -> dict[str, float]:
        total = sum(needs.values())
        if total <= 0 or available <= 0:
            return {customer: 0.0 for customer in needs}
        if available >= total:
            return dict(needs)
        ratio = available / total
        return {customer: amount * ratio for customer, amount in needs.items()}


class Sequential:
    """Serve customers in the order they appear — first come, first served.

    Models a priority customer list: one account is protected at the expense of
    the others.  Comparing this with :class:`FairShare` is the fastest way to
    see that allocation policy, not inventory, drives service level.
    """

    __slots__ = ()

    def allocate(self, available: float, needs: dict[str, float]) -> dict[str, float]:
        remaining = max(0.0, available)
        result: dict[str, float] = {}
        for customer, amount in needs.items():
            shipped = min(remaining, amount)
            result[customer] = shipped
            remaining -= shipped
        return result
