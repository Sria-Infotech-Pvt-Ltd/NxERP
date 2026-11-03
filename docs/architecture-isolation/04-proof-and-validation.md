# 04 Proof and validation plan

**Nothing in this document has been run.** These are proposed tests, to be run on a staging copy or throwaway stacks, never on production. Every test has a pass criterion and a "what a failure means". Names use placeholders: `<site>`, `<db_erp>`, `<user_hd>`. Never paste credentials into evidence.

## 1. Test catalogue

| # | Test | How (proposed) | Pass | Run when |
| --- | --- | --- | --- | --- |
| V1 | **Negative DB test**: as app X's DB account, read and write app Y's tables | As the Helpdesk DB account: `SELECT 1 FROM \`<db_erp>\`.\`tabCustomer\` LIMIT 1;` and `INSERT`/`DELETE` variants; also `SHOW DATABASES;` and `SELECT * FROM mysql.user;` | Every statement fails with error 1044/1142/1045; `SHOW DATABASES` lists only `information_schema` and the app's own DB | CI on staging stack; release gate |
| V2 | **Grant audit** | `SHOW GRANTS FOR '<user>'@'<host>';` for every account; `SELECT user,host FROM mysql.user;`; `SELECT * FROM information_schema.schema_privileges;` | Each app account has exactly one `ON \`<own_db>\`.*` grant; no `*.*`, no wildcard host `%`, no `GRANT OPTION`, no shared account; root host-restricted | every deploy |
| V3 | **Host scope and TLS** | Connect as `<user_hd>` from the `erp` network; connect without TLS | Both refused (`--mariadb-user-host-login-scope`, `REQUIRE SSL`) | staging |
| V4 | **Network reachability matrix** | From each stack's backend container: `nc -zv <peer_db> 3306`, `<peer_redis> 6379`, `<peer_backend> 8000` and the other peer ports | Only the `net-api` HTTPS path to a peer backend answers; no peer DB, Redis, websocket or worker port reachable; edge is the only published port (`docker compose port` / `ss -ltn` on host) | staging |
| V5 | **Secret exposure scan** | `gitleaks` (already in `ci.yml`); `docker inspect` env of each container; list files on each `sites/` volume | No DB root password in any long-running container env; no volume mounted in two stacks; `site_config.json` of stack A not readable from stack B | every deploy |
| V6 | **Redis isolation** | From stack A: `redis-cli -h <redis_b> ping` | Fails (separate network); and each stack's Redis has `requirepass` | staging |
| V7 | **Backup/restore drill per app** | Restore each app's latest encrypted backup into a throwaway stack; run smoke and row-count checks (07) | Restore succeeds from the backup alone plus the stack's key; other apps unaffected; time recorded vs target | quarterly and before each cutover |
| V8 | **Identity federation tests** | (a) Login at `id`, open `hd` and `erp`: no second prompt. (b) Direct password login at `hd`/`erp`: refused. (c) Revoke grant on `id`: user disabled on app within the reconcile bound; API calls with an existing session get 403 from the gate. (d) Tampered `redirect-to` and cross-origin redirect payloads (reuse the ~35 payloads in `tests/test_routing.py`). | all pass; (c) bound is a stated number (proposal: provisioning push under 60 s, reconcile under 24 h) | CI browser suite + staging |
| V9 | **Cross-app API contract tests** | Provider publishes `customer_context` schema `v1`; consumer pins it; tests: schema, auth (no token, wrong token, token of another service), rate limit, DTO contains no fields beyond the schema, write attempts refused | all pass; a schema change without a version bump fails CI | CI in both repos |
| V10 | **Penetration test: portal-to-ERP path** | Scoped engagement (internal or external, owner approves): authenticated customer on `hd` tries to reach ERP data via Helpdesk APIs, SSRF from Helpdesk fetch features, file upload to code execution, session fixation across `id`/`hd`, webhook forgery to `hd` | No ERP data retrievable; compromise of `hd` stack yields only `db_hd` and the read-only bridge token | before go-live of the split |
| V11 | **Webhook integrity** | Send a Customer event without or with a bad `X-Frappe-Webhook-Signature` to `hd` | rejected (S5: HMAC-SHA256 is available when `enable_security` is on) | CI |
| V12 | **Tenancy of caches** | On a throwaway single-bench two-site setup, show keys of site A are readable by site B's Redis client; then show they are not under the per-stack design | demonstrates the H2 risk and its removal (turns an ASSUMPTION in 02 into a FACT) | once, during rehearsal |

## 2. Monitoring signals (ongoing)

| Signal | Source | Alert when |
| --- | --- | --- |
| Failed DB authentications per account | MariaDB error log / `audit` plugin (ASSUMPTION: available in 11.8 image) | any attempt from an unexpected host |
| New grants or accounts | scheduled V2 query diffed against a committed baseline | any difference |
| Provisioning queue age and reconcile diffs | `id` outbox + reconcile job | queue older than 5 min; any non-zero drift |
| Bridge API: calls per token, 401/403 rate, latency | `erp` access log, audit log of `nxerp.bridge` | spike, new caller IP, wrong-token use |
| Denials from the `nxerp` gate | existing `nxerp/audit.py` log | sustained increase per user |
| Backup age and last successful restore drill | backup job, drill log | backup older than policy; drill older than 90 days |
| Container egress and unexpected listening ports | host firewall / `ss` | any new listener |

## 3. Evidence rules for these tests

Quote the command and a redacted output in `evidence-log.md`; replace hostnames of real environments and every credential with `[REDACTED]`; use fake data such as `user@example.test`. A test that was not executed stays "UNVERIFIED" in every report.
