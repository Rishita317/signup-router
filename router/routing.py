"""BIG PICTURE: the routing decision, shared by router/handler.py (the reply) and router/route.py (routing.csv).

What this file does, in one paragraph:
  For each of the 21 signups it works out which company they really belong to, looks that company up in
  every system (product, HubSpot, Salesforce, Cargo, fit scores, suppression list), and decides one of four
  actions: work, hold, self_serve or do_not_contact. For `work` rows it also picks the owner and a priority.
  Every decision carries a `reason` that names the data problem behind it, so Marcus can act on it.

How the file is laid out (read top to bottom):
  1. Decision        the result for one signup (what route.py and handler.py both read)
  2. normalizing     small helpers: lower-case emails, strip https:// and www. from websites, parse dates
  3. _Snapshot       loads every table once with plain `select *` into Python dicts, so nothing here
                     depends on SQL dialect (DuckDB vs the SQLite fallback)
  4. _classify       the decision rules for ONE signup (the part to read most closely)
  5. whole week      rotation (who gets new accounts), ranking (priority 1..N), and decide_all(),
                     the single entry point both other files call
  6. snapshot_warnings   caveats about the data to show Marcus in the reply

Why one shared module: the reply and the CSV call the same decide_all(ctx), so they can't disagree.
Rules only: no model, no network, no randomness, so the same data always gives the same answer.

Order of decisions for each signup (earlier rules win):
  1. suppression list, then email opt-out in HubSpot or Salesforce  -> do_not_contact
  2. conflicts a person must resolve (duplicate accounts, an existing Customer,
     a Cargo match to a different domain that the verified domain doesn't confirm, nowhere to place it)          -> hold
  3. no company, or a company too small for a rep                    -> self_serve
  4. otherwise                                                       -> work (owner, then priority)
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime

CONSUMER_DOMAINS = {"gmail.example", "outlook.example", "yahoo.example"}  # named in CATALOG.md
STALE_DAYS = 30            # a cached provider result older than this is flagged
RECENT_TOUCH_DAYS = 30     # an outbound touch newer than this is a double-enrol risk


@dataclass
class Decision:
    signup_id: str
    action: str = "hold"       # work | hold | self_serve | do_not_contact
    owner: str = ""            # an active salesforce_users.name, or ""
    priority: str = ""         # "1", "2", ... for work rows, else ""
    reason: str = ""
    name: str = ""
    email: str = ""
    company: str = ""
    domain: str = ""
    tier: str = ""
    fit_score: int | None = None
    signed_up_at: str = ""
    flags: list = field(default_factory=list)
    facts: list = field(default_factory=list)      # lines the reply shows when asked about one signup
    names: list = field(default_factory=list)      # words a question may use to refer to this signup
    score: float = 0.0
    territory: str = ""
    needs_rotation: bool = False


# ---------------------------------------------------------------- normalizing

def norm_email(value) -> str:
    return (value or "").strip().lower()


def norm_domain(value) -> str:
    """'https://www.HalcyonPay.example/' -> 'halcyonpay.example'."""
    v = (value or "").strip().lower()
    v = re.sub(r"^[a-z][a-z0-9+.-]*://", "", v)
    v = v.split("/")[0].split("?")[0]
    return v[4:] if v.startswith("www.") else v


def domain_of(email: str) -> str:
    return email.split("@", 1)[1] if "@" in email else ""


def _dt(value):
    """DuckDB gives datetimes, SQLite gives text; return a datetime or None."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    return datetime.fromisoformat(str(value).replace("T", " "))


def _day(value) -> str:
    d = _dt(value)
    return d.strftime("%Y-%m-%d") if d else ""


def _truthy(value) -> bool:
    return str(value).strip().lower() in ("true", "1", "t", "yes")


# ---------------------------------------------------------------- loading

