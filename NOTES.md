# Notes

One page at most. Short bullets are fine.

## What I built and why

Rules-only: no model at runtime, no API key. `router/routing.py` makes every decision; the reply
(`router/handler.py`) and `out/routing.csv` (`router/route.py`) both call it, so they can't disagree.

- Rule order: suppression or opt-out -> `do_not_contact`; conflicts a person must settle -> `hold`; no company or
  too small -> `self_serve`; otherwise `work` (the existing account's active owner, else a territory rotation).
- The company comes from the org's DNS-verified domain first, then the email domain. That puts Fernway and Tidemark
  (personal email, heavy API use, existing accounts) near the top instead of in self-serve.
- Priority = 0.5 x fit (50 if unknown) + 0.5 x product use + 5 for an existing account. The weights are my
  judgment, not a RevOps rule.
- **Trade-off:** auditability and reproducibility versus flexibility. Each reason traces to named columns and the
  same data gives the same answer, but the reply only understands question shapes I anticipated; anything else
  gets "I can't answer that" plus what the data does hold.

## How I checked the routes were right

- `plan.md` holds hand-derived expected routes; an independent reviewer subagent re-derived them from the CSVs.
- `checks/verify_routing.py` (stdlib only, doesn't import the router) checks one row per signup, allowed actions,
  owner and priority only on `work`, priorities 1..N, active owners, and that suppressed or opted-out people are
  never worked. I tampered with a copy of the CSV to confirm it fails.
- `route` on DuckDB and with `ROUTER_ENGINE=sqlite` gave identical CSVs.
- I read the replies to the sample questions against the CSV. Nobody has validated the priority weights.

## What the router holds or flags, and why

Result: 11 work, 3 hold, 3 self-serve, 4 do-not-contact.

- **Hold, Halcyon:** two Salesforce accounts on one domain, a Prospect (Dev Shah) and a Customer (Ben Okafor).
- **Hold, Brightloop and Mercato:** Cargo matched a different domain than the signup's, and nothing corroborates the
  match. That match sets territory, owner and the A-tier fit score. Brightloop's is also a 70-day-old cache.
- **Do not contact:** RivalAuth (suppressed competitor). Pat Kim and Priya Nair (HubSpot opt-out) and Dana Ross
  (Salesforce opt-out); the other system disagrees, and an opt-out in either wins. Reasons name the account owner
  who may still call. Email is blocked, not phone.
- **Fernway, Tidemark:** worked with no fit score, because Cargo skips personal email; ranked on product use.
- **Quill Health:** its owner Erin Walsh was deactivated 2026-03-31, so it goes to the ENT-NA rotation.
- Stale caches over 30 days (Brightloop, Orbit Freight, Saltmarsh, Amberly) show in the `flags` column and the
  reply's data-caveats list. Only Saltmarsh's and Amberly's work reasons say so; Orbit Freight's reason doesn't.
- Also flagged: Northwind's missing HubSpot link; Eve Wright's Apollo touch 11 days ago (don't double-enroll).

## What I'd do next with another day

- Ask Marcus whether Cobalt Studio (fit 25) and Harborline (fit 35) need a fit or usage floor; RevOps' size rule
  says work them, so they are ranked last.
- Rotation ignores reps' existing workload, which isn't in the snapshot.
- Tune priority weights and the 30-day staleness limit against what converts.

## Where AI helped, where it was wrong, and how I caught it

- A coding agent wrote the plan and the first build; a second pass fixed the reply's wrapping and wrote the checker.
  I made the calls on opt-outs, Cobalt and Harborline, Quill Health, and strict ranking.
- `plan.md`'s cache ages were a day too high (Brightloop 72, data gives 70); I caught it by computing from `ctx.now`.
- The reviewer found that the first build treated Mercato's match as corroborated because the verified domain
  equalled Cargo's input domain; that only proves who signed up, not that Cargo found the right company. Fixed:
  Mercato is now held.

## Running it

`python3 start.py route`, then `python3 checks/verify_routing.py`. No environment variables needed.
