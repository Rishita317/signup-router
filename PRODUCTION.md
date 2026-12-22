# Taking it to production

The router runs on every new signup. It writes the owner and fit score to Salesforce and enrolls contacts in
sequences. Snowflake and dbt hold the tables, Fivetran loads HubSpot and Salesforce, Cargo enriches and
orchestrates, and Apollo or Unify sends the sequences.

The design rests on one rule. **Marcus's team trusts a route only if they can see what it came from and how fresh it was, and a bad input holds the row instead of guessing.** The week's 21 signups showed seven ways the data goes wrong. Everything below answers those.

## Diagram

```mermaid
flowchart LR
  subgraph COL["COLLECT"]
    subgraph SRC[Sources]
      PG[Product DB]:::s
      HS[HubSpot]:::s
      SF[Salesforce]:::s
      CG[Cargo]:::s
    end
    RAW[(Raw copy<br/>Snowflake)]
  end
  subgraph CLN["CLEAN"]
    NORM[Clean and match<br/>dbt]
    G1{{Gate 1<br/>data checks}}
  end
  subgraph DEC_["DECIDE"]
    REV[Review queue<br/>a person decides]
    RULES[Routing rules]
    DEC[(Decisions table)]
    G2{{Gate 2<br/>check before send}}
    OUT[Send<br/>Salesforce, Apollo or Unify]
    CHAT[Marcus: reply<br/>and CSV]
    MON[Monitoring]
  end
  SRC -->|Fivetran| RAW
  RAW --> NORM
  NORM --> G1
  G1 -->|fail| REV
  G1 -->|pass| RULES
  RULES --> DEC
  DEC --> G2
  G2 -->|pass| OUT
  G2 -->|fail| REV
  DEC --> CHAT
  DEC --> MON
  REV -->|decision| DEC
  classDef s fill:#1e3a8a,stroke:#1e3a8a,color:#ffffff
```

A rendered copy of this diagram is in `System_Design_Work_OS.png`.

- **Sources:** where the data lives today.
- **Raw copy:** Fivetran loads it into Snowflake unchanged, so any decision can be replayed.
- **Clean and match:** dbt turns every company into one clean domain and one company ID.
- **Gate 1:** holds mismatched or duplicate-account rows. Stale or inactive-owner rows are flagged and routed on.
- **Review queue:** the one place a person steps in.
- **Routing rules:** consent first, then owner, then rank.
- **Decisions table:** every action, owner, priority and reason, with the rules version. Chat, CSV and sequences all read it, so they cannot disagree.
- **Gate 2:** consent is re-read just before anything is sent.
- **Send:** writes the owner and fit score to Salesforce, then enrolls in Apollo or Unify.
- **Marcus: reply and CSV:** the chat answer and `routing.csv`.
- **Monitoring:** tracks drift, rep overrides and holds.

## Where each fix lives and how it's tested

| Problem in this data | Fix and where it lives | Test |
|---|---|---|
| Real companies behind gmail/outlook (Fernway, Tidemark) | dbt keys identity on `product_orgs.verified_domain`, not email domain | The two signups must come out `work` |
| Free-form websites; Halcyon has two accounts; Northwind's HubSpot link is blank | One `normalize_domain()` macro; the ID map links the systems | Unit test on the formats seen; no domain maps to two open accounts |
| Old Cargo cache (Brightloop 70 days, Amberly 83, Saltmarsh 47, Orbit Freight 41) | `fit_age_days` computed in dbt | A dbt test sets the stale flag at 30 days; it flags the row, it doesn't block it |
| Cargo matched a different domain than the one asked about (Brightloop, Mercato) | Trust the match only if the org's verified domain equals the matched domain | Fixtures for both expect `hold` |
| No fit score (Cargo skipped Fernway, Tidemark) | Stays null, ranked on product signal, never read as 0 | No row ever gets fit 0 |
| Owner deactivated (Quill Health, Erin Walsh) | Falls to territory rotation; reason says to reassign | No `work` row has an inactive owner |
| Opt-outs disagree (Pat Kim, Dana Ross); case differs (RivalAuth) | An opt-out in either system wins; emails lower-cased | Every opted-out or suppressed contact is `do_not_contact` |

