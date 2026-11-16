"""Command line for the signup router. Run through start.py, which prepares the environment first."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import csv
import time
from pathlib import Path

from router.kit.context import (BOT_NAME, DEFAULT_CHANNEL, DEFAULT_USER, OUT_DIR, REFERENCE_DATE, REFERENCE_TIME,
                                ROUTING_ACTIONS, ROUTING_COLUMNS, Trace)


def _engine_line() -> tuple[str, str]:
    from router.kit.db import Warehouse, ensure_built, requested_engine

    engine = requested_engine()
    print(f"Preparing the warehouse ({engine})...", flush=True)
    ensure_built(engine)
    db = Warehouse(Trace(), engine)
    label = f"{db.engine} {db.engine_version}"
    db.close()
    return engine, label


def cmd_serve(args) -> int:
    from router.kit.server import find_port, serve

    engine, engine_label = _engine_line()
    port = find_port(args.port)
    print(f"\nOpen http://127.0.0.1:{port} in your browser to chat as {DEFAULT_USER} in {DEFAULT_CHANNEL}.\n"
          f"  today      {REFERENCE_DATE:%A %Y-%m-%d} (now {REFERENCE_TIME:%Y-%m-%d %H:%M} UTC)\n"
          f"  warehouse  {engine_label}, read-only, loaded from data/*.csv\n"
          f"  edit       router/handler.py (the reply) and router/route.py (routing.csv);\n"
          f"             edits apply on the next message, no restart\n"
          f"  terminal   python3 start.py ask \"Which tables can you see?\"\n"
          f"             python3 start.py route   (writes out/routing.csv)\n")
    if engine == "sqlite":
        print("  NOTE: DuckDB is not installed, so this is the SQLite fallback. SQL dialect differs\n"
              "        (no date_trunc; use date() and strftime()). Same data, UI and handler.\n")
    print("Press Ctrl+C to stop.\n", flush=True)
    serve(port, engine_label)
    return 0


def _print_turn(result: dict) -> None:
    trace = result.get("trace") or {}
    if result.get("ok"):
        print(result.get("reply") or "(empty reply)")
    else:
        print("The handler failed:\n" + (result.get("error") or "unknown error"))
    print("\n--- trace " + "-" * 50)
    for i, query in enumerate(trace.get("queries") or [], 1):
        outcome = f"ERROR {query['error']}" if query.get("error") else f"{query.get('row_count')} rows"
        print(f"query {i}: {outcome}, {query.get('ms')} ms\n  " + query["sql"].replace("\n", "\n  "))
    if trace.get("logs"):
        print("printed output:\n  " + trace["logs"].rstrip().replace("\n", "\n  "))
    print(f"total {(trace.get('ms') or 0) / 1000:.1f}s")


def cmd_ask(args) -> int:
    from router.kit.runner import invoke

    result = invoke({"text": args.text, "user": args.user, "channel": args.channel, "history": [],
                     "state": {}})
    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        _print_turn(result)
    return 0 if result.get("ok") else 1


def cmd_chat(args) -> int:
    from router.kit.runner import invoke

    history, state = [], {}
    print(f"Chatting as {args.user} in {args.channel}. /reset starts a new thread, /quit exits.")
    while True:
        try:
            text = input(f"\n{args.user}> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if text in ("/quit", "/exit"):
            return 0
        if text == "/reset":
            history, state = [], {}
            print("(new thread)")
            continue
        if not text:
            continue
        try:
            result = invoke({"text": text, "user": args.user, "channel": args.channel,
                             "history": history, "state": state})
        except KeyboardInterrupt:
            print("\n(stopped that turn)")
            continue
        print()
        _print_turn(result)
        if result.get("ok"):
            history = history + [{"role": "user", "user": args.user, "text": text},
                                 {"role": "assistant", "user": BOT_NAME,
                                  "text": result.get("reply") or ""}]
            state = result.get("state") or {}


def cmd_sql(args) -> int:
    from router.kit.db import QueryError, Warehouse

    db = Warehouse(Trace())
    try:
        result = db.query(args.query, max_rows=args.max_rows)
    except QueryError as exc:
        print(exc)
        return 1
    print(result.to_markdown(max_rows=args.max_rows))
    print(f"\n{len(result)} rows{' (truncated)' if result.truncated else ''} · {db.engine} {db.engine_version}")
    return 0


def check_routing(rows: list[dict], signup_ids: list[str]) -> list[str]:
    """Problems with route()'s rows that would make routing.csv hard to use. Warnings, not errors."""
    problems = []
    missing = [c for c in ROUTING_COLUMNS if any(c not in row for row in rows)]
    if missing:
        problems.append(f"some rows have no {', '.join(missing)} column(s)")
    actions = sorted({row.get("action", "") for row in rows} - set(ROUTING_ACTIONS))
    if actions:
        problems.append(f"action must be one of {', '.join(ROUTING_ACTIONS)}; also found {actions}")
    seen, duplicates = set(), set()
    for row in rows:
        sid = row.get("signup_id", "")
        (duplicates if sid in seen else seen).add(sid)
    if duplicates:
        problems.append(f"{len(duplicates)} signup_id(s) appear more than once")
    unknown = seen - set(signup_ids)
    if unknown:
        problems.append(f"{len(unknown)} signup_id(s) are not in product_signups")
    absent = [sid for sid in signup_ids if sid not in seen]
    if absent:
        problems.append(f"{len(absent)} of {len(signup_ids)} signups have no row")
    return problems


