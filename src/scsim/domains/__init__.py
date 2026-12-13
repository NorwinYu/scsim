"""Domain packages.

A domain package supplies concrete agents, policies and a scenario schema for
one problem area.  Domains are optional: ``scsim.core`` and ``scsim.viz`` work
without any of them.

Shipping a reference domain has one purpose — to give adopters a complete,
readable worked example of how to build their own.  Production users are
expected to write a domain package for their own problem rather than stretch
this one.
"""

from __future__ import annotations

__all__: list[str] = []
