"""BIG PICTURE: an independent check of out/routing.csv. It does NOT import anything from router/.

What it does: reads the raw data/*.csv files and the routing table that `python3 start.py route` wrote, then
asserts rules that must hold for any correct routing (not the specific decisions, so it can't just repeat the
router's own logic). Each failure is printed; the exit code is 1 if there were any, 0 if none.

How it connects: run `python3 start.py route` first (it writes out/routing.csv), then
`python3 checks/verify_routing.py`. Uses only the standard library, so it runs without the .venv.

How to read it: load() helpers, then one numbered check per block, each appending to `failures`.
"""

import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACTIONS = {"work", "hold", "self_serve", "do_not_contact"}
failures = []


def load(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def fail(msg):
    failures.append(msg)
    print("FAIL:", msg)


def domain(value):
    """'https://www.HalcyonPay.example/' -> 'halcyonpay.example'."""
    v = re.sub(r"^[a-z][a-z0-9+.-]*://", "", value.strip().lower()).split("/")[0]
    return v[4:] if v.startswith("www.") else v


def truthy(v):
    return v.strip().lower() == "true"


data = lambda name: load(ROOT / "data" / f"{name}.csv")
signups = data("product_signups")
users = {u["name"]: u for u in data("salesforce_users")}
users_by_id = {u["user_id"]: u for u in data("salesforce_users")}
accounts = data("salesforce_accounts")
suppressed_emails = {r["value"].strip().lower() for r in data("suppression_list") if r["kind"] == "email"}
suppressed_domains = {domain(r["value"]) for r in data("suppression_list") if r["kind"] == "domain"}
hs_optout = {r["email"].strip().lower() for r in data("hubspot_contacts") if truthy(r["hs_email_optout"])}
sf_optout = {r["email"].strip().lower() for r in data("salesforce_contacts") if truthy(r["has_opted_out_of_email"])}
routes = load(ROOT / "out" / "routing.csv")
by_id = {}

# 1. one row per signup, none missing, none extra, none twice
ids = [r["signup_id"] for r in routes]
if len(ids) != len(set(ids)):
    fail("duplicate signup_id in routing.csv")
if set(ids) != {s["signup_id"] for s in signups}:
    fail(f"signup_ids differ from product_signups: missing {sorted({s['signup_id'] for s in signups} - set(ids))}, "
         f"extra {sorted(set(ids) - {s['signup_id'] for s in signups})}")
if len(routes) != len(signups):
    fail(f"{len(routes)} rows but {len(signups)} signups")
by_id = {r["signup_id"]: r for r in routes}

# 2. action allowed; owner/priority present exactly on work rows; reason never blank
for r in routes:
    sid, act = r["signup_id"], r["action"]
    if act not in ACTIONS:
        fail(f"{sid}: action '{act}' is not one of {sorted(ACTIONS)}")
    if act == "work":
        if not r["owner"]:
            fail(f"{sid}: work row has no owner")
        if not r["priority"]:
            fail(f"{sid}: work row has no priority")
    else:
        if r["owner"]:
            fail(f"{sid}: {act} row has an owner ({r['owner']})")
        if r["priority"]:
            fail(f"{sid}: {act} row has a priority ({r['priority']})")
    if not r["reason"].strip():
        fail(f"{sid}: empty reason")

# 3. priorities are exactly 1..N over the work rows: no gaps, no ties
prios = [r["priority"] for r in routes if r["action"] == "work"]
if not all(p.isdigit() for p in prios) or sorted(int(p) for p in prios if p.isdigit()) != list(range(1, len(prios) + 1)):
    fail(f"work priorities are not exactly 1..{len(prios)}: {sorted(prios)}")

# 4. every owner is an active salesforce user
for r in routes:
    if r["owner"]:
        u = users.get(r["owner"])
        if u is None:
            fail(f"{r['signup_id']}: owner '{r['owner']}' is not in salesforce_users")
        elif not truthy(u["is_active"]):
            fail(f"{r['signup_id']}: owner '{r['owner']}' is deactivated")

# 5. suppressed emails/domains and opted-out contacts are never worked; suppressed ones are do_not_contact
for s in signups:
    email = s["email"].strip().lower()
    r = by_id.get(s["signup_id"])
    if r is None:
        continue
    if email in suppressed_emails or email.split("@")[-1] in suppressed_domains:
        if r["action"] != "do_not_contact":
            fail(f"{s['signup_id']} ({email}) is on the suppression list but action is {r['action']}")
    if email in hs_optout | sf_optout and r["action"] == "work":
        fail(f"{s['signup_id']} ({email}) opted out in HubSpot or Salesforce but is a work row")
    if email in hs_optout | sf_optout and r["action"] != "do_not_contact":
        fail(f"{s['signup_id']} ({email}) opted out but action is {r['action']} (expected do_not_contact)")

# 6. a work row whose Salesforce account exists, has an active owner and is the ONLY account for that
#    domain must be owned by that owner. Domains with several accounts are skipped (the router holds those).
orgs = {o["org_id"]: o for o in data("product_orgs")}
for s in signups:
    r = by_id.get(s["signup_id"])
    if r is None or r["action"] != "work":
        continue
    dom = domain(orgs[s["org_id"]]["verified_domain"]) or s["email"].strip().lower().split("@")[-1]
    matches = [a for a in accounts if domain(a["website"]) == dom]
    if len(matches) == 1:
        owner = users_by_id.get(matches[0]["owner_id"])
        if owner and truthy(owner["is_active"]) and r["owner"] != owner["name"]:
            fail(f"{s['signup_id']}: account {matches[0]['name']} is owned by {owner['name']} but routed to {r['owner']}")
    elif len(matches) > 1:
        fail(f"{s['signup_id']}: {len(matches)} Salesforce accounts match {dom} but the row is 'work'")

print(f"checked {len(routes)} rows: " + (f"{len(failures)} failure(s)" if failures else "all invariants pass"))
sys.exit(1 if failures else 0)
