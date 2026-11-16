"""Run one turn in a fresh process: a message through router/handler.py, or a routing run through
router/route.py (`python3 start.py route`).

The parent passes a JSON payload on stdin and a result-file path in ROUTER_RESULT_PATH; the child writes
its JSON result to that file, so nothing the handler prints can be mistaken for the result. Running each
turn in its own process means handler edits apply on the next message, and a crash or hang (including
anything the handler starts) only affects that turn.
"""

from __future__ import annotations

import importlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout

from router.kit.context import (DEFAULT_CHANNEL, DEFAULT_USER, KIT_ROOT, REFERENCE_DATE,
                                  REFERENCE_TIME, Context, Message, Reply, Trace, read_catalog)

DEFAULT_TIMEOUT_SECONDS = 180
MAX_LOG_CHARS = 20_000

# Spawning a turn and registering it happen under one lock, so shutdown can never miss a turn.
_ACTIVE: set = set()
_ACTIVE_LOCK = threading.Lock()
_STOPPING = False


def _bounded(text: str) -> str:
    """Cut to MAX_LOG_CHARS."""
    if len(text) <= MAX_LOG_CHARS:
        return text
    return text[:MAX_LOG_CHARS] + f"\n[kit] output truncated ({len(text) - MAX_LOG_CHARS} more characters)"


