# Plan: Part 1 — build the signup router

> **Status: built and reviewed. This file is the original plan, corrected to match the final build.**
> What changed after the first build (found by the independent reviewer subagent or by running the code):
> - **Mercato is a `hold`, not `work`.** Cargo matched `mercato.example` for the signup's `getmercato.example`. The
>   verified domain only proves who signed up, not that Cargo found the right company, so the match is not
>   corroborated (same rule as Brightloop). Result: **11 work, 3 hold, 3 self_serve, 4 do_not_contact**, priorities 1..11.
> - Cache ages and the Eve Wright touch were off by a day in the first draft; the code computes them from `ctx.now`
>   (Brightloop 70, Amberly 83, Saltmarsh 47, Orbit Freight 41 days; Eve Wright 11 days ago). Corrected below.
> - The exact order of the work rows is decided by the priority formula in `router/routing.py` (a judgment call, see
>   `NOTES.md`). The order in the table in section 7 is the original hand estimate, so check `out/routing.csv` for the real one.
> - Opt-out reasons now name the account owner who may still call. Owner and priority stay blank (Q1).

## Context

`router/handler.py` and `router/route.py` are starter stubs that do nothing useful. Marcus Reyes, who runs
Sales Development, needs to post one question in #gtm-ops — *"Which of last week's signups should my team
work first, who owns each, and why? Sequences go out at noon."* — and get an answer he can act on before
noon, plus `out/routing.csv` driving the sequence enrollment.

I read all twelve CSVs in full (21 signups; every table under 25 rows) and joined them by hand before
planning. The data is deliberately seeded with conflicts: duplicate Salesforce accounts, an owner who was
deactivated two weeks ago, opt-outs that disagree between HubSpot and Salesforce, enrichment matched to the
wrong domain from a stale cache, and two of the best accounts in the set hiding behind consumer email
addresses. **The routing is only as good as how it handles those.** That is what this plan is mostly about.

### Where the README and the code disagree

Two small things, both worth knowing before we write code:

1. **The README says the router is "two Python functions"**, but `handler.py`'s docstring explicitly allows
   more: *"You can add modules next to this file and import them (from router import helpers)."* No conflict
   — we add a shared module.
2. **`CATALOG.md` says fit_scores is keyed on `cargo_enrichment.input_domain`** — not on the matched domain
   and not on the org's verified domain. Confirmed in the data: the 16 fit rows are exactly the 16 enriched
   Cargo runs. So a signup whose Cargo run was `skipped` has **no fit score at all**, even when it is
   obviously a real company. The router must not read "no fit score" as "bad fit".

Also note `router/kit/db.py` falls back to stdlib SQLite when DuckDB is unavailable, with a different SQL
dialect. That constrains the architecture (see decision 2).

---

## 1. The project

A weekly triage problem dressed as a chatbot. Every week ~20 people sign up for the product. Some are
enterprise buyers at accounts a rep already owns, some are engineers kicking tyres on a personal Gmail, one
is a competitor. Sales Development has to decide, before sequences go out at noon, which ones a human works,
who that human is, and which ones nobody should email.

Everything needed to decide is already in the warehouse — spread over the product DB, HubSpot, Salesforce,
Cargo enrichment and RevOps' territory rules — and the join between those systems is where it goes wrong.
The router is the thing that does the join honestly and shows its work.

## 2. The goal of part one

**Done means:**

- Marcus asks his question on the page (or via `start.py ask`) and gets a reply that ranks last week's
  signups, names an owner for each worked one, gives a reason per row, and says plainly where the data
  can't support a call.
- `python3 start.py route` writes `out/routing.csv` — 21 rows, valid `action` values, no warnings from
  `check_routing`, every `work` row with an owner and a priority.
- Every route that was affected by a data problem says so in **that row's `reason`**, not only in `NOTES.md`
  (the README grades this explicitly).
- `NOTES.md` filled in under its existing headings, one page max, including the rules-vs-model decision.
- Checked independently of the router's own code (section 7).

