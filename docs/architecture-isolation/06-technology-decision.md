# 06 Technology decision

Rule (CLAUDE.md, brief section 7): prefer existing Frappe mechanisms; add a technology only with a stated necessity, role, operating cost and alternatives. Frappe-side facts are from 02 (v16.53.0).

## 1. Use as-is (no new technology)

| Need | Mechanism | Verified against v16.53.0 | Notes |
| --- | --- | --- | --- |
| Database per app | `bench new-site` (per-site user, database-level grant) | EVIDENCE (02 S1) | add `--db-user`/`--mariadb-user-host-login-scope` host scoping |
| SSO between sites | Frappe as OAuth2 provider on `id`; `Social Login Key` provider "Frappe" on app sites; `disable_user_pass_login` | EVIDENCE (S4, S6); no JWKS, no native SAML | Userinfo flow only; run an end-to-end spike before committing (open question) |
| Service-to-service auth | Frappe REST token (`Authorization: token key:secret`) for a service user with a read-only role | EVIDENCE (S4, `auth.py`) | one service user per consumer |
| Event delivery | Frappe `Webhook` with `enable_security` (HMAC-SHA256 header), 3 attempts, request log | EVIDENCE (S5) | not guaranteed delivery: add a nightly pull |
| Grant provisioning | whitelisted method on app sites called with a scoped token; outbox DocType on `id` | design | built in `nxerp/federation/` |
| Network separation | Docker Compose networks (none exist today) | FACT that none exist | |
| DB account hardening | MariaDB `REQUIRE SSL`, host-scoped accounts, `MAX_USER_CONNECTIONS` | EVIDENCE (S10), 11.8 applicability assumed | |

## 2. Add (with necessity)

| Technology | Role | Necessity | Operational cost | Alternatives considered |
| --- | --- | --- | --- | --- |
| Backup encryption (`age` or `gpg`) | Encrypt per-stack backups; keys held apart from backups | Backups contain `encryption_key` and all data (FACT: `backup.sh`); scripts currently do not encrypt | Key custody and a restore drill | Encrypted volume only (does not protect copied backups); cloud KMS (needs a cloud decision) |
| Secret store for the compose phase: files in `0600` per-stack env files, mounted as Docker secrets or env, never in the image | Per-stack DB passwords, Redis passwords, bridge tokens | Per-stack secrets are required by the design | Rotation runbook | Vault / cloud secrets manager: **not adopted now**, because Frappe reads a static `db_password` from `site_config.json` (02 S2); dynamic credentials would need a restart per rotation and a sidecar. Reconsider when there are more than about 5 stacks or a compliance mandate (JUDGMENT; secret-manager research not done, 02 section 4) |

## 3. Not adopted, with reason

| Technology | Reason | Revisit when |
| --- | --- | --- |
| Kubernetes | The K8s page itself says stronger isolation costs more to run (02 S12); a single organisation with 3 stacks does not need orchestration | more than one host, or autoscaling need |
| Keycloak / external IdP | An extra service; `Social Login Key` already supports it, so the door stays open | enterprise SSO, SAML or SCIM requirement |
| ProxySQL / DB proxy | Not needed: grants plus network already scope access | per-query audit demand |
| Message broker (Kafka, RabbitMQ) | Two apps and a handful of events; webhooks plus pull suffice | more than about 5 consumers or ordering guarantees |
| Postgres | Pinned MariaDB 11.8 (ADR-002); no isolation benefit that changes the decision | n/a |
| Virtual DocTypes for cross-app data | Hand-written fetch code, no isolation gain over a read API (02 S7) | live cross-app joins |

## 4. Version pins

No change to `deploy/versions.env` or `deploy/apps.json` pins is required by the design, so no ADR-002 update is triggered. The new stacks reuse the same pinned images.
