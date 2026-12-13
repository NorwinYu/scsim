"""Kernel tests: activation semantics, timing, topology."""

from __future__ import annotations

import pytest

from scsim.core import Agent, AgentSet, Model, Topology


class Recorder(Agent):
    """Minimal agent that records the values it observed each tick."""

    def __init__(self, model: Model, aid: str, shared: dict[str, int]) -> None:
        super().__init__(model, aid)
        self.shared = shared
        self.seen: list[int] = []

    def decide(self) -> None:
        self.seen.append(self.shared.get("value", 0))
        self._intent = {"next": self.shared.get("value", 0) + 1}

    def commit(self) -> None:
        self.shared["value"] = self._intent["next"]

    def probe(self) -> dict:
        return {"id": self.aid, "seen": self.seen[-1] if self.seen else 0}


def test_sync_activation_uses_a_shared_snapshot() -> None:
    """Under sync activation every agent must observe the same value."""
    model = Model(activation="sync")
    shared = {"value": 0}
    agents = [Recorder(model, f"A{i}", shared) for i in range(3)]
    for agent in agents:
        model.register(agent)

    model.step()

    assert [a.seen[0] for a in agents] == [0, 0, 0]


def test_async_activation_lets_later_agents_see_earlier_writes() -> None:
    """Under async activation the value propagates within a single tick."""
    model = Model(activation="async")
    shared = {"value": 0}
    agents = [Recorder(model, f"A{i}", shared) for i in range(3)]
    for agent in agents:
        model.register(agent)

    model.step()

    assert [a.seen[0] for a in agents] == [0, 1, 2]


def test_agent_set_rejects_unknown_order() -> None:
    with pytest.raises(ValueError):
        AgentSet().do("random")


def test_reverse_iteration() -> None:
    seen: list[str] = []

    class Tracer(Agent):
        def decide(self) -> None:
            seen.append(self.aid)

        def commit(self) -> None:
            pass

    model = Model()
    agents = [Tracer(model, name) for name in ("a", "b", "c")]
    AgentSet(agents).do("sync", reverse=True)
    assert seen == ["c", "b", "a"]


def test_chain_order_walks_upstream() -> None:
    topology = Topology()
    topology.link("supplier", "factory")
    topology.link("factory", "distributor")
    topology.link("distributor", "retail")

    assert topology.chain_order() == ["retail", "distributor", "factory", "supplier"]


def test_topology_handles_a_branch() -> None:
    """A non-chain graph must not crash; order falls back to insertion."""
    topology = Topology()
    topology.link("a", "b")
    topology.link("a", "c")

    order = topology.chain_order()
    assert set(order) == {"a", "b", "c"}