**Out of scope for part one:** `PRODUCTION.md` (part 2), any change to `router/kit/`, any model/LLM call at
runtime, a web UI, schema changes, and writing back to Salesforce/HubSpot.

## 3. Requirements checklist

The reviewer reports pass/fail against these numbers.

| # | Requirement | Source |
|---|---|---|
| R1 | `handle()` answers Marcus's question: what to work first, who owns each, and why | README P1.1 |
| R2 | The reply is readable as plain monospaced text (no rendered Markdown) | `handler.py` docstring |
| R3 | `route()` returns exactly one row per signup in `product_signups` (21) | `route.py` docstring |
| R4 | `action` is always one of `work`, `hold`, `self_serve`, `do_not_contact` | `context.py:ROUTING_ACTIONS` |
| R5 | `owner` is blank, or the `name` of an **active** user from `salesforce_users` | `route.py` docstring |
| R6 | `priority` is set for every `work` row and blank for every other row | `route.py` docstring |
| R7 | `reason` is one sentence Marcus's team can act on, and names the data problem when one applied | README "How we review it" |
| R8 | An account that already exists in Salesforce keeps its owner; a new account goes to its territory's reps in rotation | `territories` table |
| R9 | Nobody on the suppression list (by email **or** domain) is contacted | `suppression_list`, README |
| R10 | Nobody who has opted out of email in HubSpot or Salesforce goes into a sequence | catalog opt-out columns |
| R11 | The snapshot clock (`ctx.today` / `ctx.now`) is used, never the system clock | `CATALOG.md`, `context.py` |
| R12 | Runs with no API key and no network; no key committed | README "Rules vs a model" |
| R13 | `python3 start.py route` produces no `check_routing` warnings | `cli.py:125` |
| R14 | Works on both engines (DuckDB and the SQLite fallback) | `db.py` |
| R15 | `NOTES.md` complete under its headings, incl. rules-vs-model with a named trade-off | README P1.2 |

## 4. Architecture decisions

**D1. One shared decision module, `router/routing.py`; `handler.py` and `route.py` are thin.**
Both entry points need the identical routing call — the README says sequences go to the `work` rows, so if
the reply and the CSV ever disagree, Marcus is sequencing one list and reading another. `routing.py` exposes
a pure decision function returning structured `Decision` records; `route.py` maps them to CSV dicts,
`handler.py` renders them as text. Neither entry point contains routing logic.
*Rejected:* `route.py` calling `handler.py` or vice versa — one of the two files then has a second job, and
the reply's formatting ends up in the CSV path.

**D2. Load the whole snapshot with a few plain `select *` queries, then join and decide in Python.**
The dataset is ~150 rows total, so SQL buys no performance. It costs portability: `db.py` falls back to
SQLite with a different dialect, and the normalizing this data needs (lower-casing emails, stripping
`https://`/`www.`/trailing slashes off websites, domain matching, date arithmetic against a fixed `now`) is
where dialects differ most. Python also makes the per-row `reason` natural to build alongside the decision.
*Rejected:* one big SQL join — a correct one here needs `regexp_replace`, duplicate-account detection and
rotation logic, which would be dialect-specific and effectively untestable row by row.

**D3. Rules only at runtime. No model.**
No API key is provided, R12 requires it to work without one, and every input is a small set of structured
columns — there is no free-text field that needs a model to read. The trade-off is **auditability and
reproducibility versus flexibility**: a rules router gives Marcus a `reason` traceable to named columns and
the same answer every run, which is what a revenue-affecting routing decision needs, but it only answers
questions we anticipated, and a question phrased unusually gets the capability list rather than an answer.
Recorded in `NOTES.md` with where a model *would* earn its place (parsing free-form follow-ups in the
handler — not the routing decision itself).

