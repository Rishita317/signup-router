"""The routing table. This is one of the two files to edit (router/handler.py is the other).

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

The starter below only shows that the plumbing works. Replace it with something useful.
"""

from __future__ import annotations

from router.kit import Context


def route(ctx: Context) -> list[dict]:
    signups = ctx.db.query("select signup_id from product_signups order by signed_up_at")
    return [{"signup_id": s["signup_id"], "action": "hold", "owner": "", "priority": "",
             "reason": "not routed yet"} for s in signups]
