# Data catalog

A snapshot of the GTM tables in the company's Snowflake warehouse. Everything is synthetic, and every domain
ends in `.example`: `gmail.example`, `outlook.example` and `yahoo.example` stand in for consumer email.

**Now is Wednesday 2026-04-15, 07:00 UTC** (`ctx.now`; `ctx.today` is the date). Use these, not the system
clock. All timestamps are UTC. "Last week's signups" are the rows in `product_signups`: 2026-04-08 to
2026-04-14.

## product_signups

One row per person who signed up. Key: `signup_id`. `org_id` -> product_orgs.

| column | meaning |
|---|---|
| signup_id | stable identifier |
| signed_up_at | when they signed up |
| email | the email they signed up with, as typed |
| full_name | as typed |
| org_id | the organization (workspace) they created at signup |

## product_orgs

One row per product organization. Key: `org_id`.

| column | meaning |
|---|---|
| org_id | stable identifier |
| org_name | as typed at signup |
| created_at | when the org was created |
| verified_domain | a domain the org proved it controls with a DNS record; blank if none |
| sso_connection | `none`, `draft` (started, not finished) or `active` (single sign-on is live) |
| api_requests_7d | API requests in the 7 days before now |

## hubspot_contacts

One row per HubSpot contact matching a signup's email. Key: `hs_contact_id`. `hs_company_id` ->
hubspot_companies.

| column | meaning |
|---|---|
| hs_contact_id | stable identifier |
| email | lower-cased by HubSpot |
| hs_company_id | the company HubSpot associated by email domain; blank if none |
| lifecycle_stage | HubSpot lifecycle stage |
| hs_email_optout | `true` if the contact unsubscribed from all email in HubSpot |
| hs_email_optout_at | when they unsubscribed |
| original_source | how the contact first entered HubSpot |
| created_at | when the contact was created |

## hubspot_companies

One row per HubSpot company. Key: `hs_company_id`.

| column | meaning |
|---|---|
| hs_company_id | stable identifier |
| name | company name in HubSpot |
| domain | company domain in HubSpot, as entered |
| salesforce_account_id | the Salesforce account HubSpot's Salesforce integration linked; blank if none |
| created_at | when the company was created in HubSpot |

## salesforce_accounts

One row per Salesforce account. Key: `account_id`. `owner_id` -> salesforce_users.

| column | meaning |
|---|---|
| account_id | stable identifier |
| name | account name |
| website | as entered by whoever created the account |
| type | `Customer`, `Prospect` or `Former Customer` |
| owner_id | the account owner |
| created_date | when the account was created |
| last_modified | when the account was last changed |

## salesforce_contacts

One row per Salesforce contact matching a signup's email. Key: `contact_id`. `account_id` ->
salesforce_accounts.

| column | meaning |
|---|---|
| contact_id | stable identifier |
| account_id | the contact's account |
| email | lower-cased |
| title | job title |
| has_opted_out_of_email | Salesforce's email opt-out flag |
| opted_out_at | when the flag was set |
| last_modified | when the contact was last changed |

## salesforce_users

One row per Salesforce user. Key: `user_id`.

| column | meaning |
|---|---|
| user_id | stable identifier |
| name | full name |
| role | job role |
| territory | sales territory (see territories); blank for managers |
| is_active | `false` once the user is deactivated |
| deactivated_on | date the user was deactivated |

## territories

RevOps' routing rules. An account that already exists in Salesforce keeps its owner. A new account goes to
the reps of the territory whose rule it matches, in rotation. `employees` and `hq_region` are the company's.

| column | meaning |
|---|---|
| territory | territory name |
| rule | which companies belong to it |
| reps | the territory's reps, separated by semicolons (blank: no rep) |

## cargo_enrichment

One row per Cargo enrichment run. Cargo runs on each new signup, looking up the signup's email domain
through a waterfall of data providers, and writes the result back. Key: `run_id`.

| column | meaning |
|---|---|
| run_id | stable identifier |
| signup_email | the signup's email, as typed |
| input_domain | the domain Cargo looked up |
| status | `enriched`, or `skipped` (Cargo doesn't enrich consumer email domains) |
| matched_domain | the domain of the company the provider returned |
| company_name | that company's name |
| employee_count | that company's employee count |
| hq_region | `NA` or `EU` |
| industry | that company's industry |
| match_confidence | the provider's confidence in the match, 0 to 1 |
| source | `live` (looked up now) or `cache` (a stored provider result, reused) |
| source_fetched_at | when the provider data was fetched |
| enriched_at | when the run finished |

## fit_scores

One row per company domain that Cargo enriched. Built nightly by dbt from cargo_enrichment's employee count
and industry. Key: `company_domain`.

| column | meaning |
|---|---|
| company_domain | cargo_enrichment.input_domain |
| fit_score | 0 to 100 |
| tier | `A` (75 and up), `B` (50 to 74) or `C` (below 50) |
| scored_at | when the score was computed |
| model_version | scoring model version |

## suppression_list

Addresses and domains the sequencing tool must never email, exported daily. Key: `value`.

| column | meaning |
|---|---|
| value | an email address or a domain |
| kind | `email` or `domain` |
| reason | why it was added |
| added_at | date it was added |

## campaign_touches

Marketing touches recorded for signups, from Salesforce campaigns and HubSpot.

| column | meaning |
|---|---|
| email | lower-cased |
| campaign | campaign name |
| recorded_in | `salesforce_campaign` or `hubspot_first_touch` |
| touched_at | when the touch happened |