**D4. Identity resolution keys on the org's `verified_domain` first, the Cargo `input_domain` second.**
This is the most consequential decision in the build. Cargo only enriches the **email** domain and skips
consumer domains, and HubSpot only associates a company by email domain — so joining on email alone orphans
`tara.kaur.dev@gmail.example` and `jonas.berg@outlook.example`. Both are in fact **Fernway** and **Tidemark
Logistics**, each with a DNS-verified domain, live SSO, and the 1st and 3rd highest API usage in the whole
week, and each with an existing Salesforce account and owner. A verified domain is a DNS proof the org
controls it — stronger evidence than a provider's guess. Keying on it turns the week's best two signups from
"self-serve, no company" into "work first, owner already known".
*Rejected:* keying on `email` domain (loses Fernway and Tidemark), or on Cargo's `matched_domain` (it is the
provider's guess, and is wrong or drifted for Brightloop and Mercato).

**D5. Salesforce accounts are matched on a normalized `website`, and more than one match is a `hold`.**
`website` is free text entered by whoever created the account: `halcyonpay.example`,
`https://www.HalcyonPay.example/`, `http://northwind.example`. Normalizing (lower-case, strip scheme/`www.`/
trailing slash) is what finds Northwind's account at all, since HubSpot's `salesforce_account_id` for it is
blank. It also reveals that **Halcyon has two accounts** — `Halcyon Pay` (Prospect, Dev Shah) and
`Halcyon Payments, Inc.` (Customer, Ben Okafor) — which is a person's decision, not a router's (D7).

**D6. `owner` must be an active user; an inactive account owner falls through to territory rotation, flagged.**
R5 says a rep's name, and a deactivated user cannot work a lead. Quill Health's account owner **Erin Walsh
was deactivated 2026-03-31**, and Quill Health is a tier-A, 2,480-employee account. Holding it would park the
week's 5th-best lead over a stale Salesforce field, so the router assigns the ENT-NA rotation and the reason
says the account still needs reassigning in Salesforce.
*Rejected:* `hold` on every inactive owner — correct-looking, but it costs Marcus real pipeline for a CRM
hygiene problem he can't fix before noon.

**D7. `hold` is reserved for conflicts a human must resolve, not for "we're unsure".**
Three rows qualify in this snapshot: **Halcyon** (duplicate accounts, one of them a `Customer` — expansion,
not SDR outbound, and two different owners) and **Brightloop** (three red flags at once: Cargo matched
`brightloop.example` → `brightloopenergy.example`, from a **cache fetched 2026-02-03, 70 days stale**, and
the org has no verified domain and 120 API requests — yet the nightly fit model scored it 75/tier A off that
match, which would route a hobby project to an enterprise AE) and **Mercato** (Cargo matched `mercato.example`
for the signup's `getmercato.example`; the verified domain does not corroborate the match, yet it sets the
territory, owner and 85/A fit score). Everything else gets a decision plus a caveat
in its reason. Keeping `hold` scarce is what makes it mean something.

**D8. Rotation is deterministic: new accounts in a territory are ordered by `signed_up_at` and dealt
round-robin.** Every turn runs in a fresh process, so there is no state to carry a rotation pointer; a
hash or random pick would make the CSV differ between runs and destroy reproducibility.
*Rejected:* balancing by each rep's current open workload — that data isn't in the snapshot.

**D9. Priority is a single ranked list, 1..N over the `work` rows.** Marcus asked "what to work *first*", and
`route.py` says `1 = work first, 2 next, ...`. Rank on tier/fit, then product engagement (verified domain,
SSO state, `api_requests_7d`), with existing accounts ahead of cold ones and `signed_up_at` as the
tie-break — so an unknown fit score (Fernway, Tidemark) is ranked on product signal rather than dropped.

## 5. Implementation steps

### Files