class _Snapshot:
    def __init__(self, ctx):
        q = lambda table: list(ctx.db.query(f"select * from {table}"))
        self.now = ctx.now
        self.signups = sorted(q("product_signups"), key=lambda r: (str(r["signed_up_at"]), r["signup_id"]))
        self.orgs = {r["org_id"]: r for r in q("product_orgs")}
        self.hs_contacts = {norm_email(r["email"]): r for r in q("hubspot_contacts")}
        self.hs_companies = {r["hs_company_id"]: r for r in q("hubspot_companies")}
        self.accounts = q("salesforce_accounts")
        self.accounts_by_id = {r["account_id"]: r for r in self.accounts}
        self.sf_contacts = {norm_email(r["email"]): r for r in q("salesforce_contacts")}
        self.users = {r["user_id"]: r for r in q("salesforce_users")}
        self.users_by_name = {r["name"]: r for r in self.users.values()}
        self.territories = {r["territory"]: r for r in q("territories")}
        self.fit = {norm_domain(r["company_domain"]): r for r in q("fit_scores")}
        self.touches = {}
        for r in q("campaign_touches"):
            self.touches.setdefault(norm_email(r["email"]), []).append(r)
        self.cargo = {}
        for r in sorted(q("cargo_enrichment"), key=lambda r: str(r["enriched_at"])):
            self.cargo[norm_email(r["signup_email"])] = r          # latest run wins
        self.suppressed_emails, self.suppressed_domains = {}, {}
        for r in q("suppression_list"):
            if r["kind"] == "email":
                self.suppressed_emails[norm_email(r["value"])] = r
            else:
                self.suppressed_domains[norm_domain(r["value"])] = r


def _territory_for(employees, region) -> str:
    """RevOps' rules in territories.csv, applied as written."""
    if employees is None or not region:
        return ""
    if employees < 10:
        return "SELF-SERVE"
    size = "ENT" if employees >= 1000 else "COM"
    return f"{size}-{region}"


# ---------------------------------------------------------------- one signup

