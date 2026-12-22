# Notes

One page at most. Short bullets are fine.

## What I built and why

Rules-only: no model at runtime, no API key. `router/routing.py` makes every decision; the reply
(`router/handler.py`) and `out/routing.csv` (`router/route.py`) both call it, so they can't disagree.

- Rule order: suppression or opt-out -> `do_not_contact`; conflicts a person must settle -> `hold`; no company or
  too small -> `self_serve`; otherwise `work` (the existing account's active owner, else a territory rotation).
- The company comes from the org's verified domain first, so Fernway and Tidemark (personal email) aren't lost.
- Priority = 0.5 x fit (50 if unknown) + 0.5 x product use + 5 for an existing account; the weights are my judgment.
- **Trade-off:** auditability and reproducibility versus flexibility. Each reason traces to named columns and the
- Same data gives the same answer, but the reply only understands question shapes I anticipated; anything else gets "I can't answer that" plus what the data does hold.

## How I checked the routes were right

- `plan.md` has hand-derived expected routes; an independent reviewer subagent re-derived them from the CSVs.
- `checks/verify_routing.py` (stdlib only, doesn't import the router) checks structure, active owners, and that
  suppressed or opted-out people are never worked. A tampered CSV makes it fail.
- DuckDB and `ROUTER_ENGINE=sqlite` runs gave identical CSVs.

## What the router holds or flags, and why

Result: 11 work, 3 hold, 3 self-serve, 4 do-not-contact.

- **Hold, Halcyon:** two Salesforce accounts on one domain, a Prospect (Dev Shah) and a Customer (Ben Okafor).
- **Hold, Brightloop and Mercato:** Cargo matched a different domain than the signup's, and nothing corroborates the
  match. That match sets territory, owner and the A-tier fit score. Brightloop's is also a 70-day-old cache.
- **Do not contact:** RivalAuth (suppressed competitor); Pat Kim, Priya Nair (HubSpot opt-out) and Dana Ross
  (Salesforce opt-out). The other system disagrees, but an opt-out in either wins. Reasons name the account owner.
- **Fernway, Tidemark:** worked with no fit score (Cargo skips personal email); ranked on product use.
- **Quill Health:** owner Erin Walsh deactivated 2026-03-31, so it goes to the ENT-NA rotation.
- Caches over 30 days old (Brightloop, Orbit Freight, Saltmarsh, Amberly) show in the `flags` column and the reply's
  caveats; Orbit Freight's reason doesn't mention it.
- Also flagged: Northwind's missing HubSpot link; Eve Wright's Apollo touch 11 days ago.

## What I'd do next with another day

- Ask Marcus if Cobalt Studio (fit 25) and Harborline (fit 35) need a fit or usage floor; they are ranked last.
- Rotation ignores reps' existing workload, which isn't in the snapshot.
- Tune the priority weights and 30-day staleness limit against what converts.
- I would use a model that turns Marcus's phrasing into structured requests with rules that still answer it, because Marcus is a human being and he can write one request in many different ways, but the Our router should still be able to answer it.

## Where AI helped, where it was wrong, and how I caught it

- A coding agent wrote the plan and first build; a second pass fixed wrapping and wrote the checker.
- `plan.md`'s cache ages were a day high (Brightloop 72, data gives 70); computing from `ctx.now` caught it.
- The reviewer found Mercato wrongly treated as corroborated: the verified domain matched Cargo's input domain,
  which proves who signed up, not that Cargo found the right company. Now held.
- I asked it to launch two subagents: one is a developer, and one is a reviewer. It did not. Even though I mentioned it in the plan.md, it did not run it. I checked for it myself, found that it did not launch the agents, and then launched it myself.

## Running it

`python3 start.py route`, then `python3 checks/verify_routing.py`. No environment variables needed.
