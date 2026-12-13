"""Declarative scenario specification.

A scenario is data, not code.  That is what makes the same model definition
usable from three places: a Python script, a JSON file checked into a repo, or
a browser editor that posts the document back to the runtime.

The specification is intentionally narrow.  It describes a **linear chain** of
stages.  Branching supply networks are supported by :class:`~scsim.core.Topology`
but require an allocation policy on :class:`~scsim.nodes.SupplyNode`; that is a
documented extension point, not a hidden limitation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ...core import Model
from .nodes import NodeKind, SupplyNode, wire
from ...registry import make_forecaster, make_policy

_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 _-]{0,15}$")

MIN_STAGES = 2
MAX_STAGES = 8
MAX_LEAD_TIME = 8


class SpecError(ValueError):
    """Raised when a scenario document fails validation.

    Carries a machine-readable ``field`` path so an editor can highlight the
    offending control rather than showing a generic error toast.
    """

    def __init__(self, message: str, *, field_path: str = "") -> None:
        super().__init__(message)
        self.field_path = field_path


@dataclass(slots=True)
class PolicySpec:
    """Serialised form of an ordering policy or forecaster."""

    name: str
    params: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Any, *, path: str) -> "PolicySpec":
        if not isinstance(data, dict):
            raise SpecError("expected an object", field_path=path)
        name = data.get("name")
        if not isinstance(name, str) or not name:
            raise SpecError("policy name is required", field_path=f"{path}.name")
        params = data.get("params") or {}
        if not isinstance(params, dict):
            raise SpecError("params must be an object", field_path=f"{path}.params")
        return cls(name=name, params=dict(params))

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "params": dict(self.params)}


@dataclass(slots=True)
class StageSpec:
    """One stage of the chain."""

    id: str
    kind: str = NodeKind.DISTRIBUTOR.value
    lead_time: int = 2
    init_inventory: int = 20
    policy: PolicySpec = field(
        default_factory=lambda: PolicySpec("order_up_to", {"safety_stock": 4.0})
    )
    forecaster: PolicySpec = field(
        default_factory=lambda: PolicySpec("moving_average", {"window": 4})
    )

    @classmethod
    def from_dict(cls, data: Any, *, path: str) -> "StageSpec":
        if not isinstance(data, dict):
            raise SpecError("expected an object", field_path=path)

        sid = str(data.get("id", "")).strip()
        if not _ID_RE.match(sid):
            raise SpecError(
                "id must start with a letter and contain at most 16 "
                "letters, digits, spaces, '_' or '-'",
                field_path=f"{path}.id",
            )

        kind = str(data.get("kind", NodeKind.DISTRIBUTOR.value))
        if kind not in {k.value for k in NodeKind}:
            raise SpecError(f"unknown kind: {kind!r}", field_path=f"{path}.kind")

        lead_time = int(data.get("lead_time", 2))
        if not 1 <= lead_time <= MAX_LEAD_TIME:
            raise SpecError(
                f"lead_time must be between 1 and {MAX_LEAD_TIME}",
                field_path=f"{path}.lead_time",
            )

        init_inventory = int(data.get("init_inventory", 20))
        if init_inventory < 0:
            raise SpecError("init_inventory must be >= 0", field_path=f"{path}.init_inventory")

        return cls(
            id=sid,
            kind=kind,
            lead_time=lead_time,
            init_inventory=init_inventory,
            policy=PolicySpec.from_dict(data.get("policy") or {}, path=f"{path}.policy"),
            forecaster=PolicySpec.from_dict(
                data.get("forecaster") or {}, path=f"{path}.forecaster"
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "lead_time": self.lead_time,
            "init_inventory": self.init_inventory,
            "policy": self.policy.to_dict(),
            "forecaster": self.forecaster.to_dict(),
        }


@dataclass(slots=True)
class DemandSpec:
    """End-customer demand generator.

    ``noise`` is the half-width of a uniform integer jitter added to ``base``;
    zero gives a clean, deterministic signal, which is preferable when the
    point of the run is to isolate the bullwhip effect.
    """

    base: int = 4
    peak: int = 8
    shock_length: int = 4
    noise: int = 0
    auto_shock_week: int = 0

    @classmethod
    def from_dict(cls, data: Any, *, path: str) -> "DemandSpec":
        data = data or {}
        if not isinstance(data, dict):
            raise SpecError("expected an object", field_path=path)
        base = int(data.get("base", 4))
        peak = int(data.get("peak", 8))
        if base < 0 or peak < 0:
            raise SpecError("demand must be non-negative", field_path=path)
        if peak < base:
            raise SpecError("peak must be >= base", field_path=f"{path}.peak")
        auto_shock_week = int(data.get("auto_shock_week", 0))
        if auto_shock_week < 0:
            raise SpecError("auto_shock_week must be >= 0", field_path=f"{path}.auto_shock_week")
        return cls(
            base=base,
            peak=peak,
            shock_length=int(data.get("shock_length", 4)),
            noise=int(data.get("noise", 0)),
            auto_shock_week=auto_shock_week,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "base": self.base,
            "peak": self.peak,
            "shock_length": self.shock_length,
            "noise": self.noise,
            "auto_shock_week": self.auto_shock_week,
        }


@dataclass(slots=True)
class ScenarioSpec:
    """A complete, serialisable model definition."""

    stages: list[StageSpec]
    demand: DemandSpec = field(default_factory=DemandSpec)
    activation: str = "sync"
    tick_seconds: float = 0.85
    seed: int = 0
    name: str = "Supply chain"

    # -- serialisation ------------------------------------------------------ #
    @classmethod
    def from_dict(cls, data: Any) -> "ScenarioSpec":
        if not isinstance(data, dict):
            raise SpecError("scenario must be an object", field_path="")
        raw_stages = data.get("stages")
        if not isinstance(raw_stages, list):
            raise SpecError("stages must be an array", field_path="stages")
        if not MIN_STAGES <= len(raw_stages) <= MAX_STAGES:
            raise SpecError(
                f"a chain needs between {MIN_STAGES} and {MAX_STAGES} stages",
                field_path="stages",
            )

        stages = [
            StageSpec.from_dict(item, path=f"stages[{index}]")
            for index, item in enumerate(raw_stages)
        ]

        seen: set[str] = set()
        for index, stage in enumerate(stages):
            key = stage.id.lower()
            if key in seen:
                raise SpecError(f"duplicate stage id: {stage.id!r}", field_path=f"stages[{index}].id")
            seen.add(key)

        activation = str(data.get("activation", "sync")).lower()
        if activation not in {"sync", "async"}:
            raise SpecError("activation must be 'sync' or 'async'", field_path="activation")

        return cls(
            stages=stages,
            demand=DemandSpec.from_dict(data.get("demand"), path="demand"),
            activation=activation,
            tick_seconds=float(data.get("tick_seconds", 0.85)),
            seed=int(data.get("seed", 0)),
            name=str(data.get("name", "Supply chain")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "activation": self.activation,
            "tick_seconds": self.tick_seconds,
            "seed": self.seed,
            "demand": self.demand.to_dict(),
            "stages": [stage.to_dict() for stage in self.stages],
        }

    @classmethod
    def default(cls) -> "ScenarioSpec":
        """Five-stage reference chain: retailer to supplier, equal lead times."""
        chain = [
            ("Retail", NodeKind.RETAILER),
            ("Wholesale", NodeKind.WHOLESALER),
            ("Distributor", NodeKind.DISTRIBUTOR),
            ("Factory", NodeKind.FACTORY),
            ("Supplier", NodeKind.SUPPLIER),
        ]
        return cls(
            name="Five-stage bullwhip",
            stages=[StageSpec(id=aid, kind=kind.value, lead_time=2) for aid, kind in chain],
            demand=DemandSpec(base=4, peak=8, shock_length=4, noise=0, auto_shock_week=10),
        )

    # -- convenience -------------------------------------------------------- #
    def with_stage(self, stage: StageSpec, index: int | None = None) -> "ScenarioSpec":
        stages = list(self.stages)
        if index is None or index >= len(stages):
            stages.append(stage)
        else:
            stages[index] = stage
        return ScenarioSpec(
            stages=stages,
            demand=self.demand,
            activation=self.activation,
            tick_seconds=self.tick_seconds,
            seed=self.seed,
            name=self.name,
        )

    def without_stage(self, index: int) -> "ScenarioSpec":
        stages = [s for i, s in enumerate(self.stages) if i != index]
        return ScenarioSpec(
            stages=stages,
            demand=self.demand,
            activation=self.activation,
            tick_seconds=self.tick_seconds,
            seed=self.seed,
            name=self.name,
        )

    def moved_stage(self, source: int, target: int) -> "ScenarioSpec":
        """Move a stage within the chain — the drag-to-reorder operation."""
        stages = list(self.stages)
        if 0 <= source < len(stages):
            stage = stages.pop(source)
            target = max(0, min(len(stages), target))
            stages.insert(target, stage)
        return ScenarioSpec(
            stages=stages,
            demand=self.demand,
            activation=self.activation,
            tick_seconds=self.tick_seconds,
            seed=self.seed,
            name=self.name,
        )


def build_model(spec: ScenarioSpec) -> Model:
    """Materialise a :class:`ScenarioSpec` into a runnable model."""
    model = Model(activation=spec.activation, seed=spec.seed)

    nodes: list[SupplyNode] = []
    for stage in spec.stages:
        node = SupplyNode(
            model,
            stage.id,
            kind=NodeKind(stage.kind),
            lead_time=stage.lead_time,
            init_inventory=stage.init_inventory,
            policy=make_policy(stage.policy.name, stage.policy.params),
            forecaster=make_forecaster(stage.forecaster.name, stage.forecaster.params),
        )
        model.register(node)
        nodes.append(node)

    wire(nodes)

    for downstream, upstream in zip(nodes, nodes[1:]):
        model.topology.link(upstream.aid, downstream.aid, lead_time=upstream.lead_time)

    model.demand_sink = nodes[0].receive_order
    return model


def default_spec() -> ScenarioSpec:
    """Backwards-compatible alias for :meth:`ScenarioSpec.default`."""
    return ScenarioSpec.default()