| file | status | what goes in it |
|---|---|---|
| `router/routing.py` | **new** | the whole decision engine: snapshot load, normalization, identity resolution, suppression/opt-out, ownership, priority, reason text |
| `router/route.py` | edit | `route()` → `decide_all(ctx)` → CSV dicts. ~15 lines |
| `router/handler.py` | edit | `handle()` → `decide_all(ctx)` → formatted reply. Question routing + text layout |
| `checks/verify_routing.py` | **new** | independent checker, stdlib only, reads `data/*.csv` + `out/routing.csv` (section 7) |
| `NOTES.md` | edit | fill the existing headings |
| `router/kit/**` | **do not touch** | supplied plumbing |

### Order of work

1. **`routing.py` — snapshot + normalization.** `load_snapshot(ctx)`: one `select *` per table into dicts
   keyed for lookup. Helpers: `norm_email`, `norm_domain(website_or_domain)`, `domain_of(email)`.
   `CONSUMER_DOMAINS = {"gmail.example", "outlook.example", "yahoo.example"}` (named in `CATALOG.md`).
2. **Identity resolution** (D4/D5) → per signup: company domain, Cargo run, fit row, HubSpot contact/company,
   Salesforce account(s) and contact, and a list of `flags` (stale cache, domain mismatch, duplicate
   accounts, missing fit, inactive owner, prior campaign touch, low confidence).
3. **Suppression and consent** (R9/R10) → `do_not_contact`, checked before anything else and on the
   lower-cased email plus its domain.
4. **Action** (`work` / `hold` / `self_serve` / `do_not_contact`), then **owner** (existing account owner if
   active → else territory rotation), then **priority**, then **reason** built from the decision + flags.
5. **`route.py`**, then **`handler.py`**.
6. **`checks/verify_routing.py`** and the hand-derived expectations table.
7. **`NOTES.md`** last, once the numbers are real.

### Signatures where files meet

```python
# router/routing.py
@dataclass
class Decision:
    signup_id: str
    action: str            # work | hold | self_serve | do_not_contact
    owner: str             # active salesforce_users.name, or ""
    priority: str          # "1", "2", ... or "" when not worked
    reason: str            # one sentence, names the data problem when one applied
    # context the reply uses but the CSV doesn't need as required columns:
    name: str; email: str; company: str; domain: str
    tier: str; fit_score: int | None
    signed_up_at: str
    flags: list[str]

def decide_all(ctx) -> list[Decision]:
    """Every signup in product_signups, ranked. The single source of truth for both entry points."""

def snapshot_warnings(ctx) -> list[str]:
    """Data problems worth telling Marcus about even where they didn't change a route."""
```

```python
# router/route.py
def route(ctx) -> list[dict]:
    # one dict per Decision: signup_id, action, owner, priority, reason
    # + extra columns the kit keeps: company, tier, fit_score, flags (";"-joined)

# router/handler.py
def handle(message, ctx) -> str: ...
def _weekly_briefing(decisions, warnings, ctx) -> str: ...   # the default answer
def _explain_one(decisions, needle) -> str | None            # follow-ups about one signup/company
```

### The reply (R1/R2)

Plain text, monospaced-safe, in this order: a one-line headline (counts per action and the noon deadline);
**Work first**, a numbered list of the `work` rows with owner, tier/fit and the one-line reason; **Hold —
decide before noon**, the 2 rows with what to decide and who decides; **Not contacting**, with the rule that
excluded each; **Self-serve**; then **What this is built on and what it can't tell you** — the unknown fit
scores, the stale enrichment, the opt-out disagreements, and the owner workload skew (Carla Mendes draws 3
of the top 6). Keep it under ~60 lines.

Question routing in `handle()` stays deliberately small (D3): a known signup_id/email/company name in the
text → `_explain_one`; anything routing-shaped or empty → the briefing; otherwise a short, honest
capability list rather than a guess.

## 6. Edge cases

All of these are **present in this snapshot** — the list is derived from the data, not imagined.