def _classify(s: _Snapshot, row) -> Decision:
    email = norm_email(row["email"])
    org = s.orgs.get(row["org_id"]) or {}
    cargo = s.cargo.get(email) or {}
    enriched = cargo.get("status") == "enriched"
    verified = norm_domain(org.get("verified_domain"))
    email_domain = domain_of(email)
    consumer = email_domain in CONSUMER_DOMAINS
    company_domain = verified or ("" if consumer else email_domain)

    d = Decision(signup_id=row["signup_id"], name=row["full_name"], email=email, domain=company_domain,
                 signed_up_at=str(row["signed_up_at"]))
    api = org.get("api_requests_7d") or 0
    sso = org.get("sso_connection") or "none"

    # --- Salesforce accounts for the company (website is free text, so compare normalized)
    accounts = [a for a in s.accounts if company_domain and norm_domain(a["website"]) == company_domain]
    hs_contact = s.hs_contacts.get(email)
    hs_company = s.hs_companies.get((hs_contact or {}).get("hs_company_id") or "")
    linked = s.accounts_by_id.get((hs_company or {}).get("salesforce_account_id") or "")
    if linked and linked not in accounts:
        accounts.append(linked)
    sf_contact = s.sf_contacts.get(email)

    d.company = (accounts[0]["name"] if len(accounts) == 1 else None) or (org.get("org_name") if company_domain else "") \
        or (cargo.get("company_name") or "")
    d.names = [row["full_name"].lower(), email, row["signup_id"]]
    if company_domain:
        for n in (org.get("org_name"), cargo.get("company_name"), *[a["name"] for a in accounts]):
            word = (n or "").split(" ")[0].strip(",").lower()
            if len(word) >= 4 and word not in d.names:
                d.names.append(word)

    # --- Cargo and fit
    fit = s.fit.get(norm_domain(cargo.get("input_domain"))) if enriched else None
    if fit:
        d.fit_score, d.tier = int(fit["fit_score"]), fit["tier"]
    employees = cargo.get("employee_count") if enriched else None
    region = cargo.get("hq_region") if enriched else None
    fetched = _dt(cargo.get("source_fetched_at"))
    age_days = (s.now - fetched).days if fetched else None
    stale = enriched and cargo.get("source") == "cache" and age_days is not None and age_days > STALE_DAYS
    mismatch = enriched and norm_domain(cargo.get("matched_domain")) != norm_domain(cargo.get("input_domain"))
    # Cargo's MATCH is only corroborated when the org's DNS-verified domain equals the domain Cargo matched;
    # a verified domain equal to the input only proves who the signup is, not that Cargo found the right company
    corroborated = bool(verified) and verified == norm_domain(cargo.get("matched_domain"))

    # --- facts for "tell me about X"
    d.facts.append(f"Signup: {row['full_name']} <{email}>, {_day(row['signed_up_at'])}")
    d.facts.append(f"Org: {org.get('org_name')}; verified domain {verified or 'none'}; SSO {sso}; "
                   f"{api:,} API requests in 7 days")
    if enriched:
        src = f"cached {_day(fetched)} ({age_days} days old)" if cargo.get("source") == "cache" else "live lookup"
        d.facts.append(f"Cargo: {cargo.get('company_name')} ({cargo.get('matched_domain')}), {employees:,} employees, "
                       f"{region}, {cargo.get('industry')}, confidence {cargo.get('match_confidence')}, {src}")
    else:
        d.facts.append("Cargo: skipped, it does not enrich consumer email domains, so there is no company "
                       "size, region or fit score from it")
    d.facts.append(f"Fit: {d.fit_score}/tier {d.tier} ({fit['model_version']})" if fit else
                   "Fit: none (fit_scores only covers domains Cargo enriched)")
    d.facts.append("Salesforce: " + ("; ".join(f"{a['name']} [{a['type']}, owner "
                   f"{s.users.get(a['owner_id'], {}).get('name', 'unknown')}]" for a in accounts) or "no account"))

    caveats = []
    if consumer and company_domain:
        d.flags.append("found_via_verified_domain")
        caveats.append(f"signed up with a personal {email_domain} address but the org's verified domain "
                       f"{company_domain} identifies the company (HubSpot and Cargo could not)")
    if not enriched and company_domain:
        d.flags.append("no_fit")
        caveats.append("no fit score because Cargo skipped the personal email domain, ranked on product use instead")
    if stale:
        d.flags.append("stale_cache")
        caveats.append(f"Cargo's data is a cached result {age_days} days old, so size and fit may be out of date")
    if accounts and hs_company is not None and not hs_company.get("salesforce_account_id"):
        d.flags.append("hs_link_missing")
        caveats.append("HubSpot has no link to this Salesforce account, so the account was matched on its website")
    recent = [t for t in s.touches.get(email, []) if t["recorded_in"] == "salesforce_campaign"]
    for t in recent:
        days = (s.now - _dt(t["touched_at"])).days
        if days <= RECENT_TOUCH_DAYS:
            d.flags.append("recent_outbound")
            caveats.append(f"already in '{t['campaign']}' on {_day(t['touched_at'])} ({days} days ago), "
                           f"check before enrolling to avoid a double touch")
        else:
            caveats.append(f"was in '{t['campaign']}' on {_day(t['touched_at'])}")
    for t in s.touches.get(email, []):
        d.facts.append(f"Touch: {t['campaign']} ({t['recorded_in']}) on {_day(t['touched_at'])}")

    # --- 1. suppression and consent
    supp = s.suppressed_emails.get(email) or s.suppressed_domains.get(email_domain) \
        or s.suppressed_domains.get(company_domain)
    hs_out = hs_contact is not None and _truthy(hs_contact.get("hs_email_optout"))
    sf_out = sf_contact is not None and _truthy(sf_contact.get("has_opted_out_of_email"))
    if hs_contact:
        d.facts.append("HubSpot opt-out: " + (f"yes, {_day(hs_contact['hs_email_optout_at'])}" if hs_out else "no"))
    if sf_contact:
        d.facts.append("Salesforce opt-out: " + (f"yes, {_day(sf_contact['opted_out_at'])}" if sf_out else "no"))
    if supp:
        d.flags.append("suppressed")
        d.action = "do_not_contact"
        d.reason = (f"On the suppression list as '{supp['reason']}' (added {_day(supp['added_at'])}), matched on "
                    f"{supp['kind']} after lower-casing {row['email']}; nobody contacts this signup.")
        return d
    if hs_out or sf_out:
        d.flags.append("opted_out")
        d.action = "do_not_contact"
        where, when = ("HubSpot", hs_contact["hs_email_optout_at"]) if hs_out else ("Salesforce", sf_contact["opted_out_at"])
        other_name, other = ("Salesforce", sf_contact) if hs_out else ("HubSpot", hs_contact)
        if other is None:
            other_note = f"{other_name} has no contact for this email"
        else:
            out_at = _dt(when)
            stamp = _dt(other.get("last_modified")) if other_name == "Salesforce" else None
            other_note = f"{other_name} still shows not opted out"
            if stamp and out_at and stamp < out_at:
                other_note += f" (last updated {_day(stamp)}, before the opt-out)"
            d.flags.append("optout_disagree")
        if len(accounts) != 1:
            call = "the Salesforce accounts do not give a single owner to call" if accounts else \
                "there is no Salesforce account, so no owner to call"
        else:
            acct_owner = s.users.get(accounts[0]["owner_id"])
            call = (f"the account owner {acct_owner['name']} may still call" if acct_owner and _truthy(acct_owner["is_active"])
                    else "the account's Salesforce owner is deactivated, so nobody currently owns a call")
        d.reason = (f"Opted out of email in {where} on {_day(when)}; {other_note}, but an opt-out in either system "
                    f"wins, so no sequence ({call}).")
        return d

    # --- 2. conflicts a person must resolve
    owners = {a["owner_id"] for a in accounts}
    types = {a["type"] for a in accounts}
    if len(accounts) > 1 and (len(owners) > 1 or len(types) > 1):
        d.flags.append("duplicate_accounts")
        desc = " and ".join(f"'{a['name']}' ({a['type']}, {s.users.get(a['owner_id'], {}).get('name', 'unknown owner')})"
                            for a in accounts)
        d.action = "hold"
        d.reason = (f"Two Salesforce accounts match {company_domain}: {desc}; decide whether this is customer "
                    f"expansion or prospect outbound and merge the accounts before anyone sequences it.")
        return d
    if len(accounts) == 1 and accounts[0]["type"] == "Customer":
        d.action = "hold"
        d.reason = (f"{accounts[0]['name']} is an existing Customer owned by "
                    f"{s.users.get(accounts[0]['owner_id'], {}).get('name', 'unknown')}; decide whether the account "
                    f"owner handles it before it goes into outbound sequences.")
        return d
    if enriched and mismatch and not corroborated:
        d.flags.append("domain_mismatch")
        why = f", from a {age_days}-day-old cached result," if stale else ""
        proof = f"the verified domain is {verified}, not the matched one" if verified else "no verified domain"
        d.action = "hold"
        d.reason = (f"Cargo matched {cargo.get('matched_domain')} ({cargo.get('company_name')}, {employees:,} employees) "
                    f"for {cargo.get('input_domain')}{why} and nothing corroborates that match ({proof}; "
                    f"{api:,} API requests in 7 days), yet it drives the territory, the owner and the "
                    f"{d.tier or 'no'}-tier fit score of {d.fit_score}; confirm the company before assigning an owner.")
        return d

    # --- 3. nobody to route to
    if not company_domain:
        d.action = "self_serve"
        d.reason = (f"Personal {email_domain} address with no verified domain and no company on the workspace "
                    f"({api:,} API requests in 7 days), so product onboarding looks after it.")
        return d
    territory = _territory_for(employees, region)
    owner_user = s.users.get(accounts[0]["owner_id"]) if len(accounts) == 1 else None
    if territory == "SELF-SERVE" and not accounts:
        d.territory = territory
        d.action = "self_serve"
        d.reason = (f"{employees} employees is under RevOps' 10-person floor and there is no Salesforce account, "
                    f"so product onboarding looks after it.")
        return d

    # --- 4. work: pick the owner
    d.action = "work"
    fit_txt = f"fit {d.fit_score}/{d.tier}" if fit else "no fit score"
    sso_txt = {"active": "SSO live", "draft": "SSO in draft"}.get(sso, "")
    use_txt = f"{api:,} API requests in 7 days" + (f", {sso_txt}" if sso_txt else "")
    if owner_user and _truthy(owner_user["is_active"]):
        d.owner = owner_user["name"]
        lead = f"Existing {accounts[0]['type'].lower()} account owned by {d.owner}"
    elif accounts:
        d.flags.append("inactive_owner")
        gone = f"{owner_user['name']} was deactivated on {_day(owner_user['deactivated_on'])}" if owner_user \
            else "its owner is not in salesforce_users"
        d.territory, d.needs_rotation = territory, True
        lead = f"The Salesforce account's owner {gone}, so it goes to the {territory} rotation (reassign the account in Salesforce)"
    elif territory:
        d.territory, d.needs_rotation = territory, True
        lead = f"New account, so it goes to the {territory} rotation ({employees:,} employees, {region})"
    else:
        d.action = "hold"
        d.reason = (f"No Salesforce account and no company size or region from Cargo, so there is no territory to "
                    f"route {company_domain} to; place it manually.")
        return d
    d.reason = "; ".join([lead, fit_txt, use_txt] + caveats) + "."

    # --- priority score (0 to 100): fit and product use equally, plus a bonus for an existing account
    eng = (50 * min(1.0, math.log10(1 + api) / 4.3) + {"active": 40, "draft": 20}.get(sso, 0)
           + (10 if verified else 0))
    d.score = 0.5 * (d.fit_score if fit else 50) + 0.5 * eng + (5 if accounts else 0)
    return d


