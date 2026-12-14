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
from .compare import VARIANT_LABELS, Comparison, TierDelta, compare, variant
from .events import frame_events
from .metrics import (
    TierMetric,
    amplification,
    format_table,
    summary,
    tier_metrics,
)
from .nodes import EXTERNAL, UNMODELLED, NodeKind, Shipment, SupplyNode, link, wire
from .policies import (
    SS,
    Constant,
    ExponentialSmoothing,
    Forecaster,
    MovingAverage,
    OrderPolicy,
    OrderUpTo,
    bullwhip,
    coefficient_of_variation,
)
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
from .runtime import ScenarioRuntime
from .spec import (
    DemandSpec,
    PolicySpec,
    ScenarioSpec,
    SpecError,
    StageSpec,
    build_model,
    default_spec,
)
from .sweep import (
    CostModel,
    SweepPoint,
    SweepResult,
    default_grid,
    linspace,
    sweep,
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
    "EXTERNAL",
    "SS",
    "UNMODELLED",
    "VARIANT_LABELS",
    "AllocationPolicy",
    "Comparison",
    "Constant",
    "CostModel",
    "DemandSpec",
    "Even",
    "ExponentialSmoothing",
    "FairShare",
    "Forecaster",
    "FulfilmentPolicy",
    "Interval",
    "MovingAverage",
    "NodeKind",
    "OrderPolicy",
    "OrderUpTo",
    "PairedComparison",
    "PolicySpec",
    "Priority",
    "Recording",
    "Replication",
    "Report",
    "ScenarioRuntime",
    "ScenarioSpec",
    "Sequential",
    "Shipment",
    "SpecError",
    "StageSpec",
    "SupplyNode",
    "SweepPoint",
    "SweepResult",
    "TierDelta",
    "TierMetric",
    "Weighted",
    "amplification",
    "build_model",
    "build_report",
    "bullwhip",
    "coefficient_of_variation",
    "compare",
    "compare_paired",
    "critical_t",
    "default_grid",
    "default_spec",
    "format_table",
    "frame_events",
    "interval",
    "link",
    "linspace",
    "load",
    "record",
    "replicate",
    "summary",
    "sweep",
    "tier_metrics",
    "variant",
    "wire",
]
