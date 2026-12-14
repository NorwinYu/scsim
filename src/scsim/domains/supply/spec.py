"""Declarative scenario specification.

A scenario is data, not code.  That is what makes the same model definition
usable from three places: a Python script, a JSON file checked into a repo, or
a browser editor that posts the document back to the runtime.

A specification describes a set of stages plus the edges between them.  Omitting
``edges`` yields a linear chain in stage order, which keeps the common case
terse; supplying ``edges`` describes any acyclic network, and the validator
rejects cycles before a model is ever built.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from ...core import Model
from .allocation import AllocationPolicy, Even, FairShare, FulfilmentPolicy, Priority, Sequential, Weighted
from .nodes import NodeKind, SupplyNode, link, wire
from ...registry import make_allocation, make_fulfilment, make_forecaster, make_policy

_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 _-]{0,15}$")

#: Applied when a stage omits a field, so a partial document is still valid.
DEFAULT_POLICY = {"name": "order_up_to", "params": {"safety_stock": 4.0}}
DEFAULT_FORECASTER = {"name": "moving_average", "params": {"window": 4}}

MIN_STAGES = 2
#: Validation ceiling. The editor offers far fewer because eight boxes is about
#: as many as a person can compare at once, but a benchmark or a study may
#: legitimately build a longer chain.
MAX_STAGES = 64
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
    capacity: int | None = None
    lead_jitter: int = 0
    yield_mean: float = 1.0
    yield_sd: float = 0.0
    allocation: PolicySpec = field(default_factory=lambda: PolicySpec("even"))
    fulfilment: PolicySpec = field(default_factory=lambda: PolicySpec("fair_share"))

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

        lead_jitter = int(data.get("lead_jitter", 0))
        if not 0 <= lead_jitter <= 4:
            raise SpecError(
                "lead_jitter must be between 0 and 4", field_path=f"{path}.lead_jitter"
            )

        yield_mean = float(data.get("yield_mean", 1.0))
        if not 0.0 <= yield_mean <= 1.0:
            raise SpecError(
                "yield_mean must be between 0 and 1", field_path=f"{path}.yield_mean"
            )

        yield_sd = float(data.get("yield_sd", 0.0))
        if not 0.0 <= yield_sd <= 0.5:
            raise SpecError(
                "yield_sd must be between 0 and 0.5", field_path=f"{path}.yield_sd"
            )

        raw_capacity = data.get("capacity")
        capacity: int | None = None
        if raw_capacity is not None:
            capacity = int(raw_capacity)
            if capacity < 0:
                raise SpecError("capacity must be >= 0", field_path=f"{path}.capacity")

        return cls(
            id=sid,
            kind=kind,
            lead_time=lead_time,
            init_inventory=init_inventory,
            capacity=capacity,
            lead_jitter=lead_jitter,
            yield_mean=yield_mean,
            yield_sd=yield_sd,
            policy=PolicySpec.from_dict(
                data.get("policy") or DEFAULT_POLICY, path=f"{path}.policy"
            ),
            forecaster=PolicySpec.from_dict(
                data.get("forecaster") or DEFAULT_FORECASTER, path=f"{path}.forecaster"
            ),
            allocation=PolicySpec.from_dict(
                data.get("allocation") or {"name": "even"}, path=f"{path}.allocation"
            ),
            fulfilment=PolicySpec.from_dict(
                data.get("fulfilment") or {"name": "fair_share"},
                path=f"{path}.fulfilment",
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "lead_time": self.lead_time,
            "init_inventory": self.init_inventory,
            "capacity": self.capacity,
            "lead_jitter": self.lead_jitter,
            "yield_mean": self.yield_mean,
            "yield_sd": self.yield_sd,
            "policy": self.policy.to_dict(),
            "forecaster": self.forecaster.to_dict(),
            "allocation": self.allocation.to_dict(),
            "fulfilment": self.fulfilment.to_dict(),
        }


@dataclass(slots=True)
class EdgeSpec:
    """A supplier -> customer relationship."""

    source: str          # upstream: the stage that ships
    target: str          # downstream: the stage that receives

    @classmethod
    def from_dict(cls, data: Any, *, path: str) -> "EdgeSpec":
        if not isinstance(data, dict):
            raise SpecError("expected an object", field_path=path)
        source = str(data.get("from", "")).strip()
        target = str(data.get("to", "")).strip()
        if not source or not target:
            raise SpecError("edge needs 'from' and 'to'", field_path=path)
        if source == target:
            raise SpecError("an edge cannot connect a stage to itself", field_path=path)
        return cls(source=source, target=target)

    def to_dict(self) -> dict[str, str]:
        return {"from": self.source, "to": self.target}


@dataclass(slots=True)
class DisruptionSpec:
    """A scheduled stop at one stage.

    Discrete rather than continuous: the plant stops for a number of periods and
    then restarts. Recovery is governed by lead times and policy, not by the
    event itself, which is exactly what makes it interesting.
    """

    stage: str
    start: int
    weeks: int = 2
    factor: float = 0.0

    @classmethod
    def from_dict(cls, data: Any, *, path: str, known: set[str]) -> "DisruptionSpec":
        if not isinstance(data, dict):
            raise SpecError("expected an object", field_path=path)

        stage = str(data.get("stage", "")).strip()
        if stage not in known:
            raise SpecError(f"unknown stage {stage!r}", field_path=f"{path}.stage")

        start = int(data.get("start", 0))
        if start < 0:
            raise SpecError("start must be >= 0", field_path=f"{path}.start")

        weeks = int(data.get("weeks", 2))
        if weeks < 1:
            raise SpecError("weeks must be >= 1", field_path=f"{path}.weeks")

        factor = float(data.get("factor", 0.0))
        if not 0.0 <= factor <= 1.0:
            raise SpecError("factor must be between 0 and 1", field_path=f"{path}.factor")

        return cls(stage=stage, start=start, weeks=weeks, factor=factor)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "start": self.start,
            "weeks": self.weeks,
            "factor": self.factor,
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

    def series(self, ticks: int) -> list[int]:
        """Materialise the demand curve over ``ticks`` periods.

        One surge, positioned by ``auto_shock_week``; zero disables it, and
        ``noise`` adds a jitter that is a function of the week alone. Both arms
        of a comparison replay this list, so a difference in outcome is
        attributable to the model and not to the demand.

        Delegates to :class:`~scsim.domains.supply.demand.DemandSchedule` so the
        live run, an offline recording and an analysis sweep cannot disagree
        about what the customer asked for.
        """
        from .demand import DemandSchedule

        return DemandSchedule(self).series(ticks)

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
    edges: list[EdgeSpec] = field(default_factory=list)
    disruptions: list[DisruptionSpec] = field(default_factory=list)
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

        raw_edges = data.get("edges") or []
        if not isinstance(raw_edges, list):
            raise SpecError("edges must be an array", field_path="edges")
        edges = [
            EdgeSpec.from_dict(item, path=f"edges[{index}]")
            for index, item in enumerate(raw_edges)
        ]

        known = {stage.id for stage in stages}

        raw_disruptions = data.get("disruptions") or []
        if not isinstance(raw_disruptions, list):
            raise SpecError("disruptions must be an array", field_path="disruptions")
        disruptions = [
            DisruptionSpec.from_dict(item, path=f"disruptions[{index}]", known=known)
            for index, item in enumerate(raw_disruptions)
        ]
        for index, edge in enumerate(edges):
            for side, name in (("from", edge.source), ("to", edge.target)):
                if name not in known:
                    raise SpecError(
                        f"unknown stage {name!r}", field_path=f"edges[{index}].{side}"
                    )

        if edges:
            try:
                _validate_acyclic(stages, edges)
            except ValueError as exc:
                raise SpecError(str(exc), field_path="edges") from exc

        activation = str(data.get("activation", "sync")).lower()
        if activation not in {"sync", "async"}:
            raise SpecError("activation must be 'sync' or 'async'", field_path="activation")

        return cls(
            stages=stages,
            edges=edges,
            disruptions=disruptions,
            demand=DemandSpec.from_dict(data.get("demand"), path="demand"),
            activation=activation,
            tick_seconds=float(data.get("tick_seconds", 0.85)),
            seed=int(data.get("seed", 0)),
            name=str(data.get("name", "Supply chain")),
        )

    def digest(self) -> str:
        """Stable identifier for this scenario: a hash of its canonical JSON.

        The same scenario always hashes the same way, so a recording, a report and
        a screenshot can be tied back to the exact input that produced them.
        """
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "activation": self.activation,
            "edges": [edge.to_dict() for edge in self.edges],
            "disruptions": [item.to_dict() for item in self.disruptions],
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

    # -- topology ----------------------------------------------------------- #
    def resolved_edges(self) -> list[EdgeSpec]:
        """Edges in effect.

        When ``self.edges`` is empty the specification is a linear chain in
        stage order, and the chain is materialised here rather than at build
        time so that callers (metrics, visualizer, editor) all see the same
        structure.
        """
        if self.edges:
            return list(self.edges)
        return [
            EdgeSpec(source=self.stages[i + 1].id, target=self.stages[i].id)
            for i in range(len(self.stages) - 1)
        ]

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
    """Materialise a :class:`ScenarioSpec` into a runnable model.

    The result is a DAG in the general case.  Demand enters at every stage with
    no customer (usually exactly one) and is divided evenly when there are
    several.
    """
    model = Model(activation=spec.activation, seed=spec.seed)

    outages: dict[str, list[tuple[int, int, float]]] = {}
    for item in spec.disruptions:
        outages.setdefault(item.stage, []).append(
            (item.start, item.start + item.weeks, item.factor)
        )

    nodes: dict[str, SupplyNode] = {}
    for stage in spec.stages:
        node = SupplyNode(
            model,
            stage.id,
            kind=NodeKind(stage.kind),
            lead_time=stage.lead_time,
            init_inventory=stage.init_inventory,
            capacity=stage.capacity,
            lead_jitter=stage.lead_jitter,
            yield_mean=stage.yield_mean,
            yield_sd=stage.yield_sd,
            outages=outages.get(stage.id, ()),
            policy=make_policy(stage.policy.name, stage.policy.params),
            forecaster=make_forecaster(stage.forecaster.name, stage.forecaster.params),
            allocation=make_allocation(stage.allocation.name, stage.allocation.params),
            fulfilment=make_fulfilment(stage.fulfilment.name, stage.fulfilment.params),
        )
        model.register(node)
        nodes[stage.id] = node

    for edge in spec.resolved_edges():
        supplier = nodes[edge.source]
        customer = nodes[edge.target]
        link(supplier, customer)
        model.topology.link(supplier.aid, customer.aid, lead_time=supplier.lead_time)

    entries = [node for node in nodes.values() if not node.downstreams]
    if not entries:
        raise SpecError("the network has no entry point (every stage has a customer)")

    if len(entries) == 1:
        model.demand_sink = entries[0].receive_order
    else:
        # Several independent demand points: split the exogenous signal evenly.
        # Anything more opinionated belongs in a domain-specific demand model.
        def split_demand(quantity: int) -> None:
            base, remainder = divmod(int(quantity), len(entries))
            for index, entry in enumerate(entries):
                entry.receive_order(base + (1 if index < remainder else 0))

        model.demand_sink = split_demand

    return model


def default_spec() -> ScenarioSpec:
    """Backwards-compatible alias for :meth:`ScenarioSpec.default`."""
    return ScenarioSpec.default()


def _validate_acyclic(stages: list["StageSpec"], edges: list["EdgeSpec"]) -> None:
    """Raise ``ValueError`` if the edge set contains a cycle.

    A cyclic supply network has no valid activation order, so this is a hard
    error rather than a warning.
    """
    from ...core import Topology

    topology = Topology()
    for stage in stages:
        topology.add_node(stage.id)
    for edge in edges:
        topology.link(edge.source, edge.target)
    topology.reverse_topological()  # raises ValueError on a cycle