# ---------------------------------------------------------------- the whole week

def _assign_rotation(s: _Snapshot, decisions: list) -> None:
    """New accounts in a territory are dealt to its active reps in signup order. Deterministic on purpose:
    every run is a fresh process, so there is no pointer to remember."""
    dealt = {}
    for d in decisions:
        if d.action != "work" or not d.needs_rotation:
            continue
        terr = s.territories.get(d.territory) or {}
        reps = [r.strip() for r in (terr.get("reps") or "").split(";") if r.strip()]
        reps = [r for r in reps if r in s.users_by_name and _truthy(s.users_by_name[r]["is_active"])]
        if not reps:
            d.action, d.reason = "hold", f"The {d.territory} territory has no active rep to take this; place it manually."
            continue
        d.owner = reps[dealt.get(d.territory, 0) % len(reps)]
        dealt[d.territory] = dealt.get(d.territory, 0) + 1


def _rank(decisions: list) -> None:
    worked = sorted((d for d in decisions if d.action == "work"), key=lambda d: (-d.score, d.signed_up_at))
    for i, d in enumerate(worked, 1):
        d.priority = str(i)


def decide_all(ctx) -> list:
    """One Decision per signup, in signup order. The single source of truth for the reply and routing.csv."""
    s = _Snapshot(ctx)
    decisions = [_classify(s, row) for row in s.signups]
    _assign_rotation(s, decisions)
    _rank(decisions)
    return decisions


