"""Simulation kernel: ``Agent``, ``AgentSet``, ``Topology``, ``Model``.

These four types are the minimal complete set for agent-based modelling:

``Agent``
    Has an id, a model reference, and two lifecycle hooks.
``AgentSet``
    Batch activation.  Owns the decision of *who computes first* and
    *who can observe whom*, which is the central modelling choice in ABM.
``Topology``
    Directed graph of supply relationships (goods flow one way, orders
    flow the other).
``Model``
    Clock, demand injection, activation, recording.

Why two phases
--------------
Every ABM has to answer one question: when agent *B* computes, does it see
agent *A*'s value from this tick or from the previous one?

* **Synchronous** activation answers "previous" for everyone.  All agents
  read the same snapshot, so the result does not depend on iteration order.
* **Asynchronous** activation answers "whatever A just wrote".  Downstream
  updates propagate upstream within the same tick, which damps oscillation
  and makes results order-sensitive.

Both semantics are expressed by the same two hooks.  ``decide`` is pure with
respect to shared state; ``commit`` is the only place that mutates it.  The
engine calls them in the order implied by ``AgentSet.do(order=...)``.
"""

from __future__ import annotations

import random
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, overload


# --------------------------------------------------------------------------- #
# Agent
# --------------------------------------------------------------------------- #
class Agent:
    """Base class for every simulated entity.

    Subclasses implement :meth:`decide` and :meth:`commit`.

    Contract:

    * ``decide()`` **must not** mutate any field another agent can read.
      Write results into ``self._intent`` instead.
    * ``commit()`` applies the intent atomically and may push messages to
      neighbours (which, under synchronous activation, they will observe on
      the *next* tick).
    """

    __slots__ = ("_intent", "aid", "model", "tags")

    def __init__(self, model: Model, aid: str) -> None:
        self.model = model
        self.aid = aid
        self._intent: dict[str, Any] = {}
        self.tags: dict[str, Any] = {}

    # -- lifecycle ---------------------------------------------------------- #
    def decide(self) -> None:
        """Compute this tick's intent.  Must be free of shared side effects."""
        raise NotImplementedError

    def commit(self) -> None:
        """Apply the intent and emit any outbound messages."""
        raise NotImplementedError

    # -- observation -------------------------------------------------------- #
    def probe(self) -> dict[str, Any]:
        """Read-only snapshot consumed by recorders and the visualizer."""
        return {"id": self.aid}

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{type(self).__name__} {self.aid}>"


# --------------------------------------------------------------------------- #
# AgentSet
# --------------------------------------------------------------------------- #
class AgentSet(Sequence[Agent]):
    """Ordered agent collection with explicit activation semantics.

    ``do(order, reverse)`` is a modelling decision, not an implementation
    detail:

    ``order="sync"``
        All agents ``decide()``, then all agents ``commit()``.
    ``order="async"``
        Each agent decides and commits before the next one starts.

    ``reverse=True`` walks the set backwards.  For a supply chain ordered
    downstream -> upstream this means the retailer commits first, so the
    wholesaler observes the retailer's order in the same tick.
    """

    __slots__ = ("_agents",)

    def __init__(self, agents: Iterable[Agent] = ()) -> None:
        self._agents: list[Agent] = list(agents)

    # -- Sequence protocol -------------------------------------------------- #
    def __len__(self) -> int:
        return len(self._agents)

    @overload
    def __getitem__(self, index: int) -> Agent: ...

    @overload
    def __getitem__(self, index: slice) -> list[Agent]: ...

    def __getitem__(self, index: int | slice) -> Agent | list[Agent]:
        return self._agents[index]

    def __iter__(self) -> Iterator[Agent]:
        return iter(self._agents)

    def __repr__(self) -> str:  # pragma: no cover
        return f"AgentSet({[a.aid for a in self._agents]})"

    # -- construction ------------------------------------------------------- #
    def add(self, agent: Agent) -> Agent:
        self._agents.append(agent)
        return agent

    def filter(self, predicate: Callable[[Agent], bool]) -> AgentSet:
        return AgentSet(a for a in self._agents if predicate(a))

    def sorted_by(
        self, key: Callable[[Agent], Any], reverse: bool = False
    ) -> AgentSet:
        return AgentSet(sorted(self._agents, key=key, reverse=reverse))

    # -- activation --------------------------------------------------------- #
    def do(self, order: str = "sync", reverse: bool = False) -> None:
        """Step every member once.

        :param order: ``"sync"`` or ``"async"``.
        :param reverse: iterate from last to first.
        """
        members = list(reversed(self._agents)) if reverse else list(self._agents)
        if order == "sync":
            for agent in members:
                agent.decide()
            for agent in members:
                agent.commit()
        elif order == "async":
            for agent in members:
                agent.decide()
                agent.commit()
        else:
            raise ValueError(f"unknown activation order: {order!r}")

    # -- observation -------------------------------------------------------- #
    def probes(self) -> list[dict[str, Any]]:
        return [agent.probe() for agent in self._agents]

    def total(self, key: str) -> float:
        return float(sum((a.probe().get(key) or 0) for a in self._agents))


