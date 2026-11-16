"""The router's reply in the conversation. This is one of the two files to edit (router/route.py is the other).

Every message from the conversation page (or `python3 start.py ask "..."`) calls handle(message, ctx)
in a fresh process, so your changes apply on the next message without a restart.

  message.text        what the person wrote
  message.user        who wrote it, e.g. "Marcus Reyes"
  message.channel     where it was posted, e.g. "#gtm-ops"
  message.history     earlier turns in this thread: [{"role": "user" | "assistant", "user": ..., "text": ...}]

  ctx.db.query(sql, params=None)   read-only SQL (DuckDB) against the tables described in CATALOG.md.
                                   Returns a list of dict rows with .columns, .scalar(), .to_markdown().
                                   Use ? placeholders for values: ctx.db.query("... where x = ?", [value])
  ctx.db.tables(), ctx.db.columns(table), ctx.db.engine ("duckdb", or "sqlite" if the start banner said so)
  ctx.catalog         CATALOG.md as text
  ctx.today           the snapshot's fixed "today" (datetime.date); ctx.now is the fixed time (UTC)
  ctx.state           a dict kept for this thread between messages (JSON-compatible values only)

Return a string. The page shows it as plain text in a monospaced font, so Markdown tables and lists stay
readable but are not rendered. print() output appears in the reply's trace, along with every query. You
can add modules next to this file and import them (from router import helpers). No model is built in; if
you want the router to call one, wire it in with your own AI access.

The starter below only shows that the plumbing works. Replace it with something useful.
"""

from __future__ import annotations

from router.kit import Context, Message


def handle(message: Message, ctx: Context) -> str:
    signups = ctx.db.query("select count(*) as n from product_signups").scalar()
    return (
        f"You asked: {message.text}\n\n"
        f"I can see {len(ctx.db.tables())} tables and {signups} signups "
        f"(now is {ctx.now:%A %Y-%m-%d %H:%M} UTC in this snapshot).\n"
        "I don't route anything yet. Edit router/handler.py and router/route.py."
    )
