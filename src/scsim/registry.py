"""Service registry for pluggable extension points.

The registry exists so that a serialised scenario document can name a policy
by string, while the implementing class lives in application code.  Nothing
here imports a domain: registration is how a domain announces itself.

Registering is idempotent by key, so a plugin can be loaded twice without
producing duplicate entries.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

Factory = Callable[..., Any]

_POLICIES: dict[str, tuple[Factory, dict[str, Any]]] = {}
_FORECASTERS: dict[str, tuple[Factory, dict[str, Any]]] = {}
_ALLOCATIONS: dict[str, tuple[Factory, dict[str, Any]]] = {}
_FULFILMENTS: dict[str, tuple[Factory, dict[str, Any]]] = {}
_KINDS: dict[str, str] = {}


def register_policy(name: str, factory: Factory, *, defaults: dict[str, Any] | None = None) -> None:
    """Expose an ordering policy under ``name``.

    ``defaults`` mirrors the constructor signature so an editor can generate a
    parameter form without importing the class.
    """
    _POLICIES[name] = (factory, dict(defaults or {}))


def register_forecaster(name: str, factory: Factory, *, defaults: dict[str, Any] | None = None) -> None:
    _FORECASTERS[name] = (factory, dict(defaults or {}))


def register_allocation(name: str, factory: Factory, *, defaults: dict[str, Any] | None = None) -> None:
    """Expose a rule for splitting orders across multiple suppliers."""
    _ALLOCATIONS[name] = (factory, dict(defaults or {}))


def register_fulfilment(name: str, factory: Factory, *, defaults: dict[str, Any] | None = None) -> None:
    """Expose a rule for dividing shippable units across waiting customers."""
    _FULFILMENTS[name] = (factory, dict(defaults or {}))


def register_kind(name: str, label: str | None = None) -> None:
    """Expose a stage kind (a node category) to the editor."""
    _KINDS[name] = label or name.replace("_", " ").title()


def make_policy(name: str, params: dict[str, Any] | None = None) -> Any:
    if name not in _POLICIES:
        raise KeyError(f"unknown ordering policy: {name!r}")
    factory, defaults = _POLICIES[name]
    return factory(**{**defaults, **(params or {})})


def make_forecaster(name: str, params: dict[str, Any] | None = None) -> Any:
    if name not in _FORECASTERS:
        raise KeyError(f"unknown forecaster: {name!r}")
    factory, defaults = _FORECASTERS[name]
    return factory(**{**defaults, **(params or {})})


def make_allocation(name: str, params: dict[str, Any] | None = None) -> Any:
    if name not in _ALLOCATIONS:
        raise KeyError(f"unknown allocation policy: {name!r}")
    factory, defaults = _ALLOCATIONS[name]
    return factory(**{**defaults, **(params or {})})


def make_fulfilment(name: str, params: dict[str, Any] | None = None) -> Any:
    if name not in _FULFILMENTS:
        raise KeyError(f"unknown fulfilment policy: {name!r}")
    factory, defaults = _FULFILMENTS[name]
    return factory(**{**defaults, **(params or {})})


def policy_catalog() -> list[dict[str, Any]]:
    return [{"name": n, "params": d} for n, (_f, d) in sorted(_POLICIES.items())]


def forecaster_catalog() -> list[dict[str, Any]]:
    return [{"name": n, "params": d} for n, (_f, d) in sorted(_FORECASTERS.items())]


def allocation_catalog() -> list[dict[str, Any]]:
    return [{"name": n, "params": d} for n, (_f, d) in sorted(_ALLOCATIONS.items())]


def fulfilment_catalog() -> list[dict[str, Any]]:
    return [{"name": n, "params": d} for n, (_f, d) in sorted(_FULFILMENTS.items())]


def kind_catalog() -> list[dict[str, str]]:
    return [{"name": n, "label": label} for n, label in sorted(_KINDS.items())]