def snapshot_warnings(decisions: list) -> list:
    """Data problems worth telling Marcus about, whether or not they changed a route."""
    def who(flag, only=None):
        return [d.company or d.name for d in decisions if flag in d.flags and (only is None or d.action in only)]

    out = []
    if who("no_fit"):
        out.append(f"No fit score for {', '.join(who('no_fit'))}: Cargo skips personal email domains and fit_scores "
                   f"only covers what Cargo enriched. They are ranked on product use, not treated as poor fit.")
    if who("stale_cache"):
        out.append(f"Cargo reused cached provider data over 30 days old for {', '.join(who('stale_cache'))}, "
                   f"so employee count, territory and fit may be out of date.")
    if who("inactive_owner"):
        out.append(f"{', '.join(who('inactive_owner'))} still belongs to a deactivated Salesforce user; "
                   f"it was routed by territory and the account needs reassigning.")
    if who("hs_link_missing"):
        out.append(f"HubSpot is missing its Salesforce link for {', '.join(who('hs_link_missing'))}; "
                   f"found by matching the account's website.")
    if who("optout_disagree"):
        out.append(f"HubSpot and Salesforce disagree on email opt-out for {', '.join(who('optout_disagree'))}; "
                   f"treated as opted out. One of the two syncs is stale.")
    if who("recent_outbound"):
        out.append(f"{', '.join(who('recent_outbound'))} was in an outbound campaign in the last 30 days; "
                   f"check before enrolling.")
    return out
