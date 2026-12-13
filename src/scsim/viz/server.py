"""HTTP + Server-Sent-Events host.

A deliberately small surface: six endpoints, no framework, no build step.  The
visualization is a *view* over the frame stream, so any client — a browser, a
notebook, a test harness — can consume the same data.

======  ==================================================================
Route   Purpose
======  ==================================================================
GET /                the application's single-page client
GET /static/<path>   static assets, confined to the configured directory
GET /api/meta        scenario document, extension catalog, limits
GET /api/frame       latest frame (polling clients)
GET /api/stream      Server-Sent Events stream of frames
POST /api/control    playback commands: play/pause/reset/step/shock/speed
POST /api/scenario   validate and hot-swap the scenario document
======  ==================================================================
"""

from __future__ import annotations

import json
import mimetypes
import queue
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .runtime import SimRuntime

_SSE_PREAMBLE = "retry: 1500\n\n"

#: Sent to the client on every tick so it can distinguish a fresh model.
_FRAME_KEYS = ("week", "demand", "nodes", "edges")


class Handler(BaseHTTPRequestHandler):
    """Request handler bound to one or more runtimes and a static root.

    Routes accept an optional runtime name: ``/api/A/stream`` addresses the
    first arm of a comparison, ``/api/stream`` addresses the default one. The
    nameless form keeps every single-arm client working unchanged.
    """

    runtime: SimRuntime
    static_dir: Path
    server_version = "scsim/0.1"
    protocol_version = "HTTP/1.1"

    # -- plumbing ----------------------------------------------------------- #
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if getattr(self.server, "verbose", False):
            super().log_message(format, *args)

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path) -> None:
        root = self.static_dir.resolve()
        try:
            resolved = path.resolve()
            resolved.relative_to(root)
        except (ValueError, OSError):
            self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
            return

        if not resolved.is_file():
            self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
            return

        suffix = resolved.suffix.lower()
        content_type = {
            ".js": "text/javascript",
            ".mjs": "text/javascript",
            ".css": "text/css",
            ".html": "text/html",
            ".json": "application/json",
            ".svg": "image/svg+xml",
        }.get(suffix) or mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"

        data = resolved.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError as exc:
            raise ValueError("invalid JSON body") from exc
        if not isinstance(payload, dict):
            raise ValueError("body must be a JSON object")
        return payload

    # -- routing ------------------------------------------------------------ #
    def _resolve(self) -> tuple[SimRuntime | None, str] | None:
        """Split ``/api/<name>/<action>`` into its runtime and its action."""
        route = urlparse(self.path).path
        if not route.startswith("/api/"):
            return None

        parts = route[len("/api/") :].split("/")
        runtimes: dict[str, SimRuntime] = getattr(self.server, "runtimes", {})
        default: str = getattr(self.server, "default_name", "")

        if len(parts) >= 2 and parts[0] in runtimes:
            return runtimes[parts[0]], parts[1]
        return getattr(self.server, "runtime", None), parts[0]

    # -- routes ------------------------------------------------------------- #
    def do_GET(self) -> None:  # noqa: N802
        route = urlparse(self.path).path
        if route in ("/", "/index.html"):
            self._send_file(self.static_dir / "index.html")
        elif route.startswith("/static/"):
            self._send_file(self.static_dir / route[len("/static/") :])
        elif route.startswith("/api/"):
            resolved = self._resolve()
            if resolved is None:
                self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
                return
            runtime, action = resolved
            if runtime is None:
                self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
                return
            self.runtime = runtime
            if action == "meta":
                self._send_json(runtime.meta())
            elif action == "frame":
                self._send_json(runtime.current_frame())
            elif action == "stream":
                self._stream()
            elif action == "report":
                self._report()
            elif action == "sweep":
                self._sweep()
            elif action == "replicate":
                self._replicate()
            else:
                self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
        elif route == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        resolved = self._resolve()
        if resolved is None:
            self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
            return

        runtime, action = resolved
        if runtime is None:
            self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
            return

        self.runtime = runtime
        if action == "control":
            self._control()
        elif action == "scenario":
            if runtime.spec is None:
                self._send_json(
                    {"error": "this runtime does not accept scenario documents"},
                    status=HTTPStatus.NOT_IMPLEMENTED,
                )
                return
            self._scenario()
        elif action == "compare":
            if runtime.spec is None:
                self._send_json(
                    {"error": "this runtime does not expose a scenario"},
                    status=HTTPStatus.NOT_IMPLEMENTED,
                )
                return
            self._compare()
        else:
            self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)

    # -- command handlers --------------------------------------------------- #
    def _control(self) -> None:
        try:
            command = self._read_json()
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        action = str(command.get("action", "")).lower()
        runtime = self.runtime

        # A comparison has to stay in lockstep: when the client asks for a
        # broadcast, apply the command to every arm rather than just the one
        # this route resolved to.
        targets = (
            list(getattr(self.server, "runtimes", {}).values())
            if command.get("scope") == "all"
            else [runtime]
        )

        try:
            for target in targets:
                if action == "play":
                    target.set_playing(True)
                elif action == "pause":
                    target.set_playing(False)
                elif action == "toggle":
                    target.set_playing(not target.playing)
                elif action == "reset":
                    target.reset()
                elif action == "step":
                    target.set_playing(False)
                    target.step_once()
                elif action == "shock" and hasattr(target, "inject_shock"):
                    target.inject_shock()
                elif action == "speed":
                    target.set_speed(float(command.get("value", 1.0)))
                else:
                    self._send_json(
                        {"error": f"unknown action: {action!r}"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
        except (KeyError, TypeError, ValueError) as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        self._send_json({"ok": True, "state": runtime.state()})

    def _replicate(self) -> None:
        """Run the scenario across seeds, optionally against a variant.

        With a variant the comparison is paired: both arms draw from the same
        random stream per seed, so the reported interval is the interval of the
        *difference*, not of two independent means.
        """
        from urllib.parse import parse_qs

        from ..domains.supply import compare_paired, replicate, variant

        query = parse_qs(urlparse(self.path).query)
        seeds = int(max(2, min(60, float(query.get("seeds", [12])[0]))))
        ticks = int(max(1, min(200, float(query.get("ticks", [30])[0]))))
        variant_name = query.get("variant", [None])[0]

        spec = self.runtime.spec
        if variant_name:
            try:
                other = variant(spec, variant_name)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            paired = compare_paired(spec, other, seeds=seeds, ticks=ticks)
            payload = paired.as_dict()
            payload["mode"] = "paired"
        else:
            single = replicate(spec, seeds=seeds, ticks=ticks)
            payload = single.as_dict()
            payload["mode"] = "replication"

        self._send_json(payload)

    def _sweep(self) -> None:
        """Evaluate one knob over a grid and return the cost curve."""
        from urllib.parse import parse_qs

        from ..domains.supply import CostModel, linspace, sweep

        query = parse_qs(urlparse(self.path).query)

        def number(name: str, default: float) -> float:
            try:
                return float(query.get(name, [default])[0])
            except (TypeError, ValueError):
                return default

        parameter = query.get("parameter", ["capacity"])[0]
        start = number("from", 4)
        stop = number("to", 18)
        steps = int(max(2, min(24, number("steps", 8))))
        ticks = int(max(1, min(200, number("ticks", 30))))
        costs = CostModel(
            stockout_per_unit=number("penalty", 15.0),
            capacity_per_unit=number("capacity_cost", 2.0),
        )

        result = sweep(
            self.runtime.spec,
            parameter,
            linspace(start, stop, steps),
            ticks=ticks,
            costs=costs,
        )
        if result.error:
            self._send_json({"error": result.error}, status=HTTPStatus.BAD_REQUEST)
            return
        self._send_json(result.as_dict())

    def _report(self) -> None:
        """Render the current scenario as downloadable artefacts.

        Returned as one JSON envelope of strings so a browser can save all three
        files from a single request.
        """
        from urllib.parse import parse_qs

        from ..domains.supply import (
            build_report,
            compare,
            default_grid,
            sweep as run_sweep,
            variant,
        )

        query = parse_qs(urlparse(self.path).query)
        ticks = max(1, min(400, int(query.get("ticks", ["30"])[0])))
        variant_name = query.get("variant", [None])[0]
        sweep_parameter = query.get("sweep", [None])[0]

        spec = self.runtime.spec
        comparison = None
        if variant_name:
            try:
                comparison = compare(spec, variant(spec, variant_name), ticks=ticks)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

        sensitivity = None
        if sweep_parameter:
            try:
                grid = default_grid(spec, sweep_parameter, steps=8)
                sensitivity = run_sweep(spec, sweep_parameter, grid, ticks=ticks)
            except (ValueError, KeyError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

        report = build_report(
            spec, ticks=ticks, comparison=comparison, sweep=sensitivity
        )
        self._send_json(
            {
                "digest": report.scenario_digest,
                "markdown": report.to_markdown(),
                "json": report.to_json(),
                "csv": report.to_csv(),
                "filename": _slug(spec.name),
            }
        )

    def _compare(self) -> None:
        """Run the current scenario against a named variant, offline.

        Both arms replay the same demand curve, so the result isolates the
        mechanism the variant changes.  The run is synchronous: it is a few
        dozen ticks of pure Python and returns in milliseconds.
        """
        from ..domains.supply.compare import VARIANT_LABELS, compare, variant

        try:
            body = self._read_json()
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        name = str(body.get("variant", ""))
        ticks = max(1, min(400, int(body.get("ticks", 30))))
        try:
            other = variant(self.runtime.spec, name)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return

        result = compare(self.runtime.spec, other, ticks=ticks)
        payload = result.as_dict()
        payload["variant"] = name
        payload["variant_label"] = VARIANT_LABELS.get(name, name)
        payload["variants"] = [{"name": k, "label": v} for k, v in VARIANT_LABELS.items()]
        self._send_json(payload)

    def _scenario(self) -> None:
        try:
            document = self._read_json()
            state = self.runtime.apply_spec(document)
        except ValueError as exc:
            field = getattr(exc, "field_path", "")
            self._send_json(
                {"error": str(exc), "field": field}, status=HTTPStatus.UNPROCESSABLE_ENTITY
            )
            return
        self._send_json({"ok": True, "state": state})

    # -- SSE ---------------------------------------------------------------- #
    def _stream(self) -> None:
        channel = self.runtime.subscribe()
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(_SSE_PREAMBLE.encode("utf-8"))
            self.wfile.flush()

            # Prime a mid-run connection so the scene is never empty.
            self._write_event(self.runtime.current_frame())

            while True:
                try:
                    frame = channel.get(timeout=15.0)
                except queue.Empty:
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                    continue
                self._write_event(frame)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.runtime.unsubscribe(channel)

    def _write_event(self, frame: dict[str, Any]) -> None:
        payload = {key: frame[key] for key in _FRAME_KEYS if key in frame}
        payload["playing"] = frame.get("playing")
        payload["speed"] = frame.get("speed")
        payload["activation"] = frame.get("activation")
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
        self.wfile.flush()


def _slug(value: str) -> str:
    """Filesystem-safe stem derived from a scenario name."""
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in value.lower())
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return cleaned.strip("-") or "report"


class VizServer(ThreadingHTTPServer):
    """Threaded HTTP server carrying one or more runtimes and a static root.

    Multiple runtimes let a client render two arms of a comparison side by side
    from one process, sharing the static assets and the connection pool.
    """

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        runtimes: dict[str, SimRuntime],
        static_dir: Path,
        *,
        default_name: str | None = None,
        verbose: bool = False,
    ) -> None:
        if not runtimes:
            raise ValueError("at least one runtime is required")
        super().__init__(address, Handler)

        self.runtimes = dict(runtimes)
        self.default_name = default_name or next(iter(self.runtimes))
        self.runtime = self.runtimes[self.default_name]
        self.verbose = verbose

        Handler.runtime = self.runtime
        Handler.static_dir = Path(static_dir)

    def server_close(self) -> None:
        for runtime in self.runtimes.values():
            runtime.close()
        super().server_close()


def serve(
    runtime: SimRuntime | dict[str, SimRuntime],
    static_dir: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    verbose: bool = False,
) -> VizServer:
    """Bind a server without blocking; the caller runs ``serve_forever``.

    Accepts either a single runtime (named ``A``) or a mapping of names to
    runtimes for side-by-side comparison.
    """
    runtimes = {"A": runtime} if isinstance(runtime, SimRuntime) else dict(runtime)
    return VizServer(
        (host, port), runtimes, Path(static_dir), default_name="A", verbose=verbose
    )