# --------------------------------------------------------------------------- #
# Topology
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class Edge:
    """A directed supply relationship.

    ``src`` supplies ``dst``.  Physical goods travel ``src -> dst``; orders
    travel ``dst -> src``.  ``lead_time`` is expressed in ticks.
    """

    src: str
    dst: str
    lead_time: int = 2
    meta: dict[str, Any] = field(default_factory=dict)


class Topology:
    """Directed graph of supply relationships.

    The reference scenario is a chain, but nothing in the engine assumes
    linearity: the graph may be any DAG.  ``chain_order`` exists so the
    visualizer can lay a chain out along an axis; graphs that are not chains
    fall back to insertion order.
    """

    def __init__(self) -> None:
        self._edges: list[Edge] = []
        self._nodes: list[str] = []
        # Orderings are recomputed only when the graph changes. Every tick asks
        # for the activation order, and recomputing it scans every edge per node
        # — quadratic in the chain length, which showed up the moment a
        # benchmark used fifty stages.
        self._order_cache: list[str] | None = None
        self._depth_cache: dict[str, int] | None = None

    # -- construction ------------------------------------------------------- #
    def _invalidate(self) -> None:
        self._order_cache = None
        self._depth_cache = None

    def add_node(self, aid: str) -> None:
        if aid not in self._nodes:
            self._nodes.append(aid)
            self._invalidate()

    def link(self, src: str, dst: str, lead_time: int = 2) -> Edge:
        self.add_node(src)
        self.add_node(dst)
        edge = Edge(src=src, dst=dst, lead_time=lead_time)
        self._edges.append(edge)
        self._invalidate()
        return edge

    # -- accessors ---------------------------------------------------------- #
    @property
    def edges(self) -> tuple[Edge, ...]:
        return tuple(self._edges)

    @property
    def nodes(self) -> tuple[str, ...]:
        return tuple(self._nodes)

    def upstream_of(self, aid: str) -> str | None:
        for edge in self._edges:
            if edge.dst == aid:
                return edge.src
        return None

    def downstream_of(self, aid: str) -> str | None:
        for edge in self._edges:
            if edge.src == aid:
                return edge.dst
        return None

    def downstreams_of(self, aid: str) -> list[str]:
        """Nodes this one supplies."""
        return [edge.dst for edge in self._edges if edge.src == aid]

    def upstreams_of(self, aid: str) -> list[str]:
        """Nodes that supply this one."""
        return [edge.src for edge in self._edges if edge.dst == aid]

    def reverse_topological(self) -> list[str]:
        """Node ids ordered downstream -> upstream.

        Works for any DAG: entry points (no customer) come first, then their
        suppliers, and so on.  Raises ``ValueError`` if the graph has a cycle,
        because a cyclic supply network has no well-defined activation order.
        """
        if self._order_cache is not None:
            return list(self._order_cache)
        if not self._edges:
            return list(self._nodes)

        remaining = {node: len(self.downstreams_of(node)) for node in self._nodes}
        ready = [node for node, count in remaining.items() if count == 0]
        ordered: list[str] = []

        while ready:
            node = ready.pop(0)
            ordered.append(node)
            for supplier in self.upstreams_of(node):
                remaining[supplier] -= 1
                if remaining[supplier] == 0:
                    ready.append(supplier)

        if len(ordered) != len(self._nodes):
            raise ValueError("supply topology contains a cycle")
        self._order_cache = ordered
        return list(ordered)

    def depth_map(self) -> dict[str, int]:
        """Distance from the end customer, in edges.

        Used by the visualizer to place a branching network in layers: the
        retailer sits at depth 0, its suppliers at depth 1, and so on.
        """
        if self._depth_cache is not None:
            return dict(self._depth_cache)
        if not self._edges:
            return {node: 0 for node in self._nodes}
        depth: dict[str, int] = {}
        for node in self.reverse_topological():
            consumers = self.downstreams_of(node)
            depth[node] = 0 if not consumers else 1 + max(depth[c] for c in consumers)
        self._depth_cache = depth
        return dict(depth)

    def chain_order(self) -> list[str]:
        """Node ids ordered downstream -> upstream.

        Retained for the linear case and as the ordering used by metrics; a
        branching network still yields a deterministic order (Kahn on the
        reversed graph).
        """
        try:
            return self.reverse_topological()
        except ValueError:
            return list(self._nodes)


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #
class Model:
    """The simulation clock.

    One :meth:`step` performs three things, in order:

    1. inject demand into the entry node,
    2. activate every agent (see :class:`AgentSet`),
    3. record a frame.

    The frame list is deliberately append-only: it is the trace used by the
    metrics layer, the visualizer, and any offline replay.
    """

    def __init__(
        self,
        *,
        activation: str = "sync",
        seed: int = 0,
        demand: Iterable[int] | None = None,
    ) -> None:
        self.activation = activation
        self.rng = random.Random(seed)
        self.t = 0

        self.topology = Topology()
        self.agents = AgentSet()
        self._by_id: dict[str, Agent] = {}

        self._demand = list(demand) if demand is not None else None
        self.demand_fn: Callable[[int], int] = self._default_demand
        #: Where generated demand is delivered.  The kernel has no opinion about
        #: the domain, so the domain wires this to whatever method it exposes.
        self.demand_sink: Callable[[int], None] | None = None

        self.frames: list[dict[str, Any]] = []
        self.log: OrderedDict[str, list[float]] = OrderedDict()
        self._order_cache: AgentSet | None = None

    # -- assembly ----------------------------------------------------------- #
    def register(self, agent: Agent) -> Agent:
        self.agents.add(agent)
        self._by_id[agent.aid] = agent
        self.topology.add_node(agent.aid)
        self._order_cache = None
        return agent

    def get(self, aid: str) -> Agent:
        return self._by_id[aid]

    def find(self, aid: str) -> Agent | None:
        """Look up an agent, returning ``None`` when it is not registered."""
        return self._by_id.get(aid)

    def __getitem__(self, aid: str) -> Agent:
        return self._by_id[aid]

    @property
    def entry(self) -> Agent:
        """The node that faces end-customer demand."""
        order = self.topology.chain_order()
        if not order:
            raise RuntimeError("model has no registered nodes")
        return self._by_id[order[0]]

    # -- demand ------------------------------------------------------------- #
    def _default_demand(self, t: int) -> int:
        if self._demand is not None:
            if not self._demand:
                return 0
            return self._demand[t] if t < len(self._demand) else self._demand[-1]
        return max(0, 4 + self.rng.choice([-1, 0, 0, 1]))

    def set_demand_series(self, values: Sequence[int]) -> None:
        """Replay a fixed exogenous signal instead of generating one.

        Comparing two scenarios is only meaningful if both see the *same*
        demand, so the signal is materialised once and replayed into each run.
        """
        self._demand = [int(v) for v in values]
        self.demand_fn = self._default_demand

    def inject_demand(self, quantity: int) -> None:
        """Deliver generated demand to the sink, if one is registered.

        A model with no sink still steps: it simply runs without exogenous
        input, which is exactly what kernel-level tests want.
        """
        if self.demand_sink is not None:
            self.demand_sink(quantity)

    # -- stepping ----------------------------------------------------------- #
    def step(self) -> dict[str, Any]:
        quantity = max(0, int(self.demand_fn(self.t)))
        self.inject_demand(quantity)

        # Activate downstream -> upstream.  Under synchronous activation this
        # only affects when messages become visible, never the read set.
        members = self._activation_order()
        members.do(self.activation)

        frame = self.snapshot(demand=quantity)
        self.frames.append(frame)
        self.t += 1
        return frame

    def _activation_order(self) -> AgentSet:
        """Agents in chain order, falling back to registration order.

        Cached: the order only changes when the model is rebuilt, and building a
        fresh ``AgentSet`` on every tick is pure allocation.
        """
        if self._order_cache is not None:
            return self._order_cache

        chain = self.topology.chain_order()
        resolved = (
            self.agents
            if len(chain) != len(self.agents)
            else AgentSet(self._by_id[aid] for aid in chain if aid in self._by_id)
        )
        self._order_cache = resolved
        return resolved

    def run(self, ticks: int) -> list[dict[str, Any]]:
        return [self.step() for _ in range(ticks)]

    # -- observation -------------------------------------------------------- #
    def snapshot(self, *, demand: int | None = None) -> dict[str, Any]:
        nodes = self.agents.probes()
        # Reuse the probes already taken: probing twice per node per tick is the
        # dominant cost of observation once a network has more than a few stages.
        by_id = {node["id"]: node for node in nodes}
        edges = [
            {
                "src": edge.src,
                "dst": edge.dst,
                "lead_time": edge.lead_time,
                "flow": float(by_id.get(edge.dst, {}).get("order_out", 0)),
            }
            for edge in self.topology.edges
        ]
        return {
            "week": self.t,
            "demand": demand if demand is not None else 0,
            "nodes": nodes,
            "edges": edges,
        }

    # -- series ------------------------------------------------------------- #
    def series(self, key: str, aid: str | None = None) -> list[float]:
        """Return a recorded series, e.g. ``series("order", "Retail")``."""
        name = f"{aid}.{key}" if aid else key
        return list(self.log.get(name, []))
