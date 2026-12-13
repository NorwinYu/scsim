"""Runtime tests: the optional scenario surface and its construction order."""

from __future__ import annotations

import pytest

from scsim.core import Agent, Model
from scsim.domains.supply import ScenarioRuntime, ScenarioSpec
from scsim.viz.runtime import SimRuntime


class _Tick(Agent):
    def __init__(self, model: Model, aid: str) -> None:
        super().__init__(model, aid)

    def decide(self) -> None:
        self._intent = {}

    def commit(self) -> None:
        pass


def _model() -> Model:
    model = Model()
    model.register(_Tick(model, "only"))
    model.demand_sink = None
    return model


# --------------------------------------------------------------------------- #
# The generic runtime
# --------------------------------------------------------------------------- #
def test_generic_runtime_has_no_scenario() -> None:
    runtime = SimRuntime(_model, tick_seconds=999)
    try:
        assert runtime.spec is None
        with pytest.raises(NotImplementedError):
            runtime.apply_spec({})
    finally:
        runtime.close()


# --------------------------------------------------------------------------- #
# The scenario runtime
# --------------------------------------------------------------------------- #
def test_scenario_runtime_keeps_its_spec_through_construction() -> None:
    """Regression: the base class used to assign ``self.spec = None`` inside
    ``__init__``, erasing the value the subclass had set moments earlier. The
    model then failed to build with ``None.activation``.
    """
    spec = ScenarioSpec.default()
    runtime = ScenarioRuntime(spec, tick_seconds=999)
    try:
        assert runtime.spec is spec
        assert len(runtime.model.agents) == len(spec.stages)
    finally:
        runtime.close()


def test_scenario_runtime_hot_swaps() -> None:
    runtime = ScenarioRuntime(ScenarioSpec.default(), tick_seconds=999)
    try:
        document = runtime.spec.to_dict()
        document["stages"] = document["stages"][:3]
        state = runtime.apply_spec(document)
        assert len(runtime.spec.stages) == 3
        assert state["stages"] == 3
    finally:
        runtime.close()


def test_meta_reports_the_catalogs_the_editor_needs() -> None:
    runtime = ScenarioRuntime(ScenarioSpec.default(), tick_seconds=999)
    try:
        meta = runtime.meta()
        assert {"policies", "forecasters", "allocations", "fulfilments", "kinds"} <= set(
            meta["catalogs"]
        )
        assert meta["variants"], "the editor needs the variant list"
        assert meta["limits"]["min_stages"] >= 2
    finally:
        runtime.close()


def test_an_invalid_document_leaves_the_running_scenario_intact() -> None:
    runtime = ScenarioRuntime(ScenarioSpec.default(), tick_seconds=999)
    try:
        before = runtime.spec.to_dict()
        with pytest.raises(ValueError):
            runtime.apply_spec({"stages": []})
        assert runtime.spec.to_dict() == before
    finally:
        runtime.close()
