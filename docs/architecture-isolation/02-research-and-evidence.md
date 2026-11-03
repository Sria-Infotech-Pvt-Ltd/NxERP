# 02 Research and evidence

Retrieval date for every web source: **2026-11-03**. Frappe files were read at tag `v16.53.0` (our pin). Most were read through a page-summarising fetch tool, so they are "partly readable" EVIDENCE (summaries, not verbatim dumps) unless marked "read directly".
**The earlier "Database Isolation & Data Security" research report was not available in this environment.** Stage 3 was therefore limited to the gaps that change the decision; everything that rests on it is listed in section 4 as unsubstantiated.

## 1. Hypotheses: verdicts

| H | Verdict | Disproved by | Evidence | Tag |
| --- | --- | --- | --- | --- |
| **H1** The DB boundary in Frappe is the site; all apps on a site share its DB and user | **CONFIRMED** (code), **UNVERIFIED** (runtime) | A second site or a per-app DB user in our deployment; or Frappe creating extra DBs on `install-app` | `frappe/database/db_manager.py`: `GRANT {ALL PRIVILEGES\|explicit list} ON \`{target}\`.* TO '{user}'@'{host}'` and `CREATE USER IF NOT EXISTS`; `frappe/database/mariadb/setup_db.py`: `create_user`, `create_database(db_name)`, `grant_all_privileges(db_name, db_user)` (both read directly 2026-11-03). `installer.py` generates `db_name = _<hash>` and `db_user` defaults to `db_name` (agent-read). Repo: one `new-site`, six apps, no `--db-*` flags (`deploy/bootstrap/bootstrap.sh:132-140`). | EVIDENCE + FACT |
| **H2** Per-app sites give per-app DBs cheaply, but share code, workers, Redis, filesystem | **CONFIRMED, and stronger than expected** | Finding per-site Redis or per-site workers in Frappe | `config.py`: `common_site_config.json` is merged under every site. `redis_wrapper.make_key` prefixes keys with `conf.db_name` on **one** Redis. `background_jobs.py`: queue names are `<bench_id>:<queue>`, the payload carries `site`, one worker pool serves all sites. `scheduler.py`: one scheduler process per bench (`<bench>/config/scheduler_process`). `sites/` and `apps/` are bench-level. (agent-read, summarised) | EVIDENCE |
| **H3** A hardened shared-infrastructure design (site per app, own runtime, Redis, secrets, default-deny network, DB tiers) is sufficient | **SUPPORTED, with one change**: the unit must be a **bench per app**, not only a site per app (H2) | A threat that needs hardware or hypervisor isolation (none identified, see 03) | H1, H2 above; AWS SaaS Lens bridge model; Kubernetes multi-tenancy page | JUDGMENT |
| **H4** Existing cross-app coupling is the hard part | **PARTLY FALSIFIED.** ERPNext coupling is **one opt-in feature** (D1 to D6 in 01). The hard parts are `telephony` (a required app) and **identity**. Better explanation: the shared Frappe-core tables and the single `User` table, not Helpdesk-to-ERPNext code. | Finding unguarded ERPNext reads in Helpdesk (none: 0 imports, 0 raw SQL on ERPNext tables) | `docs/architecture-isolation/01-problem-analysis.md` section 2 | FACT |
| **H5** Unified login across per-app sites needs federation; the access layer can stay | **CONFIRMED with caveats** | Social Login absent or unusable in v16.53.0 | v16.53.0 has Frappe-as-provider endpoints (`authorize`, `get_token`, `introspect_token`, `register_client`, `openid_profile` userinfo, `/.well-known/openid-configuration`), a `Social Login Key` with provider "Frappe"/"Custom"/"Keycloak", `LDAP Settings`, `System Settings.disable_user_pass_login` ("Make sure to configure a Social Login Key before disabling to prevent lockout", read directly). **Caveats:** no `jwks` function found in `oauth2.py`; no native SAML in v16.53.0 (PR 28577 closed unmerged 2025-08-01, moderate confidence); **role mapping from login claims was not found**, so grants must be provisioned (ASSUMPTION: confirm by reading `frappe/utils/oauth.py`). | EVIDENCE + ASSUMPTION |

## 2. Sources opened