class _BoundedLog(io.TextIOBase):
    """Keeps the first MAX_LOG_CHARS characters printed during a turn and counts the rest."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._kept = 0
        self._dropped = 0

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        room = MAX_LOG_CHARS - self._kept
        if room > 0:
            self._parts.append(text[:room])
            self._kept += min(len(text), room)
        self._dropped += max(0, len(text) - max(room, 0))
        return len(text)

    def getvalue(self) -> str:
        text = "".join(self._parts)
        if self._dropped:
            text += f"\n[kit] output truncated ({self._dropped} more characters)"
        return text


class _OutputHead:
    """Drains a child's output pipe, keeping only the head so runaway output costs neither memory nor
    disk. The limit is in bytes, with room for multi-byte characters before the character cut."""

    LIMIT = MAX_LOG_CHARS * 4 + 1024

    def __init__(self, stream) -> None:
        self._data = bytearray()
        self._thread = threading.Thread(target=self._drain, args=(stream,), daemon=True)
        self._thread.start()

    def _drain(self, stream) -> None:
        fd = stream.fileno()
        try:
            while True:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    return
                if not chunk:
                    return
                room = self.LIMIT - len(self._data)
                if room > 0:
                    self._data += chunk[:room]
        finally:
            stream.close()

    def text(self) -> str:
        self._thread.join(2.0)
        return bytes(self._data).decode("utf-8", "replace")


def stop_active_turns() -> None:
    """Stop every running turn and refuse new ones (used when the server shuts down)."""
    global _STOPPING
    with _ACTIVE_LOCK:
        _STOPPING = True
        running = list(_ACTIVE)
    for proc in running:
        _kill_tree(proc)


def _json_copy(value):
    return json.loads(json.dumps(value))


def _rows(result) -> list[dict]:
    """route() must return a list of dicts (one per signup). Values are kept as text."""
    if result is None or isinstance(result, (str, bytes, dict)) or not hasattr(result, "__iter__"):
        raise TypeError(f"route() must return a list of dicts, one per signup; got {type(result).__name__}")
    rows = []
    for number, row in enumerate(result, start=1):
        if not hasattr(row, "keys"):
            raise TypeError(f"route() row {number} is a {type(row).__name__}, not a dict")
        rows.append({str(k): "" if row[k] is None else str(row[k]) for k in row.keys()})
    return rows


def run_turn(payload: dict) -> dict:
    trace = Trace()
    started = time.perf_counter()
    logs = _BoundedLog()
    reply_text, rows, error = None, None, None
    original_state = _json_copy(payload.get("state") or {})
    state = _json_copy(original_state)
    engine = None
    try:
        from router.kit.db import Warehouse

        db = Warehouse(trace)
        engine = f"{db.engine} {db.engine_version}"
        ctx = Context(db=db, catalog=read_catalog(), today=REFERENCE_DATE, now=REFERENCE_TIME,
                      state=state)
        message = Message(text=payload.get("text", ""), user=payload.get("user") or DEFAULT_USER,
                          channel=payload.get("channel") or DEFAULT_CHANNEL,
                          history=list(payload.get("history") or []),
                          thread_id=payload.get("thread_id", ""))
        with redirect_stdout(logs), redirect_stderr(logs):
            if payload.get("mode") == "route":
                result = importlib.import_module("router.route").route(ctx)
            else:
                result = importlib.import_module("router.handler").handle(message, ctx)
        if payload.get("mode") == "route":
            rows = _rows(result)
        elif isinstance(result, Reply):
            reply_text = result.text
        elif result is None:
            reply_text = ""
        else:
            reply_text = str(result)
    except Exception:
        error = traceback.format_exc()
    try:
        state = _json_copy(state)
    except (TypeError, ValueError):
        logs.write("\n[kit] ctx.state held non-JSON values; it was not saved for the next message.\n")
        state = original_state
    return {
        "ok": error is None, "reply": reply_text, "rows": rows, "error": error, "state": state,
        "trace": {**trace.as_dict(), "logs": logs.getvalue(), "engine": engine,
                  "ms": round((time.perf_counter() - started) * 1000)},
    }


def invoke(payload: dict, timeout: float | None = None) -> dict:
    """Run a turn in a child process (what the web page, `ask` and `chat` all use)."""
    timeout = timeout or float(os.environ.get("ROUTER_TURN_TIMEOUT", DEFAULT_TIMEOUT_SECONDS))
    started = time.perf_counter()
    handle, result_path = tempfile.mkstemp(prefix="router-turn-", suffix=".json")
    os.close(handle)
    env = {**os.environ, "PYTHONPATH": str(KIT_ROOT), "ROUTER_RESULT_PATH": result_path}
    group = ({"start_new_session": True} if os.name != "nt"
             else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP})
    proc = None
    try:
        with _ACTIVE_LOCK:
            if _STOPPING:
                return _failure("The kit is shutting down.", "", started, payload)
            proc = subprocess.Popen([sys.executable, "-m", "router.kit.runner"], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=str(KIT_ROOT),
                                    env=env, **group)
            _ACTIVE.add(proc)
        output = _OutputHead(proc.stdout)
        try:
            proc.stdin.write(json.dumps(payload).encode("utf-8"))
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            proc.wait()
            return _failure(f"The handler did not finish within {timeout:.0f}s and was stopped.",
                            output.text(), started, payload)
        try:
            with open(result_path, encoding="utf-8") as result_file:
                result = json.load(result_file)
        except (OSError, json.JSONDecodeError):
            return _failure(f"The runner exited with code {proc.returncode} before producing a reply.",
                            output.text(), started, payload)
        extra = output.text().strip()
        if extra:
            combined = (result["trace"].get("logs", "") + "\n" + extra).strip()
            result["trace"]["logs"] = _bounded(combined)
        return result
    except BaseException:
        if proc is not None and proc.poll() is None:
            _kill_tree(proc)  # interrupted (Ctrl+C) or failed: never leave the turn running
        raise
    finally:
        if proc is not None:
            with _ACTIVE_LOCK:
                _ACTIVE.discard(proc)
        try:
            os.unlink(result_path)
        except OSError:
            pass


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except (ProcessLookupError, PermissionError):
            pass
    else:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    proc.kill()


def _failure(message: str, output: str, started: float, payload: dict) -> dict:
    return {"ok": False, "reply": None, "rows": None, "error": _bounded(f"{message}\n{output}".strip()),
            "state": payload.get("state") or {},
            "trace": {"queries": [], "logs": "", "engine": None,
                      "ms": round((time.perf_counter() - started) * 1000)}}


def main() -> None:
    payload = json.loads(sys.stdin.read() or "{}")
    result = run_turn(payload)
    with open(os.environ["ROUTER_RESULT_PATH"], "w", encoding="utf-8") as result_file:
        json.dump(result, result_file, default=str)


if __name__ == "__main__":
    main()
