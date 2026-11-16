# Taking it to production

Two pages at most, with one diagram (Mermaid below, or an image in this folder). Write about this data and
what you found in it.

The setting: the router runs on every new signup. It writes the owner and fit score to Salesforce and enrolls
contacts in sequences. The tables live in Snowflake and are modelled in dbt; Fivetran loads HubSpot and
Salesforce; Cargo enriches signups and orchestrates the workflow; sequences go out through Apollo or Unify.

## Diagram

## Where each fix lives and how it's tested

For each data problem you found: the fix, where it lives, and how it's tested.

## How the system catches these problems before a rep sees them

A named check for each problem you found, and what happens when it fires.

## How you'd know routing stays right after launch

## Failures and retries

For example rate limits, partial writes, or the same signup arriving twice.

## What the router may read and write

Name at least one concrete control and why it fits this router (for example on Salesforce write access,
consent before a send, the service account, or an audit trail). No single design is required.

## Rules vs a model

Which steps stay deterministic and which, if any, go to a model at runtime (the router itself, not your
coding agent), with at least one trade-off. No single answer is required.

## What you'd leave out for now, and the biggest risk you're accepting
