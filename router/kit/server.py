"""Local Slack-style conversation page. Only serves the page and its JSON API on 127.0.0.1."""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from router.kit.context import BOT_NAME, DEFAULT_CHANNEL, DEFAULT_USER, REFERENCE_DATE, REFERENCE_TIME
from router.kit.runner import invoke, stop_active_turns

PAGE = Path(__file__).resolve().parent / "static" / "index.html"


class Threads:
    """Conversation history and state, owned by the server. A turn is saved only if it succeeded."""

    def __init__(self) -> None:
        self._threads: dict[str, dict] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def lock(self, thread_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(thread_id, threading.Lock())

    def get(self, thread_id: str) -> dict:
        return self._threads.setdefault(thread_id, {"history": [], "state": {}})

    def reset(self, thread_id: str) -> None:
        self._threads.pop(thread_id, None)


def make_handler(info: Callable[[], dict], threads: Threads):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SignupRouter/1"

        def log_message(self, fmt, *args):  # keep the terminal for useful lines only
            pass

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: dict) -> None:
            self._send(status, json.dumps(payload, default=str).encode("utf-8"), "application/json")

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif path == "/api/info":
                self._json(200, info())
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._json(400, {"error": "invalid JSON"})
                return
            thread_id = str(body.get("thread_id") or "default")
            if self.path == "/api/reset":
                with threads.lock(thread_id):  # waits for a turn still running in this thread
                    threads.reset(thread_id)
                self._json(200, {"ok": True})
                return
            if self.path != "/api/message":
                self._json(404, {"error": "not found"})
                return
            text = str(body.get("text") or "").strip()
            if not text:
                self._json(400, {"error": "empty message"})
                return
            user = str(body.get("user") or DEFAULT_USER)
            channel = str(body.get("channel") or DEFAULT_CHANNEL)
            with threads.lock(thread_id):
                thread = threads.get(thread_id)
                result = invoke({"text": text, "user": user, "channel": channel, "thread_id": thread_id,
                                 "history": thread["history"], "state": thread["state"]})
                if result.get("ok"):
                    thread["history"] = thread["history"] + [
                        {"role": "user", "user": user, "text": text},
                        {"role": "assistant", "user": BOT_NAME, "text": result.get("reply") or ""},
                    ]
                    thread["state"] = result.get("state") or {}
            _log_turn(user, text, result)
            self._json(200, result)

    return Handler


def _log_turn(user: str, text: str, result: dict) -> None:
    trace = result.get("trace") or {}
    status = "ok" if result.get("ok") else "ERROR"
    print(f"[{time.strftime('%H:%M:%S')}] {user}: {text[:70]!r} -> {status}, "
          f"{len(trace.get('queries') or [])} queries, {(trace.get('ms') or 0) / 1000:.1f}s", flush=True)


def find_port(preferred: int, attempts: int = 20) -> int:
    for port in range(preferred, preferred + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise OSError(f"No free port between {preferred} and {preferred + attempts - 1}; use --port.")


def serve(port: int, engine: str) -> None:
    def info() -> dict:
        return {"reference_date": REFERENCE_DATE.isoformat(), "reference_time": f"{REFERENCE_TIME} UTC",
                "engine": engine, "default_user": DEFAULT_USER, "default_channel": DEFAULT_CHANNEL,
                "bot_name": BOT_NAME}

    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(info, Threads()))
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        stop_active_turns()
        server.server_close()
