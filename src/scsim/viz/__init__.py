"""Visualization host: a frame protocol plus a dependency-free HTTP server.

The server is deliberately generic.  It knows how to:

* serve a static single-page client from a directory the *application* supplies,
* stream frames to that client over Server-Sent Events,
* accept playback and scenario commands over HTTP.

It knows nothing about what a frame means.  Any model that produces JSON-able
frames — supply chains, queueing networks, opinion dynamics — can be viewed
with it, which is why the client lives with the application rather than here.
"""

from __future__ import annotations

from .runtime import SimRuntime
from .server import Handler, VizServer, serve

__all__ = ["SimRuntime", "VizServer", "Handler", "serve"]
