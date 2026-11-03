# 09 Final engineering decision

Status: **proposed**, awaiting owner approval. Written for the owner and engineering leads. Details and evidence: 01 to 08.

## Problem

FACT: NXERP runs ERPNext, Helpdesk, telephony, payments and the `nxerp` platform on **one Frappe site with one database and one database user** (`deploy/bootstrap/bootstrap.sh:132-140`; one `mariadb` service; no compose networks). Roles, the launcher and the `nxerp` gate stop *users*, not *code*: any app's backend, or an attacker who gets code execution in the internet-facing Helpdesk, holds a DB account that can read every app's tables. Nothing in the repo describes multi-site or per-app databases.

## Decision

JUDGMENT: **one stack per app, one Frappe site per stack, a dedicated identity site, default-deny networks, two DB sensitivity tiers.**

- `id` (platform only, login, grants, OAuth provider), `erp` (restricted DB instance), `hd` (Helpdesk plus telephony). Each has its own DB user, Redis, secrets, containers and network.
- Login stays one login: users sign in at `id`; app sites trust it through Frappe's `Social Login Key`; grants on `id` are **provisioned** to app sites; the existing `nxerp` gate keeps enforcing on each site unchanged.
- Apps exchange data only through versioned, read-only APIs and signed webhooks. No shared tables, views or cross-database grants.
- Helpdesk stops writing to ERPNext (owner decision Q4).

## Why it works

| Claim | Basis |
| --- | --- |
| A site's DB account can touch only its own database | EVIDENCE: Frappe grants `ALL PRIVILEGES ON \`<db>\`.*` only, per site (`db_manager.py`, read directly at v16.53.0) |
| A site per app is not enough | EVIDENCE: sites on one bench share Redis (keys prefixed by `db_name`), the worker pool, one scheduler process, `common_site_config.json` and the `sites/` credentials volume, hence a **bench per app** |
| Splitting Helpdesk from ERPNext is cheap in code | FACT: one opt-in sync feature (D1 to D6), no `erpnext` imports, no raw SQL on ERPNext tables |
| The hard part is identity and operations, not code | FACT: one `User` table, one set of backups and deploys; Helpdesk's real foreign dependencies are Frappe core tables and `telephony` |
| Federation primitives exist | EVIDENCE: OAuth2/OIDC-style provider, `Social Login Key` "Frappe", `disable_user_pass_login`, signed `Webhook`. Gaps: no JWKS found, no native SAML, **no role mapping found**, so grants are provisioned (ASSUMPTION to confirm by spike) |

## What it does not protect against

Host or container-runtime compromise; compromise of `id` (mitigated by holding no business data); misuse by a validly granted user; infrastructure admins holding DB roots or backups; a Frappe RCE (contained to one stack); resource exhaustion; backup theft until backups are encrypted.

## Conditions that would change the decision

Production already multi-site (Q1); a regulator or client requiring physical separation (dedicated hosts); enterprise SSO or SCIM (add an external IdP); more than about 5 stacks (revisit a secrets platform, orchestration); owner needs Helpdesk to keep writing ERPNext Customers (needs a write API).

## Next steps (awaiting approval)

1. Owner answers Q1 to Q8 or accepts the assumptions in `open-questions.md`.
2. Run the Stage 2 queries and the federation spike on a throwaway dev site (evidence-log section C); settle H5 role mapping.
3. Start S1 (harden the current site: secrets, encrypted backups, restore drill), which is safe and useful whatever else is decided.
4. Draft ADR-008 from 03 and 06; build the stack template (S2).
5. Do not schedule a production cutover before two clean rehearsals (07 section 4).

## Verified vs not

Verified here: repository topology, coupling inventory (static), Frappe v16.53.0 DB grant model, webhook signing and `disable_user_pass_login`. **Not verified:** anything needing a database or Docker (no dev site was available), every Frappe source claim marked "agent-read", all migration steps, all tests in 04, production site count.
