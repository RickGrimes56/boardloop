"""Local HTTP API for the cockpit. Binds to loopback only."""

from __future__ import annotations

import json
import os
import queue
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from boardloop import __version__
from boardloop.config import ConfigError
from boardloop.engine import Busy, Engine, TooManyStreams


def serve(root: Path, port: int) -> None:
    engine = Engine(root)
    handler = _make_handler(engine)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    bound = httpd.server_address[1]
    _write_pid(bound)
    try:
        httpd.serve_forever()
    finally:
        _clear_pid(bound)
        httpd.server_close()


def pid_path(port: int) -> Path:
    return Path.home() / ".boardloop" / f"{port}.pid"


def _write_pid(port: int) -> None:
    path = pid_path(port)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(os.getpid()), encoding="utf-8")


def _clear_pid(port: int) -> None:
    path = pid_path(port)
    try:
        if path.is_file() and path.read_text(encoding="utf-8").strip() == str(os.getpid()):
            path.unlink()
    except OSError:
        pass


def _make_handler(engine: Engine):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            if not _allowed(self):
                self._json(403, {"ok": False, "error": "跨站请求已拒绝"})
                return
            path = urlparse(self.path).path
            if path == "/api/health":
                self._json(200, {
                    "ok": True,
                    "root": str(engine.root),
                    "version": __version__,
                })
                return
            if path == "/api/state":
                self._json(200, engine.snapshot())
                return
            if path == "/api/options":
                self._json(200, engine.form_options())
                return
            if path == "/api/events":
                try:
                    self._events()
                except TooManyStreams:
                    self._json(429, {"ok": False, "error": "同时看的人太多"})
                return
            self._json(404, {"ok": False, "error": "没有这个接口"})

        def do_POST(self) -> None:  # noqa: N802
            if not _allowed(self):
                self._json(403, {"ok": False, "error": "跨站请求已拒绝"})
                return
            path = urlparse(self.path).path
            try:
                body = _body(self)
            except ValueError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
                return
            if path == "/api/cancel":
                engine.request_cancel()
                self._json(200, {"ok": True})
                return
            if path == "/api/config":
                try:
                    engine.apply_form(body)
                except Busy as exc:
                    self._json(409, {
                        "ok": False,
                        "error": f"已有任务在跑：{exc.run.get('action')}。等它结束，或点取消。",
                    })
                    return
                except ConfigError as exc:
                    self._json(400, {"ok": False, "error": str(exc)})
                    return
                self._json(200, {"ok": True, "state": engine.snapshot()})
                return
            if path != "/api/run":
                self._json(404, {"ok": False, "error": "没有这个接口"})
                return
            action = str(body.get("action") or "")
            actor = str(body.get("actor") or "user")
            try:
                run_id = engine.start(action, actor)
            except Busy as exc:
                self._json(409, {
                    "ok": False,
                    "error": f"已有任务在跑：{exc.run.get('action')}。等它结束，或点取消。",
                    "run": exc.run,
                })
                return
            except ValueError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
                return
            self._json(202, {"ok": True, "runId": run_id})

        def _events(self) -> None:
            item = engine.subscribe()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                while True:
                    try:
                        snap = item.get(timeout=15)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        continue
                    payload = json.dumps(snap, ensure_ascii=False).encode("utf-8")
                    self.wfile.write(b"event: state\ndata: " + payload + b"\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                return
            finally:
                engine.unsubscribe(item)

        def _json(self, status: int, payload: dict) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

    return Handler


def _allowed(handler: BaseHTTPRequestHandler) -> bool:
    site = handler.headers.get("Sec-Fetch-Site")
    if site is None:
        return True
    return site.lower() in ("same-origin", "none")


def _body(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length") or "0")
    if length < 0 or length > 65536:
        raise ValueError("请求体过大")
    raw = handler.rfile.read(length) if length else b"{}"
    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("请求体不是 JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是对象")
    return payload
