# Signup router: take-home

## The task

Every week Sales Development decides which new product signups to work and who owns each, using data spread
across the product, HubSpot, Salesforce, Cargo and the warehouse. This project has a small synthetic snapshot of those tables (`CATALOG.md`) and a
Slack-style conversation page. The router is two Python functions: `router/handler.py` replies in the
conversation, and `router/route.py` returns the routing table. Neither does anything useful yet. Use your own
editor, coding agent and model access.

There are two parts. Plan on about 2 hours in total.

### Part 1: build it (about 75 minutes)

1. Marcus Reyes, who runs Sales Development, posts in #gtm-ops: **"Which of last week's signups should my
   team work first, who owns each, and why? Sequences go out at noon."** Make the router answer this well
   for him, in two places:
   - **The reply** on the conversation page. Marcus is the default user there and in `python3 start.py ask`.
   - **`python3 start.py route`**, which writes `out/routing.csv`: one row per signup with `signup_id`,
     `action` (`work`, `hold`, `self_serve` (no rep) or `do_not_contact`), `owner` (a rep's name, or blank),
     `priority` (1 = work first; blank if not worked) and `reason`. Sequences go to the `work` rows.
     `router/route.py`'s docstring has the details.
2. Fill in `NOTES.md`, one page at most, under its headings.

### Part 2: take it to production (about 45 minutes)

In production the router runs on every new signup, writes the owner and fit score to Salesforce, and enrolls
contacts in sequences. The stack: Snowflake with dbt (where these tables live), Fivetran loading HubSpot and
Salesforce, Cargo for enrichment and orchestration, and Apollo or Unify for sequences. Write `PRODUCTION.md`,
two pages at most, with one diagram (Mermaid, or an image next to it). Answer each of its headings under that
heading.

Write about this data and what you found in it, not a design that would fit any company. Your agent can help
write it up, but make the calls yourself: we read your agent's conversation for both parts.

### Your coding agent's conversation

Before you pack, export your agent's conversation into `agent-logs/` (`agent-logs/README.md` says how for the
common tools). Any format is fine, but send the conversation as it happened, not a summary. Include every
session or tool you used. Removing private details is fine.

**Time:** no more than 2 hours in total, within 72 hours of receiving this. Unfinished is fine: say in
`NOTES.md` what you'd do next.

**How we review it.** We run the router, ask Marcus's question, then read your commits, notes, plan and agent
conversation. We look at whether the routing is
right and useful to Marcus, how you checked it, how honest the router is about what the data can and can't
support, how you directed and checked your agent, and whether the plan would hold up. If something
in the data affects a route, the reply and that row's `reason` should say so, not only your notes. We don't
grade polish, the UI or the amount of code. A rules-only router is a complete, passable build.

**Rules vs a model (required decision).** We don't provide an API key. Decide which parts of the router (at
runtime, not your coding agent) stay rules-based and which, if any, go to a model or agentic step, and why.
Record it twice: for what you built, under "What I built and why" in `NOTES.md`, and for production, under
"Rules vs a model" in `PRODUCTION.md`. Either side can be right. Name at least one trade-off (for example
auditability versus flexibility, cost, latency or failure modes).

If the router calls a model, read the key from an environment variable named in `NOTES.md`, and never commit
a key. Without a key it must still answer Marcus and write `routing.csv`, or say clearly why it can't. We may
run it with our own key, but that isn't expected.

If something is unclear, make a reasonable assumption, note it in `NOTES.md` and keep going.

## Submitting

Commit as you go; we read your history. When you're done, run `python3 start.py pack`. It writes
`signup-router-submission.zip` next to this folder, with your git history and without `.venv`, caches or
`.env` files. Reply to the email with the zip attached, or with a link to a
private repo shared with us.

## Getting started

You need Python 3.9 or newer (on Debian/Ubuntu, also `python3-venv`). Run:

```bash
python3 start.py
```

Then open http://127.0.0.1:8765 (or the address it prints) to chat as Marcus. The first run creates `.venv`
and installs DuckDB, usually in under a minute. If that fails, it falls back to built-in SQLite and says why;
that's fine for the exercise.

## Where things are

| path | what it is |
|---|---|
| `router/handler.py` | the router's reply. Its docstring lists what you can use |
| `router/route.py` | the routing table behind `python3 start.py route` |
| `CATALOG.md` | tables, keys, columns and the snapshot's "now" |
| `data/*.csv` | the snapshot's contents |
| `router/kit/` | supplied plumbing (page, runner, read-only queries). You shouldn't need to change it |

## From the terminal

```bash
python3 start.py ask "Which tables can you see?"                # one message, with its trace (--json for JSON)
python3 start.py chat                                           # a conversation in the terminal
python3 start.py route                                          # run router/route.py, write out/routing.csv
python3 start.py sql "select * from product_signups limit 5"    # a read-only query (--max-rows N shows more)
python3 start.py check                                          # check the setup
python3 start.py setup                                          # retry installing DuckDB after a fallback
python3 start.py pack                                           # build the submission zip
```

Each message and `route` run uses a fresh process, so edits apply on the next one. Every reply carries a trace
of the SQL it ran and anything it printed.
