"""Recording, and the demand schedule it shares with the live runtime."""

from __future__ import annotations

import json

import pytest

from scsim.domains.supply import (
    ScenarioRuntime,
    ScenarioSpec,
    load,
    record,
)
from scsim.domains.supply.demand import DemandSchedule, jitter
from scsim.domains.supply.spec import DemandSpec


# --------------------------------------------------------------------------- #
# Demand schedule
# --------------------------------------------------------------------------- #
def test_schedule_places_the_surge_at_the_scheduled_week() -> None:
    schedule = DemandSchedule(DemandSpec(base=4, peak=8, shock_length=2, auto_shock_week=3))
    assert [schedule(t) for t in range(6)] == [4, 4, 4, 8, 8, 4]


def test_schedule_without_a_surge_is_flat() -> None:
    schedule = DemandSchedule(DemandSpec(base=5, peak=9, shock_length=3, auto_shock_week=0))
    assert {schedule(t) for t in range(20)} == {5}


def test_noise_is_deterministic_and_bounded() -> None:
    first = DemandSchedule(DemandSpec(base=10, peak=10, auto_shock_week=0, noise=3))
    second = DemandSchedule(DemandSpec(base=10, peak=10, auto_shock_week=0, noise=3))

    values = [first(t) for t in range(200)]
    assert values == [second(t) for t in range(200)], "same tick must give the same demand"
    assert all(7 <= value <= 13 for value in values)
    assert len(set(values)) == 7, "the jitter should reach both ends of the range"


def test_jitter_is_zero_when_disabled() -> None:
    assert all(jitter(t, 0) == 0 for t in range(50))


def test_schedule_is_never_negative() -> None:
    schedule = DemandSchedule(DemandSpec(base=0, peak=0, auto_shock_week=0, noise=4))
    assert all(schedule(t) >= 0 for t in range(100))


def test_trigger_extends_rather_than_cancels_a_scheduled_surge() -> None:
    schedule = DemandSchedule(DemandSpec(base=4, peak=8, shock_length=4, auto_shock_week=2))
    assert schedule(2) == 8
    schedule.trigger(from_tick=10, length=2)
    # the window moves from weeks 2-5 to weeks 2-11: extending, not replacing
    assert [schedule(t) for t in range(2, 13)] == [8] * 10 + [4]


def test_series_matches_the_schedule_it_delegates_to() -> None:
    demand = DemandSpec(base=6, peak=11, shock_length=3, auto_shock_week=5, noise=1)
    assert demand.series(12) == DemandSchedule(demand).series(12)


# --------------------------------------------------------------------------- #
# Recording
# --------------------------------------------------------------------------- #
def _spec() -> ScenarioSpec:
    return ScenarioSpec.from_dict(
        {
            "name": "recorded",
            "activation": "sync",
            "demand": {"base": 6, "peak": 11, "shock_length": 3, "auto_shock_week": 4},
            "stages": [
                {"id": "Retail", "kind": "retailer", "lead_time": 2, "init_inventory": 20,
                 "policy": {"name": "order_up_to", "params": {"safety_stock": 4}}},
                {"id": "Supplier", "kind": "supplier", "lead_time": 2, "init_inventory": 20,
                 "policy": {"name": "order_up_to", "params": {"safety_stock": 4}}},
            ],
            "edges": [{"from": "Supplier", "to": "Retail"}],
        }
    )


def test_recording_holds_one_frame_per_week() -> None:
    result = record(_spec(), ticks=10)
    assert len(result) == 10
    assert result.weeks == 10
    assert [frame["week"] for frame in result.frames] == list(range(10))


def test_recording_reaches_the_scheduled_surge() -> None:
    result = record(_spec(), ticks=8)
    demands = [frame["demand"] for frame in result.frames]
    assert demands[0] == 6 and demands[4] == 11 and demands[-1] == 6


def test_recording_is_reproducible() -> None:
    assert record(_spec(), ticks=8).to_json() == record(_spec(), ticks=8).to_json()


def test_recorded_frames_carry_what_the_live_stream_sends() -> None:
    frame = record(_spec(), ticks=3).frames[1]
    assert {"week", "demand", "nodes", "edges", "activation", "events", "playing", "speed"} <= set(frame)
    assert frame["playing"] is False
    assert set(frame["events"]) == {"shipments", "orders", "receipts"}


def test_recording_round_trips_through_json() -> None:
    result = record(_spec(), ticks=6)
    restored = load(result.to_json())
    assert len(restored) == len(result)
    assert restored.frames[3]["nodes"] == result.frames[3]["nodes"]
    assert restored.spec.name == result.spec.name


def test_recording_json_is_plain_data() -> None:
    payload = record(_spec(), ticks=4).to_json()
    json.loads(payload)  # raises if a numpy scalar or a set slipped in


def test_recording_rejects_a_zero_horizon() -> None:
    with pytest.raises(ValueError):
        record(_spec(), ticks=0)


# --------------------------------------------------------------------------- #
# The surge button, which the schedule refactor nearly broke
# --------------------------------------------------------------------------- #
def test_inject_shock_raises_demand_immediately() -> None:
    runtime = ScenarioRuntime()
    try:
        runtime.set_playing(False)
        runtime.reset()
        for _ in range(2):
            runtime.step_once()
        before = runtime.current_frame()["demand"]

        runtime.inject_shock()
        runtime.step_once()
        after = runtime.current_frame()["demand"]

        assert after > before, "pressing the surge button must change demand"
    finally:
        runtime.close()


def test_reset_clears_a_manual_surge() -> None:
    runtime = ScenarioRuntime()
    try:
        runtime.set_playing(False)
        runtime.reset()
        runtime.inject_shock()
        runtime.step_once()
        assert runtime.current_frame()["demand"] == runtime.spec.demand.peak

        runtime.reset()
        runtime.step_once()
        assert runtime.current_frame()["demand"] == runtime.spec.demand.base
    finally:
        runtime.close()
