"""Supply-chain reference domain.

Importing this package registers its policies, forecasters and stage kinds with
:mod:`scsim.registry`, which is what makes them addressable from a scenario
document.  Registration happens once, on first import.
"""

from __future__ import annotations

from ...registry import (
    register_allocation,
    register_forecaster,
    register_fulfilment,
    register_kind,
    register_policy,
)
from .allocation import Even, FairShare, Priority, Sequential, Weighted
from .metrics import (
    TierMetric,
    amplification,
    format_table,
    summary,
    tier_metrics,
)
from .events import frame_events
from .nodes import EXTERNAL, UNMODELLED, NodeKind, Shipment, SupplyNode, link, wire
from .compare import VARIANT_LABELS, Comparison, TierDelta, compare, variant
from .record import Recording, load, record
from .replicate import (
    Interval,
    PairedComparison,
    Replication,
    compare_paired,
    critical_t,
    interval,
    replicate,
)
from .report import Report, build_report
from .sweep import (
    CostModel,
    SweepPoint,
    SweepResult,
    default_grid,
    linspace,
    sweep,
)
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

register_allocation("even", Even)
register_allocation("priority", Priority)
register_allocation("weighted", Weighted, defaults={"weights": {}})

register_fulfilment("fair_share", FairShare)
register_fulfilment("sequential", Sequential)

for _kind in NodeKind:
    register_kind(_kind.value)

__all__ = [
    "SupplyNode",
    "NodeKind",
    "Shipment",
    "EXTERNAL",
    "UNMODELLED",
    "frame_events",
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
    "Even",
    "Priority",
    "Weighted",
    "FairShare",
    "Sequential",
    "AllocationPolicy",
    "FulfilmentPolicy",
    "compare",
    "variant",
    "Comparison",
    "TierDelta",
    "VARIANT_LABELS",
    "build_report",
    "Report",
    "sweep",
    "linspace",
    "SweepResult",
    "SweepPoint",
    "CostModel",
    "record",
    "load",
    "Recording",
    "default_grid",
    "replicate",
    "compare_paired",
    "interval",
    "critical_t",
    "Replication",
    "PairedComparison",
    "Interval",
]
