"""BIG PICTURE: the router's reply in the conversation. router/routing.py makes every decision; this file only
decides which view of those decisions to show Marcus, and lays it out as plain monospaced text.

Every message from the conversation page (or `python3 start.py ask "..."`) calls handle(message, ctx)
in a fresh process.

How handle() picks an answer (rules only, no model; first match wins):
  1. The message names a signup, person, company or email -> explain that one (_explain)
  2. It asks about each rep's load                          -> counts per owner (_workload)
  3. It is the weekly "what do we work first" question      -> the full briefing (_briefing)
  4. Anything else                                          -> say what the data can and can't answer
                                                               (_cannot_answer), rather than guess

Why rules rather than a model: the answer must match routing.csv exactly and be traceable to named columns.
The cost is that an unusually phrased question lands on option 4. That is deliberate: it says so instead of
inventing an answer.

  message.text        what the person wrote
  ctx.db / ctx.now    the read-only warehouse and the snapshot's fixed "now" (see router/kit/context.py)
"""

from __future__ import annotations

import re
import textwrap
from collections import Counter

from router.kit import Context, Message
from router.routing import decide_all, snapshot_warnings

WIDTH = 100  # wrap width; the page is monospaced plain text, so no Markdown


def handle(message: Message, ctx: Context) -> str:
    decisions = decide_all(ctx)
    text = message.text.lower()

    # 1. a question about particular people or companies
    matched = [d for d in decisions if any(_mentions(text, n) for n in d.names)]
    if matched:
        return "\n\n".join(_explain(d) for d in matched[:4])

    # 2. a question about workload per rep
    if any(k in text for k in ("each rep", "per rep", "every rep", "workload", "rep's list", "reps list",
                               "how many")):
        return _workload(decisions)

    # 3. the weekly question
    if any(k in text for k in ("work first", "should my team", "last week", "signup", "who owns", "routing",
                               "prioriti", "sequence", "noon", "who should")):
        return _briefing(decisions, ctx)

    # 4. everything else
    return _cannot_answer(message.text)


def _mentions(text: str, name: str) -> bool:
    """True if `name` appears in the question as a whole word or phrase (so 'mo' does not match 'more')."""
    return bool(name) and re.search(r"(?<![\w.@-])" + re.escape(name) + r"(?![\w@-])", text) is not None


def _wrap(text: str, indent: str = "    ") -> str:
    # a bullet prefix like "  - " only starts the first line; continuation lines line up under the text
    return textwrap.fill(text, WIDTH, initial_indent=indent, subsequent_indent=" " * len(indent),
                         break_on_hyphens=False)  # keep 'ENT-NA' and 'opt-out' in one piece


# ------------------------------------------------------------------ the weekly briefing

def _briefing(decisions: list, ctx: Context) -> str:
    by = lambda action: [d for d in decisions if d.action == action]
    work = sorted(by("work"), key=lambda d: int(d.priority))
    counts = (f"work {len(work)}, hold {len(by('hold'))}, self-serve {len(by('self_serve'))}, "
              f"do not contact {len(by('do_not_contact'))}")
    lines = [f"{len(decisions)} signups from the last week ({counts}). Sequences go out to the {len(work)} "
             f"'work' rows only. Snapshot time: {ctx.now:%a %Y-%m-%d %H:%M} UTC.", ""]

    lines.append("WORK, in this order:")
    for d in work:
        tier = f"tier {d.tier} {d.fit_score}" if d.fit_score is not None else "no fit score"
        lines.append(f"{d.priority:>3}. {d.company} ({d.name}) -> {d.owner}  [{tier}]")
        lines.append(_wrap(d.reason))

    lines += ["", "HOLD, decide before noon:"]
    for d in by("hold"):
        lines.append(f"  - {d.company} ({d.name})")
        lines.append(_wrap(d.reason, "      "))

    lines += ["", "DO NOT CONTACT:"]
    for d in by("do_not_contact"):
        lines.append(f"  - {d.company} ({d.name})")
        lines.append(_wrap(d.reason, "      "))

    lines += ["", "SELF-SERVE (no rep, no sequence): " + ", ".join(d.name for d in by("self_serve")) + "."]

    load = Counter(d.owner for d in work)
    lines += ["", "Load: " + ", ".join(f"{o} {n}" for o, n in load.most_common()) + "."]

    warnings = snapshot_warnings(decisions)
    if warnings:
        lines += ["", "WHAT THE DATA CAN'T FULLY TELL YOU:"]
        lines += [_wrap(w, "  - ") for w in warnings]
    lines += ["", "Ask about any signup or company by name for the detail behind its row."]
    return "\n".join(lines)


# ------------------------------------------------------------------ one signup

def _explain(d) -> str:
    head = f"{d.name} ({d.company or 'no company'}): {d.action.upper().replace('_', '-')}"
    if d.action == "work":
        head += f", priority {d.priority}, owner {d.owner}"
    lines = [head, _wrap(d.reason, "  ")]
    lines += ["", "  What the data says:"] + [_wrap(f, "    - ") for f in d.facts]
    return "\n".join(lines)


# ------------------------------------------------------------------ workload

def _workload(decisions: list) -> str:
    work = [d for d in decisions if d.action == "work"]
    load = Counter(d.owner for d in work)
    lines = [f"{len(work)} signups are being worked, split by owner:"]
    for owner, n in load.most_common():
        names = ", ".join(f"{d.company or d.name} (#{d.priority})" for d in work if d.owner == owner)
        lines.append(f"  {owner}: {n}  {names}")
    lines.append("This counts this week's signups only; open work from earlier weeks isn't in the snapshot.")
    return "\n".join(lines)


# ------------------------------------------------------------------ honest fallback

def _cannot_answer(question: str) -> str:
    return ("I can't answer that from the data I have, and I won't guess.\n\n"
            "I can see: last week's signups with their product org (SSO, API use), HubSpot and Salesforce "
            "contacts and accounts, Cargo enrichment and fit scores, the suppression list and opt-outs, "
            "campaign touches, and RevOps' territories. I can't see in-product behaviour beyond API request "
            "counts, or anything about what a person does or uses inside the product.\n\n"
            "Try: 'Which signups should my team work first?', 'Why isn't Halcyon on the list?', "
            "'Can we email Pat Kim?', or 'How many people are on each rep's list?'")