| # | Case | Who it is | Handling |
|---|---|---|---|
| E1 | Email case differs across systems | `J.Hale@RivalAuth.example` vs suppression's `j.hale@rivalauth.example` | lower-case every email before any comparison — otherwise a competitor gets sequenced |
| E2 | Website free-text formats | `https://www.HalcyonPay.example/`, `http://northwind.example`, `www.northwind.example` | normalize scheme/`www.`/case/trailing slash |
| E3 | Consumer email hiding a real company | Tara Kaur → Fernway, Jonas Berg → Tidemark | resolve via `product_orgs.verified_domain` (D4) |
| E4 | Genuinely personal signups | Zed Park, Mo Ali, Luca Bianchi (12–40 API requests, no verified domain, no company) | `self_serve`, no owner, no sequence |
| E5 | No fit score at all | Fernway, Tidemark (Cargo `skipped`) | rank on product signal; reason says the fit score is missing and why. **Never** treat missing as 0 |
| E6 | Duplicate Salesforce accounts, conflicting type/owner | Halcyon (Prospect/Dev Shah + Customer/Ben Okafor) | `hold`; reason names both accounts and both owners |
| E7 | Stale cached enrichment driving the fit score | Brightloop (cache 2026-02-03, 70d), Amberly (83d), Saltmarsh (47d), Orbit Freight (41d) | flag over 30 days; staleness alone never changes the action. `hold` comes from an uncorroborated domain mismatch (D7) |
| E8 | `matched_domain` ≠ `input_domain` | Brightloop → brightloopenergy, Mercato → mercato | flag in the reason; it decided the employee count, so it decided the territory |
| E9 | Inactive account owner | Quill Health → Erin Walsh (deactivated 2026-03-31) | territory rotation + "reassign in Salesforce" in the reason (D6) |
| E10 | Opt-outs disagreeing between systems | Pat Kim (HubSpot opted out 2026-04-12, Salesforce says false, last touched 2026-02-10); Dana Ross (Salesforce opted out 2026-04-12, HubSpot false); Priya Nair (HubSpot opted out 2025-06-03) | an opt-out in **either** system wins; reason names the system, the date, and that the other system disagrees |
| E11 | Missing HubSpot→Salesforce link though the account exists | Northwind (`salesforce_account_id` blank; account found by normalized website) | fall back to website match; flag the broken link |
| E12 | Territory with no reps | `SELF-SERVE` (`reps` blank) | `self_serve`, owner blank — never invent a rep |
| E13 | Already in an outbound sequence | Eve Wright (Apollo EU banking outbound, 2026-04-03 — 11 days ago), Kai Moreau (Apollo, Feb) | work, but the reason warns against double-enrolling |
| E14 | Right at a territory boundary | Harborline (11 employees vs the `< 10` self-serve cut) | follow RevOps' rule as written; priority sorts it last (open question Q2) |
| E15 | Question the data can't answer | e.g. "what did they do in the product?" | say what is missing and which table would hold it — never invent |
| E16 | Nulls from `NULLSTR ''` | blank `verified_domain`, `employee_count`, `hs_company_id` | treat as unknown, not as zero/false |

## 7. Testing

### Expected routes, derived by hand from the CSVs

I joined these from the raw CSVs before any code existed; the reviewer re-derives them independently. 21
rows: **11 work, 3 hold, 3 self_serve, 4 do_not_contact.**