`checks/verify_routing.py` already covers the inactive-owner, consent and duplicate-account rows in the repo. The other tests would be written as dbt tests in CI, and a failure blocks the deploy.

## How the system catches these problems before a rep sees them

Gate 1 runs per signup before routing. Its named checks: **stale_enrichment** (cache over 30 days), **domain_mismatch** (Cargo's matched domain differs from the one asked about, and the verified domain doesn't back it), **duplicate_account** (more than one Salesforce match), **inactive_owner**, and **consent_conflict** (opt-outs disagree across systems). These are production names; the router's flags are named differently. A mismatch or duplicate (Brightloop, Mercato, Halcyon) sets `hold` and sends the row to the review queue with its evidence, and RevOps decides. A consent conflict (Pat Kim, Dana Ross) resolves to `do_not_contact`, because an opt-out in either system wins. A check that only weakens confidence (the stale caches on Saltmarsh and Amberly, Quill Health's inactive owner) stays a flag, is written in the row's `reason`, and the row is routed on. Gate 2 re-reads consent just before sending, so an opt-out that arrives after routing is still honored.

## How you'd know routing stays right after launch

- **Overrides:** log every rep reassignment or rejection. A rising override rate on one rule means that rule is wrong.
- **Hold rate:** 3 of 21 this week. A sudden jump (say, to 10) means a source broke; 0 means a gate went quiet. These are starting values to tune.
- **Weekly sample:** RevOps checks about 10 decisions against the sources, to start.
- **Fit vs outcome:** compare fit tier with meetings booked, since fit has no outcome data behind it yet.
- **Drift:** alert when missing fit scores or Cargo mismatches move off their baseline.

## Failures and retries

Decisions and the Salesforce and sequence writes are keyed on `signup_id` plus rules version, so a duplicate arrival or a retry updates one row and enrolls once. Writes go in order: Salesforce owner, then sequence enrollment. If enrollment fails, the row stays `pending_enroll`, retries twice with backoff, and alerts if the second retry also fails. It is never dropped. Rate limits queue and retry. If a source is down or late, nothing is sent, and the reply to Marcus says "waiting on HubSpot sync" instead of giving a stale answer.

## What the router may read and write

- **Own service account, least privilege.** It reads the Snowflake `marts` schema only and writes two Salesforce fields, Owner and fit score. It cannot touch Account type or opt-out fields, and enrolling needs only a sequence permission.
- **Consent before send.** Consent is the first rule and runs again in Gate 2. No later rule can override `do_not_contact`.
- **Audit trail.** Each decision stores its input row versions and rules version, so "why wasn't Pat Kim emailed?" can be replayed from the raw copy months later.

## Rules vs a model

Routing stays rules at runtime: consent, owner, territory, ranking, holds. Reasons trace to named columns, the same input gives the same answer, and nothing costs tokens per signup. The trade-off is flexibility: rules only handle the cases we wrote, so a new data quirk needs a new rule. A model gets two narrow jobs: suggesting fuzzy company matches ("Halcyon Pay" vs "Halcyon Payments, Inc.") for a human to confirm once into a mapping table, and turning Marcus's phrasing into a structured question. It never decides a route, consent or a send, because a model misreading a field could enroll someone who opted out.

## What you'd leave out for now, and the biggest risk you're accepting

Left out: rebalancing rotation by rep workload (not in the data), validated fit and engagement weights, model-assisted matching, and Slack-native chat. Biggest risk: **the priority weights are my judgment, untested against outcomes**, so the work-list order is defensible but unproven. Override and fit-vs-outcome monitoring is the mitigation. Second risk: a source going stale without an error (Fivetran lag), which only the freshness check catches.