| # | Source | What it says (summary) | Quality |
| --- | --- | --- | --- |
| S1 | `frappe/database/db_manager.py`, `mariadb/setup_db.py` @ v16.53.0 | Per-site user, database-level grant only, f-string SQL (no binding) | read directly, complete for the quoted functions |
| S2 | `frappe/installer.py`, `commands/site.py`, `config.py`, `__init__.py`, `utils/password.py` @ v16.53.0 | Per-site `site_config.json` with `db_name`, `db_password`, `db_user`, `encryption_key`; site config overrides common config; `connect()` uses `conf.db_user or db_name` | agent-read, summarised |
| S3 | `utils/redis_wrapper.py`, `background_jobs.py`, `scheduler.py` @ v16.53.0 | What sites on one bench share (H2) | agent-read, summarised |
| S4 | `integrations/oauth2.py`, `oauth2_logins.py`, `social_login_key.json`, `oauth_settings.json`, `auth.py`, `ldap_settings.py` @ v16.53.0 | Federation primitives (H5) | agent-read, summarised |
| S5 | `integrations/doctype/webhook/webhook.py` @ v16.53.0 | HMAC-SHA256 signature in `X-Frappe-Webhook-Signature` when `enable_security`; 3 attempts with backoff; failures logged to Webhook Request Log, not raised for doc events | read directly |
| S6 | `core/doctype/system_settings/system_settings.json` @ v16.53.0 | `disable_user_pass_login`, `enable_two_factor_auth`, `session_expiry`, `deny_multiple_sessions` exist | read directly |
| S7 | docs.frappe.io Virtual DocType page | Virtual DocTypes can serve external data over `/api/resource`, but the developer writes the fetching code | agent-read |
| S8 | docs.frappe.io multitenancy guide | Covers port/DNS multitenancy only; **no statement on DB per site or shared resources** | agent-read |
| S9 | docs.frappe.io Cloud "architecture and security" FAQ; frappe.io/cloud/security | Vendor docs/marketing. No per-site-DB statement found. The "isolation-mechanisms" page returned 404; a search snippet (unverified) says each site has its own DB and public benches share a container | marketing / snippet only |
| S10 | mariadb.com GRANT reference (docs URL; the old `/kb/en/grant/` returned only an index) | Privileges at global, database, table, column levels; `REQUIRE SSL/X509`; `MAX_USER_CONNECTIONS` and per-hour limits | agent-read; MariaDB 11.8 applicability assumed |
| S11 | AWS Well-Architected SaaS Lens, "Silo, pool and bridge" | Silo = dedicated resources (e.g. separate DB or stack); pool = shared; bridge = mixed per component by regulatory profile and noisy-neighbour traits. **It still assumes a shared identity and operations plane.** | read directly (AWS documentation) |
| S12 | kubernetes.io multi-tenancy | Namespaces give logical isolation; "hard" multi-tenancy needs data-plane isolation; extreme cases need dedicated clusters or hardware; cost must be weighed. Sandboxing sections were truncated and **not read** | partly read |

## 3. Pattern comparison (our scale: one organisation, 2 to 5 Frappe apps)

| Pattern | Real use (EVIDENCE) | What blocks cross-access | On app compromise | Still shared | Fit for Frappe, one organisation |
| --- | --- | --- | --- | --- | --- |
| P0 Pool: one site, one DB, roles only (**today**) | AWS "pool" definition (S11) | Frappe roles and the `nxerp` gate, in-process | Attacker with code execution holds the one DB user: **all apps' tables** | everything | Does not meet the requirement |
| P1 Site per app on one bench | Frappe default model: per-site DB and user (S1) | MariaDB grants (database-level) | DB: contained. Redis, workers, code, `sites/` secrets: **exposed** (S3) | bench, Redis, workers, volume | Necessary but not sufficient |
| P2 **Bench (stack) per app on a shared DB server, default-deny network** | AWS "bridge" (S11); Frappe Cloud private benches (S9, snippet only) | MariaDB grants plus separate containers, Redis, secrets, networks | DB: contained to that app's schema. Runtime: contained to that stack. Residual: DB server, host kernel, proxy | DB server, host, proxy, backup host | **Fits.** Cheap, uses only Frappe built-ins |
| P3 P2 plus **DB instance per sensitivity tier** | AWS "silo" for the regulated component (S11) | P2 plus instance-level separation and separate root credentials | Adds: DB-server-level bugs, runaway queries and root-credential exposure stay inside a tier | host, proxy | **Fits** for ERPNext and future HR/finance apps |
| P4 Dedicated host or cluster per app | K8s docs: only "in more extreme cases" (S12) | Hypervisor or hardware | Contained to the host | identity plane, operations | Justified only by triggers in 03 section 5; cost not justified today |
| P5 Shared DB with cross-DB grants, views, or shared tables for integration | not used here | n/a | Reintroduces the problem | tables | Rejected by the brief; no evidence it helps |

## 4. Claims NOT substantiated in this pass (do not rely on them)

- The prior research report's conclusions (not available). Atlassian and Salesforce pooled designs, Odoo/SAP multi-database models, Azure multitenant data models, Power Platform environments, microservices database-per-service failure histories: **not opened this session**.
- Kubernetes sandboxing and node-isolation limits (page truncated) and any container-escape statistics.
- Secret-management claims (rotation, dynamic credentials with Vault or a cloud secret manager): **not researched**. 06 chooses static per-site credentials with a rotation runbook for a stated reason (Frappe reads `db_password` from `site_config.json`, S2) but that is JUDGMENT.
- PostgreSQL role model (we are on MariaDB; irrelevant to the decision).
- Frappe Cloud's real isolation mechanism (marketing and a search snippet only).
- Whether Frappe sessions live in `redis_cache` (assumed; it matters for P1 residual risk). Settle with `grep -n "session" frappe/sessions.py` in the bench.
- Whether `frappe.utils.oauth` can map roles from claims (assumed not; see H5).
- `frappe.qb` cross-database behaviour (not inspected; only matters if a grant exists, which the design forbids).