| # | signup | action | owner | why |
|---|---|---|---|---|
| 1 | Tara Kaur · Fernway | work | Ava Lindqvist | SSO live, 26,900 API calls (highest), existing account; **no fit score** (Cargo skipped gmail) |
| 2 | Eve Wright · Saltmarsh Bank | work | Carla Mendes | tier A 85, SSO live, 11,300 calls; **Apollo touch 11 days ago — don't double-enroll** |
| 3 | Jonas Berg · Tidemark | work | Carla Mendes | SSO live, 9,800 calls, existing account; **no fit score** (Cargo skipped outlook) |
| 4 | Blake Stone · Amberly | work | Ava Lindqvist | tier A 85, existing account; **enrichment cached 83 days** |
| 5 | Lee Chen · Quill Health | work | ENT-NA rotation | tier A 85; **account owner Erin Walsh deactivated 2026-03-31 — reassign in Salesforce** |
| 6 | Mara Keller · Veloce | work | Carla Mendes | tier A 75, SSO draft, 4,100 calls, existing account |
| 7 | Ana Ruiz · Mercato | **hold** | — | **changed in review (was work):** Cargo matched mercato.example (Mercato Group, 9,400 employees), not getmercato.example, and the verified domain doesn't corroborate it; it drives the territory, owner and 85/A fit |
| 8 | Sam Patel · Northwind | work | Femi Adeyemi | tier B 65; **HubSpot→Salesforce link missing, account matched on website** |
| 9 | Kai Moreau · Pinewood Labs | work | Femi Adeyemi | tier B 50, CTO is a known contact; prior Apollo touch (Feb) |
| 10 | Noor Haddad · Gridline | work | Gia Russo | tier C 35, 37 employees → COM-EU |
| 11 | Theo Marsh · Harborline | work | COM-NA rotation | tier C 35, 11 employees — just over the self-serve line |
| 12 | Ivy Tran · Cobalt Studio | work | COM-NA rotation | tier C 25, 75 API calls — lowest-value worked row |
| 13 | Mika Ito · Halcyon Payments | **hold** | — | two Salesforce accounts, one a **Customer** (Ben Okafor) and one a Prospect (Dev Shah) — expansion or outbound is RevOps' call |
| 14 | Ola Nowak · Brightloop | **hold** | — | tier A rests on a **70-day-old cached match to a different domain**; no verified domain, 120 API calls |
| 15–17 | Zed Park, Mo Ali, Luca Bianchi | self_serve | — | consumer email, no company org, 12–40 API calls |
| 18 | Jordan Hale · RivalAuth | do_not_contact | — | on the suppression list as a **competitor** |
| 19 | Pat Kim · Orbit Freight | do_not_contact | — | HubSpot opt-out 2026-04-12 (Salesforce still says false) |
| 20 | Dana Ross · Latticeworks | do_not_contact | — | Salesforce opt-out 2026-04-12 (HubSpot still says false) |
| 21 | Priya Nair · Oakridge | do_not_contact | — | HubSpot opt-out since 2025-06-03 |

### Sample questions and expected answers

| Marcus asks | the reply must |
|---|---|
| "Which of last week's signups should my team work first, who owns each, and why?" | rank all 11 work rows with owners and reasons, surface the 3 holds and the 4 excluded, and state the missing fit scores |
| "Why isn't Halcyon on the list?" | name both Salesforce accounts, both owners, and the Customer/Prospect conflict |
| "Can we email Pat Kim?" | no — HubSpot opt-out 2026-04-12, and say Salesforce disagrees |
| "Who owns Fernway?" | Ava Lindqvist, via the existing account found through the verified domain |
| "What's Brightloop's fit score?" | 75/tier A, **and** that it is computed from a stale, mismatched match and shouldn't be trusted |
| "How many people are on each rep's list?" | per-owner counts, including Carla Mendes' three |
| "Which of them use Terraform?" | say the snapshot has no such data and name what it does have |

### Checking independently of the router

Three layers, none of which trust `routing.py`:

1. **`checks/verify_routing.py`** — stdlib `csv` only, reads `data/*.csv` and `out/routing.csv` and asserts
   invariants without re-implementing the decisions: all 21 signup_ids present exactly once; `action` in the
   allowed set; every `work` row has an owner and a priority and every other row has neither; priorities are
   exactly `1..N` with no gaps or ties; every owner exists in `salesforce_users` with `is_active = true`;
   every suppressed email/domain is `do_not_contact`; every HubSpot/Salesforce opt-out is not `work`; every
   `work` row whose account exists and whose owner is active is owned by that account's owner.
2. **The hand-derived table above**, diffed row by row against `out/routing.csv`.
3. **Both engines** — run `start.py route` normally and again with `ROUTER_ENGINE=sqlite`; the two CSVs must
   be byte-identical (R14), which also proves D8's determinism.

