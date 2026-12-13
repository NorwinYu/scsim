"""scsim — a framework for agent-based simulation of supply networks.

The package is organised in three layers, each usable on its own:

``scsim.core``
    Domain-free kernel: agents, activation semantics, topology, clock.
    Build a model of anything (epidemics, markets, queues) with just this layer.

``scsim.viz``
    A frame protocol plus a dependency-free HTTP/SSE host.  Renders *any*
    model that yields frames; knows nothing about supply chains.

``scsim.domains.supply``
    A batteries-included reference domain: inventory nodes, forecasters,
    ordering policies, the declarative scenario format, and metrics.

Typical use
-----------
>>> from scsim.domains.supply import ScenarioSpec, build_model
>>> spec = ScenarioSpec.default()
>>> model = build_model(spec)
>>> model.run(20)                       # doctest: +ELLIPSIS
[...]

For a full application see the companion `bullwhip-demo` project.
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
