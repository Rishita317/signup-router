"""BIG PICTURE
This file is the thin CSV half of the router. It makes no decisions of its own.
  1. `python3 start.py route` calls route(ctx).
  2. route() asks router/routing.py (decide_all) for every signup's decision.
  3. It turns each decision into one dict: the five required columns plus company, tier, fit_score and flags.
  4. The kit writes those dicts to out/routing.csv, and the `work` rows are what the sequences use.
router/handler.py reads the same decide_all(), so the chat reply and this CSV can never disagree.

The routing table. This is one of the two files to edit (router/handler.py is the other).

`python3 start.py route` calls route(ctx) in a fresh process and writes what it returns to
out/routing.csv. Return one dict per signup with these keys (extra keys become extra columns):

  signup_id   from product_signups
  action      one of:
                work            a rep works it this week; its contact goes into sequences
                hold            a person decides before anyone works it (the reason says what to decide)
                self_serve      no rep and no sequence; the product's own onboarding looks after it
                do_not_contact  nobody contacts it
  owner      the rep who should work it (a name from salesforce_users), or blank
  priority    1 = work first, 2 next, ...; blank if the row isn't worked
  reason      why, in a sentence Marcus's team can act on

Sequences go to the rows marked `work`. ctx is the same as in router/handler.py: ctx.db.query(sql, params),
ctx.catalog, ctx.today, ctx.now. print() output is shown when the command finishes.

The decisions themselves live in router/routing.py, which router/handler.py also uses, so the reply and
this table can't disagree.
"""

from __future__ import annotations

from router.kit import Context
from router.routing import decide_all


def route(ctx: Context) -> list[dict]:
    return [{"signup_id": d.signup_id, "action": d.action, "owner": d.owner, "priority": d.priority,
             "reason": d.reason, "company": d.company, "tier": d.tier,
             "fit_score": "" if d.fit_score is None else d.fit_score, "flags": ";".join(d.flags)}
            for d in decide_all(ctx)]