### Commands

```bash
python3 start.py route                     # expect: 21 rows, work 11/hold 3/self_serve 3/do_not_contact 4, no warnings
python3 checks/verify_routing.py           # expect: all invariants pass
ROUTER_ENGINE=sqlite python3 start.py route --out out/routing-sqlite.csv
diff out/routing.csv out/routing-sqlite.csv # expect: identical
python3 start.py ask "Which of last week's signups should my team work first, who owns each, and why? Sequences go out at noon."
python3 start.py ask "Why isn't Halcyon on the list?"
python3 start.py ask "Which of them use Terraform?"
```

## 8. Developer and reviewer briefs

### Developer

**Gets:** this plan, the repo, and the requirements table. **Returns:** `router/routing.py`,
`router/handler.py`, `router/route.py`, `checks/verify_routing.py`, the output of every command in section 7,
and a short note on anything it had to decide that the plan didn't cover.

Must: follow the architecture decisions D1–D9; use `ctx.today`/`ctx.now` only; keep SQL to simple portable
selects; make every `reason` name the data problem where one applied; add no dependency beyond the stdlib.
Must not: touch `router/kit/`, change the CSVs, call any network or model, invent a rep or a fit score, or
commit a key. Must say so rather than improvise if the plan looks wrong — a wrong plan followed exactly is
worse than a flagged disagreement.

### Reviewer

**Starts with fresh context** — the README, `CATALOG.md`, the data and the code, **not** this plan's expected
routes (so it derives them independently) but **yes** the requirements table R1–R15.

**Returns:** pass/fail per requirement with evidence — the command it ran and the output, or the file and
line. Plus any route it believes is wrong, with its own derivation from the CSVs. It runs the tests itself,
including both engines. **It does not edit code.** Anything it can't check it marks "not verified" rather
than guessing.

**Loop:** developer fixes what failed → reviewer re-checks only the failures plus anything they touched.
After two rounds, whatever is still open comes to Marcus-the-manager with both positions stated, rather
than a third round.

## 9. Decisions made and questions still open

### Settled by the manager (2026-12-21)

| # | Question | Decision |
|---|---|---|
| Q1 | Action for an email opt-out, given there is no "work, but don't email" | **`do_not_contact`.** The reason says it is email-channel only, names the system and date, notes the other system disagrees, and that the account owner may still call. |
| Q2 | Cobalt Studio and Harborline: territory rule says work, fit says self-serve | **Work them, ranked last.** RevOps' rule stands as written; priority tells the team where to stop. `NOTES.md` flags that Marcus may want a fit/usage floor later. |
| Q3 | Quill Health's deactivated account owner | **Reassign to the ENT-NA rotation**, with "reassign the Salesforce account" in the reason (D6). |
| Q4 | Priority format | **Strict ranking 1..11** over the `work` rows, no ties. |
| Q7 | Mercato (added after the independent review) | **Hold.** Same rule as Brightloop: a Cargo match to a different domain that nothing corroborates doesn't get an owner. |

### Built as recommended (not objected to in review)

| # | Question | My recommendation |
|---|---|---|
| Q5 | How stale is too stale for a cached enrichment? | 30 days. Flags Brightloop (70d), Amberly (83d), Saltmarsh (47d), Orbit Freight (41d). Staleness only adds a flag and a caveat; it never changes the action by itself. |
| Q6 | Halcyon: hold for RevOps, or route to the Customer account's owner (Ben Okafor)? | Hold. A Customer is an expansion motion owned by an AE, not an SDR sequence — exactly the call a human should make, and the reply tells Marcus who to ask. |

## Verification

Run every command in section 7 and confirm: 21 rows with the 11/3/3/4 split, no `check_routing` warnings,
`verify_routing.py` green, the two engines byte-identical, and the three sample questions answered as the
table says. Then read `out/routing.csv` end to end — 21 rows is small enough to check by eye, and every
`reason` should be a sentence Marcus could paste into Slack.