def cmd_route(args) -> int:
    from router.kit.db import Warehouse
    from router.kit.runner import invoke

    result = invoke({"mode": "route", "user": DEFAULT_USER, "channel": DEFAULT_CHANNEL, "state": {}})
    if not result.get("ok"):
        _print_turn(result)
        return 1
    rows = result.get("rows") or []
    db = Warehouse(Trace())
    signup_ids = [r["signup_id"] for r in db.query("select signup_id from product_signups order by signed_up_at")]
    db.close()
    columns = list(ROUTING_COLUMNS)
    for row in rows:
        columns += [k for k in row if k not in columns]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, restval="")
        writer.writeheader()
        writer.writerows(rows)
    counts = {}
    for row in rows:
        counts[row.get("action", "")] = counts.get(row.get("action", ""), 0) + 1
    summary = ", ".join(f"{k or '(blank)'} {v}" for k, v in sorted(counts.items()))
    try:
        shown = args.out.resolve().relative_to(Path.cwd())
    except ValueError:
        shown = args.out
    print(f"Wrote {shown}: {len(rows)} rows ({summary or 'empty'}).")
    for problem in check_routing(rows, signup_ids):
        print(f"warning: {problem}")
    trace = result.get("trace") or {}
    if trace.get("logs"):
        print("printed output:\n  " + trace["logs"].rstrip().replace("\n", "\n  "))
    if args.trace:
        for i, query in enumerate(trace.get("queries") or [], 1):
            outcome = f"ERROR {query['error']}" if query.get("error") else f"{query.get('row_count')} rows"
            print(f"query {i}: {outcome}, {query.get('ms')} ms\n  " + query["sql"].replace("\n", "\n  "))
    return 0


def cmd_check(args) -> int:
    from router.kit.db import SCHEMA, Warehouse
    from router.kit.runner import invoke

    failures = 0
    print(f"python     {platform.python_version()} ({sys.executable})")
    try:
        engine, label = _engine_line()
        db = Warehouse(Trace())
        counts = ", ".join(f"{t} {db.query(f'select count(*) as n from {t}').scalar()}" for t in SCHEMA)
        print(f"warehouse  {label}: {counts}")
    except Exception as exc:
        failures += 1
        print(f"warehouse  FAILED: {exc}")
    started = time.perf_counter()
    result = invoke({"text": "ping", "user": DEFAULT_USER, "channel": DEFAULT_CHANNEL})
    elapsed = time.perf_counter() - started
    if result.get("ok"):
        print(f"handler    ok ({elapsed:.1f}s round trip through router/handler.py)")
    else:
        failures += 1
        print("handler    FAILED:\n" + (result.get("error") or ""))
    routed = invoke({"mode": "route"})
    if routed.get("ok"):
        print(f"route      ok ({len(routed.get('rows') or [])} rows from router/route.py)")
    else:
        failures += 1
        print("route      FAILED:\n" + (routed.get("error") or ""))
    print("\nAll checks passed." if not failures else f"\n{failures} check(s) failed.")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 start.py",
                                     description="Run the signup router (default: the web UI).")
    sub = parser.add_subparsers(dest="command")
    p_serve = sub.add_parser("serve", help="start the conversation UI (default)")
    p_serve.add_argument("--port", type=int, default=int(os.environ.get("ROUTER_PORT", "8765")))
    p_ask = sub.add_parser("ask", help="send one message through the handler and print the reply + trace")
    p_ask.add_argument("text")
    p_ask.add_argument("--user", default=DEFAULT_USER)
    p_ask.add_argument("--channel", default=DEFAULT_CHANNEL)
    p_ask.add_argument("--json", action="store_true", help="print the full result as JSON")
    p_chat = sub.add_parser("chat", help="multi-turn conversation in the terminal")
    p_chat.add_argument("--user", default=DEFAULT_USER)
    p_chat.add_argument("--channel", default=DEFAULT_CHANNEL)
    p_sql = sub.add_parser("sql", help="run a read-only query against the warehouse")
    p_sql.add_argument("query")
    p_sql.add_argument("--max-rows", type=int, default=50)
    p_route = sub.add_parser("route", help="run router/route.py and write out/routing.csv")
    p_route.add_argument("--out", type=Path, default=OUT_DIR / "routing.csv")
    p_route.add_argument("--trace", action="store_true", help="also print the queries route() ran")
    sub.add_parser("check", help="check the environment")

    args = parser.parse_args(argv)
    if args.command in (None, "serve"):
        if args.command is None:
            args.port = int(os.environ.get("ROUTER_PORT", "8765"))
        return cmd_serve(args)
    return {"ask": cmd_ask, "chat": cmd_chat, "sql": cmd_sql, "route": cmd_route,
            "check": cmd_check}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
