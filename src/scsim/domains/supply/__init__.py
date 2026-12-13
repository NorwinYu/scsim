"""Supply-chain reference domain.

Importing this package registers its policies, forecasters and stage kinds with
:mod:`scsim.registry`, which is what makes them addressable from a scenario
document.  Registration happens once, on first import.
"""

from __future__ import annotations

from ...registry import (
    register_forecaster,
    register_kind,
    register_policy,
)
from .metrics import (
    TierMetric,
    amplification,
    format_table,
    summary,
    tier_metrics,
)
from .nodes import NodeKind, SupplyNode, wire
from .runtime import ScenarioRuntime
from .policies import (
    Constant,
    ExponentialSmoothing,
    Forecaster,
    MovingAverage,
    OrderPolicy,
    OrderUpTo,
    SS,
    bullwhip,
    coefficient_of_variation,
)
from .spec import (
    DemandSpec,
    PolicySpec,
    ScenarioSpec,
    SpecError,
    StageSpec,
    build_model,
    default_spec,
)

# -- built-in registrations -------------------------------------------------- #
register_policy("order_up_to", OrderUpTo, defaults={"safety_stock": 4.0})
register_policy("ss", SS, defaults={"s": 10.0, "S": 30.0})
register_policy("constant", Constant, defaults={"quantity": 4})

register_forecaster("moving_average", MovingAverage, defaults={"window": 4})
register_forecaster("exponential_smoothing", ExponentialSmoothing, defaults={"alpha": 0.3})

for _kind in NodeKind:
    register_kind(_kind.value)

__all__ = [
    "SupplyNode",
    "NodeKind",
    "wire",
    "OrderUpTo",
    "SS",
    "Constant",
    "MovingAverage",
    "ExponentialSmoothing",
    "OrderPolicy",
    "Forecaster",
    "bullwhip",
    "coefficient_of_variation",
    "TierMetric",
    "tier_metrics",
    "amplification",
    "summary",
    "format_table",
    "ScenarioSpec",
    "StageSpec",
    "DemandSpec",
    "PolicySpec",
    "SpecError",
    "build_model",
    "default_spec",
    "ScenarioRuntime",
]
