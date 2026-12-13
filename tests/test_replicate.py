"""Replication tests: intervals, pairing, and the honesty of a claim."""

from __future__ import annotations

import json
import math

import pytest

from scsim.domains.supply import (
    ScenarioSpec,
    compare_paired,
    critical_t,
    interval,
    replicate,
    variant,
)


# --------------------------------------------------------------------------- #
# Interval arithmetic
# --------------------------------------------------------------------------- #
def test_interval_of_a_constant_sample_has_zero_width() -> None:
    result = interval([0.5, 0.5, 0.5, 0.5])
    assert result.mean == pytest.approx(0.5)
    assert result.sd == 0.0
    assert result.lo == result.hi == pytest.approx(0.5)


def test_interval_matches_the_t_formula() -> None:
    values = [1.0, 2.0, 3.0, 4.0, 5.0]
    result = interval(values)
    sd = math.sqrt(sum((v - 3.0) ** 2 for v in values) / 4)
    half = critical_t(4) * sd / math.sqrt(5)
    assert result.mean == pytest.approx(3.0)
    assert result.hi - result.mean == pytest.approx(half)


def test_interval_of_one_sample_is_degenerate() -> None:
    result = interval([7.0])
    assert (result.mean, result.lo, result.hi, result.n) == (7.0, 7.0, 7.0, 1)


def test_critical_t_falls_back_to_the_normal_value() -> None:
    assert critical_t(1) == pytest.approx(12.706)
    assert critical_t(10) == pytest.approx(2.228)
    assert critical_t(500) == pytest.approx(1.96)


# --------------------------------------------------------------------------- #
# Replication
# --------------------------------------------------------------------------- #
def _noisy() -> ScenarioSpec:
    document = ScenarioSpec.default().to_dict()
    document["demand"] = {"base": 8, "peak": 8, "shock_length": 1, "auto_shock_week": 0}
    for stage in document["stages"]:
        stage["lead_jitter"] = 2
        stage["yield_mean"] = 0.9
        stage["yield_sd"] = 0.08
    return ScenarioSpec.from_dict(document)


def test_replication_runs_the_requested_number_of_seeds() -> None:
    result = replicate(_noisy(), seeds=6, ticks=20)
    assert result.seeds == 6
    assert all(stage.service.n == 6 for stage in result.stages)


def test_noise_widens_the_interval() -> None:
    noisy = replicate(_noisy(), seeds=10, ticks=25)
    calm_spec = ScenarioSpec.from_dict(_noisy().to_dict())
    for stage in calm_spec.stages:
        stage.lead_jitter = 0
        stage.yield_mean = 1.0
        stage.yield_sd = 0.0
    calm = replicate(calm_spec, seeds=10, ticks=25)

    noisy_width = sum(stage.service.half_width for stage in noisy.stages)
    calm_width = sum(stage.service.half_width for stage in calm.stages)
    assert noisy_width > calm_width


def test_replication_is_reproducible() -> None:
    first = replicate(_noisy(), seeds=4, ticks=15).as_dict()
    second = replicate(_noisy(), seeds=4, ticks=15).as_dict()
    assert first == second


# --------------------------------------------------------------------------- #
# Paired comparison
# --------------------------------------------------------------------------- #
def test_comparing_a_scenario_with_itself_shows_nothing() -> None:
    spec = _noisy()
    result = compare_paired(spec, ScenarioSpec.from_dict(spec.to_dict()), seeds=8, ticks=20)
    for stage in result.stages:
        assert stage.delta.mean == pytest.approx(0.0)
        assert not stage.significant


def test_pairing_cancels_the_seed() -> None:
    """Both arms share a seed, so an identical model must produce a zero delta.

    Without pairing this would be true only on average, and the interval around
    zero would be wide enough to hide real effects.
    """
    spec = _noisy()
    result = compare_paired(spec, ScenarioSpec.from_dict(spec.to_dict()), seeds=10, ticks=20)
    assert all(stage.delta.sd == 0.0 for stage in result.stages)


def test_removing_noise_shows_a_significant_gain() -> None:
    spec = _noisy()
    result = compare_paired(spec, variant(spec, "reliable"), seeds=12, ticks=25)
    winners = [stage for stage in result.stages if stage.significant]
    assert winners, "a 10% yield loss should be measurable"
    assert all(stage.delta.mean > 0 for stage in winners)


def test_a_no_op_variant_is_reported_as_insignificant() -> None:
    """No capacity is set in this scenario, so 'no_capacity' changes nothing.

    The framework must say so rather than manufacture a difference.
    """
    spec = _noisy()
    result = compare_paired(spec, variant(spec, "no_capacity"), seeds=8, ticks=20)
    assert not any(stage.significant for stage in result.stages)


def test_significance_requires_the_interval_to_exclude_zero() -> None:
    spec = _noisy()
    result = compare_paired(spec, variant(spec, "long_lead"), seeds=10, ticks=25)
    for stage in result.stages:
        excludes_zero = stage.delta.lo > 0 or stage.delta.hi < 0
        assert stage.significant == excludes_zero


def test_paired_result_is_json_safe() -> None:
    spec = _noisy()
    payload = compare_paired(spec, variant(spec, "reliable"), seeds=5, ticks=12).as_dict()
    json.dumps(payload)
    assert payload["seeds"] == 5


def test_unknown_metric_is_a_key_error() -> None:
    spec = _noisy()
    with pytest.raises(KeyError):
        compare_paired(spec, variant(spec, "reliable"), seeds=3, ticks=10, metric="nope")
