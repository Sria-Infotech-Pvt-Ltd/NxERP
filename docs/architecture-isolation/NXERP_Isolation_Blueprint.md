# NXERP application data isolation blueprint

Branch `docs/architecture-isolation`, written 2026-11-03 against commit `83b19b95b` (on `develop` at `84905cec5`). Documentation only: no production code changed, nothing pushed.
Pins in force: Frappe v16.53.0, ERPNext v16.52.1, MariaDB 11.8, Redis 8.6 (`deploy/versions.env`, `deploy/apps.json`).

> **How to read the tags.** **FACT** = verified in this repository or from Frappe source, with a path or command. **EVIDENCE** = an official source I opened, with its URL. **JUDGMENT** = my conclusion, with its reasoning. **UNRESOLVED** = not verified; the check is given. **NEW** = does not exist yet; named to follow the repository's conventions.
> Docker was not running on the machine used, so no dev site existed: every database-level check is **UNRESOLVED** and has its command in the appendix.

## Summary (read this first)

| Item | Content |
| --- | --- |
| Problem | **FACT**: all apps share one Frappe site, one database and one database account; roles stop users, not code. |
| Decision | **JUDGMENT**: one stack (own containers, Redis, secrets, network) and one Frappe site per app, plus an identity site that holds login and grants and no business data. ERPNext sits on its own database instance. |
| Why | **EVIDENCE**: Frappe gives each site its own DB user with grants on that database only. **EVIDENCE**: sites on one bench still share Redis, workers, scheduler and credential files, so a stack per app is needed, not just a site. |
| What stays | Frappe `/login`, the launcher, the router and the `nxerp` role gate keep working unchanged on each site. |
| What changes | Helpdesk stops writing into ERPNext and reads customer context over a versioned read-only API. Grants are provisioned from the identity site to the app sites. |
| How to deliver | Five phases (Part 3), each with a self-contained Claude Code prompt and a numbered checklist for the things only you can do. |

### Assumptions you can override

| ID | Assumption taken | Override if |
| --- | --- | --- |
| A1 | Production runs one site with all six apps, as staging-like does | production already has several sites |
| A2 | One organisation, one Docker host, a handful of apps | multi-client SaaS or several hosts |
| A3 | Helpdesk becomes read-only toward ERPNext (no more writes to Customer) | support needs the two-way sync |
| A4 | Customers (portal users) log in at the identity site too | you accept local Helpdesk customer accounts |
| A5 | Business roles (`Agent`, `Sales User`) stay managed inside each app; the identity site grants only app access | you want one place for all roles |
| A6 | A freeze window of up to 2 hours is acceptable for the Helpdesk cutover | shorter window needed |
| A7 | `telephony` is used only by Helpdesk, so it lives in the Helpdesk stack | other apps need it |

---

# PART 1. The problem

## 1.1 The problem, stated with what the code shows

NXERP puts several applications behind one login. After login, `/nxerp/go` and `/nxerp/apps` use role grants to decide which app a user may open. That part works and is out of scope.
The problem is behind it. The apps run in the **same Frappe process on the same site**, so they use **one database connection and one database account**. The access layer checks who the user is. It cannot restrict what the code can read, because every check (`has_permission`, `permission_query_conditions`, the launcher) is Python running inside the same process as the connection.
Consequence (**JUDGMENT**, resting on the FACTs in 1.2): an injection bug, a vulnerable dependency, or a badly written report or API in the internet-facing Helpdesk gives an attacker the one database account of the site. That account can read every app's tables, including ERPNext's accounting, employee and operational records. Hiding an icon, or the `nxerp` gate, does not change that, because a flaw that executes SQL or Python bypasses Frappe's permission checks.

Be precise about what is **not** wrong today (**FACT**): none of Helpdesk's raw SQL touches ERPNext tables. Helpdesk has 8 `frappe.db.sql` calls outside patches and tests, all on `tabHD Ticket` or `tabCommunication` or install-time indexes (for example `apps/helpdesk/helpdesk/helpdesk/doctype/hd_ticket/hd_ticket.py:1484`, `apps/helpdesk/helpdesk/helpdesk/report/ticket_summary/ticket_summary.py:343`). The risk is the **capability** of the shared account, not a known misuse.

## 1.2 How many sites, databases and database accounts

| Question | Answer | Tag | Evidence |
| --- | --- | --- | --- |
| Product sites per environment | **1**, hosting frappe, payments, erpnext, telephony, helpdesk, nxerp | **FACT** | `deploy/bootstrap/bootstrap.sh:132-140`; `deploy/docker/compose/staging-like/compose.yaml:69-93` |
| Other sites | `nxerp-e2e.localhost` (throwaway browser-test site, same bench and MariaDB); `helpdesk.localhost` (legacy Frappe 15 sandbox with its own MariaDB 10.8, not part of the NXERP stack) | **FACT** | `apps/nxerp_platform/browser-tests/site.sh`; `deploy/docker/helpdesk-local-dev/init.sh:32-39` |
| Database instances | **1** `mariadb` service per compose file | **FACT** | `deploy/docker/compose/dev/compose.yaml:7`; `deploy/docker/compose/staging-like/compose.yaml:25` |
| Application databases | **1** per site, created by `bench new-site` with no `--db-name`, `--db-password` or `--db-host` | **FACT** | `deploy/bootstrap/bootstrap.sh:134-135` |
| Application database accounts | **1** per site (generated by bench), shared by all six apps | **FACT** (topology), **EVIDENCE** (Frappe creates it with database-level `ALL PRIVILEGES`) | `frappe/database/db_manager.py` and `frappe/database/mariadb/setup_db.py` at v16.53.0, read directly 2026-11-03 (see Section 3) |
| Who holds the MariaDB root password | an env var `NXERP_DB_ROOT_PASSWORD`; only the one-shot `create-site` receives it in staging-like, but the dev `bench` container holds it permanently | **FACT** | `deploy/docker/compose/staging-like/compose.yaml:81`; `deploy/docker/compose/dev/compose.yaml:39` |
| Redis | 2 services (`redis-cache`, `redis-queue`); the socket.io Redis defaults to the queue URL | **FACT** | `deploy/docker/entrypoint.sh:14` |
| Workers and scheduler | 1 `queue-worker` (`short,default,long`), 1 `scheduler`, shared by all apps | **FACT** | `deploy/docker/compose/staging-like/compose.yaml:113-123` |
| Network boundaries | none: no `networks:` key in either compose file | **FACT** | `grep -rn "^\s*networks:" deploy/docker/compose` returns 0 |
| Backups | one site, whole site only; includes `encryption_key`; scripts do not encrypt | **FACT** | `deploy/scripts/backup.sh` header |
| Production site count | not described in the repo | **UNRESOLVED** | owner command in the appendix (U1) |

```mermaid
flowchart TD
  browser([Browser / customer / agent]) --> proxy[nginx proxy: pins one site]
  proxy --> backend[backend process: ERPNext + payments + Helpdesk + telephony + nxerp]
  backend --> acct[(ONE database account)]
  acct --> db[(ONE database: every app's tables)]
  backend --> redis[(shared redis cache + queue)]
  worker[ONE worker + scheduler] --> acct
  worker --> redis
  gate[nxerp gate and launcher: roles only, in-process] -. checks users, not code .-> backend
```

## 1.3 Concrete cross-app access today

| # | What | Where (path) | Type | Tag |
| --- | --- | --- | --- | --- |
| 1 | Helpdesk hooks fire on ERPNext's `Customer` (after_insert, on_update, before_rename, after_rename, on_trash) | `apps/helpdesk/helpdesk/hooks.py:82-88` to `apps/helpdesk/helpdesk/integrations/erpnext/customer.py:13-65` | code, data | **FACT** |
| 2 | Helpdesk hooks fire on **every** `User Permission` and `DocShare` and mirror rows between `HD Customer` and `Customer` | `hooks.py:89-100`; `apps/helpdesk/helpdesk/integrations/erpnext/user_permission.py`, `apps/helpdesk/helpdesk/integrations/erpnext/doc_share.py`, `apps/helpdesk/helpdesk/integrations/erpnext/mirror_sync.py:79-215` | permission | **FACT** |
| 3 | Helpdesk **creates and deletes ERPNext Customers** | `apps/helpdesk/helpdesk/helpdesk/doctype/hd_customer/hd_customer.py:376-434` | data | **FACT** (agent-read; `hd_customer.py:385` spot-checked) |
| 4 | Helpdesk writes a custom field onto ERPNext's schema (`Customer.hd_customer`) and sets it with `db.set_value` | `apps/helpdesk/helpdesk/integrations/erpnext/utils.py:25-61` | schema, data | **FACT** |
| 5 | Bulk sync reads `get_all("Customer")` and inserts both sides with `ignore_permissions` | `apps/helpdesk/helpdesk/integrations/erpnext/api.py:59` (`sync_all_customers`) | data | **FACT** |
| 6 | The feature switch is "is the app on this site": `"erpnext" in frappe.get_installed_apps()` | `apps/helpdesk/helpdesk/integrations/erpnext/utils.py:19-22` | configuration | **FACT** |
| 7 | Helpdesk's ticket timeline and list code read telephony's `TP Call Log`; `required_apps = ["telephony"]` | `apps/helpdesk/helpdesk/hooks.py:9`; `apps/helpdesk/helpdesk/api/doc.py`; `apps/helpdesk/helpdesk/helpdesk/doctype/hd_ticket/api.py` | data, code | **FACT** |
| 8 | Raw SQL and reports in Helpdesk (shared-table reads: `tabHD Ticket`, `tabCommunication`) | `hd_ticket.py:1484-1498`; reports under `apps/helpdesk/helpdesk/helpdesk/report/` | data | **FACT** |
| 9 | Both Helpdesk and the platform overwrite the same Single (`Portal Settings`) | `apps/helpdesk/helpdesk/setup/install.py:232-249`; `apps/nxerp_platform/nxerp/install.py:25-36` | configuration | **FACT** (agent-read) |
| 10 | The platform gate decides ownership by DocType to module to app **on the local site**; a DocType not on the site is treated as shared and ungated | `apps/nxerp_platform/nxerp/registry.py:132-144`; `apps/nxerp_platform/nxerp/enforcement.py:155-170` | permission | **FACT** (agent-read) |
| 11 | The grant-migration tool scans `DocPerm` of the owned apps in the one database | `apps/nxerp_platform/nxerp/migration.py:27-88` | permission | **FACT** (agent-read) |
| 12 | ADR-003 records the Helpdesk-to-ERPNext Customer bridge as an exception, and that role separation works only because role names are disjoint | `docs/adr/ADR-003-access-model.md:10,48` | permission | **FACT** (agent-read) |
| 13 | Backup, restore and rollback are all-or-nothing for the whole site | `deploy/scripts/backup.sh`, `restore.sh`, `rollback.sh` | operations | **FACT** |
| 14 | Anyone who can create a Query Report or Server Script with SQL on the site can read any table (Frappe feature; not tested here) | n/a | permission | **UNRESOLVED** (check: Frappe docs on Query Report; test on a dev site) |

## 1.4 Coupling table (app by app)

Row app depends on column app. `FW` = Frappe core tables every site has (User, Contact, Communication, File, Email Account, Comment, ToDo).

| from \ to | ERPNext | Helpdesk | telephony | FW tables | Notes |
| --- | --- | --- | --- | --- | --- |
| **Helpdesk** | 1 opt-in feature, about 20 touch points (rows 1-6 above) | n/a | 1 hard (required app) plus about 10 data and UI touch points (row 7) | very many (`User`, `Contact`, `Communication`, `File`, `Email Account`, `Assignment Rule`) | 0 imports of `erpnext` or `telephony` in Python (**FACT**: `grep -rnE "^\s*(import\|from)\s+(erpnext\|telephony)" apps/helpdesk/helpdesk` returns 0) |
| **nxerp** | none by name; indirect through `Module Def` and SQL on `tab<DocType>.module` | same | same | `User`, `Has Role`, `Role`, `Portal Settings`, `Navbar Settings` | `required_apps = []` (`apps/nxerp_platform/nxerp/hooks.py:18`) |
| **ERPNext** | n/a | not inspected (ERPNext is upstream, not in the repo) | not inspected | n/a | whether ERPNext reads Helpdesk data is **UNRESOLVED**, command U6 |

**JUDGMENT:** the code coupling to ERPNext is small and removable. The expensive dependencies are identity (one `User` table) and operations (one backup, one deploy, one set of credentials).

---

# PART 2. The analysis

## Section 1. Solution, step by step

| Step | In plain language | Gap from Part 1 it closes |
| --- | --- | --- |
| 1 | Measure first: run the database queries on a restored copy and write the real table-by-app and grant facts down. Harden what exists now: encrypt backups, take the DB root password out of long-running containers, do a restore drill. | Rows 13 and 14; **UNRESOLVED** facts; backups that leak `encryption_key` |
| 2 | Give every app its own **site** (its own database and database account). Frappe already limits each site's account to that site's database. | 1.2: one shared account |
| 3 | Give every app its own **stack**: containers, Redis, secrets volume, network. Put ERPNext's database on its own instance. | Sites on one bench share Redis, workers and credential files |
| 4 | Add an **identity site** that holds login and "who may open which app", and no business data. App sites trust it through Frappe's own OAuth login. Grants are pushed to the app sites. | The one-login promise, without one shared database |
| 5 | Replace Helpdesk's in-process hooks on Customer, User Permission and DocShare with a **read-only API and signed events**. Helpdesk stops writing into ERPNext. | Rows 1 to 6 |
| 6 | Move the data with a rehearsed, reversible cutover: clone the live site into the Helpdesk site, remove what is not Helpdesk, keep the original untouched until a decision point. | "Live clients: preserve existing data" |

Each step is its own phase in Part 3, except steps 2 and 3, which are Phase 2.

## Section 2. Chosen architecture

**Decision (JUDGMENT): a stack and a site per app, an identity site, two database tiers.** It follows what Frappe supports (multi-site, per-site database account, OAuth provider, Social Login Key, Webhook) and adds only Docker networks, MariaDB account hardening and backup encryption.

### 2.1 Components and what each owns

| Component | Contains | Owns (data) | Database | Tier |
| --- | --- | --- | --- | --- |
| `id` stack, site `id.<domain>` (NEW) | frappe + `nxerp` only | users, passwords, 2FA secrets, `NXERP Access: *` grants, customer logins (A4), OAuth clients | own DB and account | standard |
| `erp` stack, site `erp.<domain>` (NEW) | frappe, payments, erpnext, `nxerp` (gate and bridge only) | accounting, HR, operations, customer master | own DB and account | **restricted** (own MariaDB instance) |
| `hd` stack, site `hd.<domain>` (NEW) | frappe, telephony, helpdesk, `nxerp` (gate only) | tickets, agents, SLAs, knowledge base, HD Customer mirror | own DB and account | standard (shares an instance with `id`, separate account) |
| edge proxy (NEW) | nginx, host routing, TLS by the host | nothing | none | n/a |
| future app | one stack per app | its own data | its own DB and account | by promotion rule |

### 2.2 Boundary diagram

```mermaid
flowchart LR
  user([Browser]) --> edge[edge nginx: routes by host name, only published port]
  edge --> idb
  edge --> erpb
  edge --> hdb
  subgraph ID[stack id: network net-id]
    idb[backend + worker + scheduler: nxerp platform app]
    idr[(redis id)]
  end
  subgraph ERP[stack erp: network net-erp: RESTRICTED]
    erpb[backend + worker + scheduler: erpnext + payments + nxerp gate]
    erpr[(redis erp)]
  end
  subgraph HD[stack hd: network net-hd]
    hdb[backend + worker + scheduler: helpdesk + telephony + nxerp gate]
    hdr[(redis hd)]
  end
  subgraph DBS[MariaDB instance: standard, internal network]
    dbid[(db_id, account_id)]
    dbhd[(db_hd, account_hd)]
  end
  subgraph DBR[MariaDB instance: restricted, internal network]
    dberp[(db_erp, account_erp)]
  end
  idb --- dbid
  hdb --- dbhd
  erpb --- dberp
  idb -. grants: scoped token .-> hdb
  idb -. grants: scoped token .-> erpb
  hdb -. customer context: read-only token .-> erpb
  erpb -. customer events: signed webhook .-> hdb
```

Boundary rules, each testable (Section 3):

| Rule | Control |
| --- | --- |
| A stack reaches only its own database | each MariaDB instance sits on an `internal: true` Docker network that only its stacks join; the account is host-scoped (`--mariadb-user-host-login-scope`) |
| No long-running container holds a DB root credential | the root password exists only in a one-shot `create-site` run (today dev `compose.yaml:39` violates this) |
| Apps talk through two named channels only | an `nxerp-api` network carries backend-to-backend HTTP; no peer database, Redis, websocket or worker is reachable |
| Browsers reach only the edge | only the edge proxy publishes a port (today only `proxy`, `compose.yaml:132`, already true) |
| Secrets are per stack | each stack has its own `sites` volume and `common_site_config.json`; no volume is mounted in two stacks |

### 2.3 Data-flow diagram: a Helpdesk request that needs customer context

```mermaid
sequenceDiagram
  participant A as Agent browser
  participant H as hd backend
  participant C as hd redis cache
  participant E as erp backend
  A->>H: open ticket (session cookie after login at id)
  H->>H: nxerp gate: enabled user with Helpdesk grant, else 403
  H->>H: read HD Customer mirror from db_hd
  H->>C: context cached? (TTL 5 min)
  C-->>H: miss
  H->>E: GET customer_context (read-only token, nxerp-api network)
  E->>E: validate token, rate limit, audit log
  E-->>H: minimal DTO (version 1)
  H->>C: store
  H-->>A: ticket + customer context
  Note over H,E: if erp is down or the token is revoked, Helpdesk shows the mirror only
```

### 2.4 Failure-point diagram

```mermaid
flowchart TD
  F1[identity site down] --> X1[new logins fail; app sessions continue until expiry. Mitigate: session expiry policy, break-glass admin per app]
  F2[provisioning push fails] --> X2[user not created on the app: deny by default. Retry queue plus nightly reconcile]
  F3[erp stack down] --> X3[Helpdesk shows mirror data only. No ticket loss]
  F4[bridge token leaked] --> X4[read-only minimal DTO only. Rotate token, rate limit, audit]
  F5[DB root credential leaked] --> X5[scope is one instance: the reason erp has its own]
  F6[host or kernel compromise] --> X6[NOT PROTECTED: every stack on that host]
  F7[grants drift between id and apps] --> X7[nightly reconcile alerts and fixes toward id]
  F8[webhook lost after 3 tries] --> X8[Helpdesk nightly pull repairs the mirror]
```

### 2.5 How apps keep separate data and credentials, and exchange information

- **Data and credentials.** One database and one account per site (**EVIDENCE**: Frappe's `CREATE USER` and `GRANT ... ON <db>.*`). One Redis pair, one secrets volume and one `common_site_config.json` per stack. DB root exists once per instance and is held by the infrastructure owner role, not by any app container.
- **Exchange.** Only versioned APIs and signed events (**EVIDENCE**: Frappe `Webhook` signs the body with HMAC-SHA256 in `X-Frappe-Webhook-Signature` when `enable_security` is on, 3 attempts, failures logged; read directly 2026-11-03). Consumers pin `v1`; providers support the current and previous version. Credentials are per consumer, read-only, revocable. **Never** shared tables, views or cross-database grants.
- **Schema changes.** An app migrates only its own site. A change that breaks a contract fails the contract test (Phase 4) before release.

### 2.6 How a new app is added

1. Add the app to `deploy/apps.json` after its dependencies and before `nxerp` (existing rule: `docs/architecture/adding-an-app.md`).
2. Copy a stack environment file (Phase 2 template), set its site name, apps list and DB tier. No existing stack changes.
3. Add one `AppEntry` to `apps/nxerp_platform/nxerp/registry.py` with its `origin` (NEW field, Phase 3).
4. Create the site, grant via the identity site, add tests to `apps/nxerp_platform/nxerp/tests/test_access_matrix.py`.

### 2.7 How today's login and role-based app access keep working

| Today | After | Change |
| --- | --- | --- |
| Frappe `/login` (`apps/nxerp_platform/nxerp/www/login.py`) | the same page, served by `id` only | none |
| `/nxerp/go` router and `/nxerp/apps` launcher | run on `id`; tiles link to each app's origin | `routing.safe_target` gains an exact-match origin allowlist; `AppEntry.origin` (NEW) |
| Grant = role `NXERP Access: <App>` on the user (`access.py:70`) | same role on `id`; `set_app_access` also enqueues provisioning to the app site | small |
| Gate on every request (`enforcement.py`) | same code on each app site, against that site's own users and roles | none |
| App site login | `Social Login Key` of provider "Frappe" pointing to `id`; `System Settings.disable_user_pass_login = 1` (**EVIDENCE**: field exists, description warns to configure a Social Login Key first to avoid lockout) | configuration |

### 2.8 What this design does NOT protect against

| Not protected | Why | Residual control |
| --- | --- | --- |
| Host or container-runtime compromise (shared kernel, Docker socket) | all stacks run on one host by default | dedicated-host trigger; host hardening |
| Compromise of the identity site | it can grant access to every app | holds no business data; MFA for admins; grant audit |
| A validly granted user misusing the grant | authorisation is by role | Frappe permissions, audit, `nxerp` gate |
| An infrastructure admin holding DB roots or backups | roots exist | separate custodians; backup key held apart from backups |
| A Frappe RCE | Frappe code is in every stack, but each stack yields only its own account | pinned versions; upstream-security runbook |
| Resource exhaustion | no cgroup limits today | container limits; `MAX_USER_CONNECTIONS` |
| Backup theft | backups include `encryption_key` | encrypt at rest (Phase 1) |
| A stack on `nxerp-api` sending HTTP to another stack's backend | the network is a mesh of backends | tokens, rate limits, audit (no DB or Redis port is reachable) |

### 2.9 Rejected alternatives

| Alternative | Why rejected | What would change it |
| --- | --- | --- |
| Keep one site and harden only | cannot meet the goal: one account reaches all tables. Kept as Phase 1 because it is cheap and needed anyway | n/a |
| Sites per app on one bench | share Redis (keys prefixed by `db_name`), worker pool, scheduler process, `common_site_config.json`, `sites/` credentials | accepting that runtime exposure to save cost |
| Several DB accounts inside one site | Frappe's `connect()` uses one `db_user` per site connection | an upstream feature |
| Table prefixes or schemas inside one site's database, cross-database views, patching Frappe's DB layer, shared DB accounts | non-standard, and they keep or reintroduce the shared-credential exposure; excluded by your brief | none |
| ERPNext site doubles as identity provider | one fewer stack, but couples login availability and blast radius to finance | you accept that coupling |
| Dedicated host or cluster per app now | cost and operations not justified by the threat model on record | triggers: regulated data; client or regulator demands physical separation; separate admin team |
| Rewrite apps as services or Virtual DocTypes for cross-app data | large effort; Virtual DocTypes need hand-written fetch code | live cross-app joins required |
| External IdP (Keycloak) or SAML now | no native SAML in v16.53.0; extra service; Social Login Key already supports Keycloak later | enterprise SSO or SCIM requirement |

## Section 3. Proof

Rule applied: a vendor using a similar word is not proof. For each source I say what it supports for **our** case (Frappe sites on MariaDB, one organisation) and what it does not.

### 3.1 Sources opened (all retrieved 2026-11-03)

| # | Source | What it says | What it supports for us | Quality |
| --- | --- | --- | --- | --- |
| E1 | Frappe `frappe/database/db_manager.py` and `frappe/database/mariadb/setup_db.py` at v16.53.0 (raw.githubusercontent.com/frappe/frappe/v16.53.0/...) | `CREATE USER IF NOT EXISTS '{user}'@'{host}'`; `GRANT {ALL PRIVILEGES or a list} ON {target}.* TO ...`; setup runs `create_user`, `create_database(db_name)`, `grant_all_privileges(db_name, db_user)` | **The mechanism**: one account per site, database-level grant, no global privilege | read directly |
| E2 | Frappe `installer.py`, `config.py`, `__init__.py` at v16.53.0 | `db_name` generated per site; `site_config.json` holds `db_name`, `db_password`, `db_user`; site config overrides common config; `connect()` uses `conf.db_user or db_name` | one connection identity per site, so no per-app accounts inside a site | summarised by the fetch tool |
| E3 | Frappe `redis_wrapper.py`, `background_jobs.py`, `scheduler.py` at v16.53.0 | cache keys prefixed by `db_name` on one Redis; job payload carries `site`, queues keyed by bench; one scheduler process per bench | **what sites on one bench share**, hence a stack per app | summarised |
| E4 | Frappe `frappe/integrations/oauth2.py`, `oauth2_logins.py`, `social_login_key.json`, `system_settings.json`, `webhook.py` at v16.53.0 | provider endpoints (`authorize`, `get_token`, `openid_profile`, `/.well-known/openid-configuration`), Social Login Key provider "Frappe", `disable_user_pass_login`, signed webhooks with retries | **federation and event primitives exist in our pinned version**; no JWKS found, no native SAML (PR 28577 closed unmerged) | `system_settings.json` and `webhook.py` read directly, others summarised |
| E5 | AWS Well-Architected SaaS Lens, "Silo, pool, and bridge" (docs.aws.amazon.com/wellarchitected/latest/saas-lens/silo-pool-and-bridge-models.html) | silo = dedicated resources (for example a separate database or stack); pool = shared; bridge = mixed per component by regulatory profile and noisy-neighbour traits; silo still relies on shared identity and operations | **the tiering idea** (bridge), and that identity stays shared while data is siloed | read directly |
| E6 | Azure Architecture Center, "Storage and data in multitenant solutions" (learn.microsoft.com/en-us/azure/architecture/guide/multitenant/approaches/storage-data) | options from shared database to dedicated database per tenant; isolate when tenants need their own keys or individual backup and restore policies; antipattern: **table-based isolation inside one database**; keep the other components shared for density | supports separate databases for different backup and restore policies, and **rejects our excluded table-prefix idea** | read directly |
| E7 | microservices.io, "Database per service" (microservices.io/patterns/data/database-per-service.html) | private tables, schema or server per service; recommends barriers such as separate DB accounts and grants because developers bypass APIs; drawbacks: cross-service queries and transactions, operational complexity; remedies: API composition, CQRS views | supports "own data, access only through the owner's API" and predicts our hardest cost (cross-app reads, which we solve with a read API and a mirror) | read directly |
| E8 | kubernetes.io, "Multi-tenancy" (kubernetes.io/docs/concepts/security/multi-tenancy/) | namespaces are logical isolation; "hard" multi-tenancy needs data-plane isolation; extreme cases need dedicated clusters or hardware; weigh cost | why a shared host is a stated residual risk (section 2.8) | partly read (page truncated at 100000 characters; sandboxing sections unread) |
| E9 | Docker Compose file reference, networks (docs.docker.com/reference/compose-file/networks/) | `internal: true` creates an externally isolated network; services share a network only when both list it; example: `proxy` is isolated from `db` because they share no network | **the network control** for database and Redis isolation | read directly |
| E10 | MariaDB GRANT reference (mariadb.com/docs/server/reference/sql-statements/account-management-sql-statements/grant) | privileges at global, database, table, column level; `REQUIRE SSL`; `MAX_USER_CONNECTIONS` | account hardening available in MariaDB; 11.8 applicability assumed | summarised |
| E11 | Odoo deployment docs (odoo.com/documentation/18.0/administration/on_premise/deploy.html) | one Odoo server may serve several databases; `dbfilter` selects the database by host name and "is an important part of securing your deployment" | another ERP that runs several databases per server and routes by host name (our edge-by-host routing is the same idea); **the page states no isolation guarantee** (security sections truncated) | partly read |

### 3.2 What blocks cross-access, what stays shared, where evidence is thin

| Layer | What blocks cross-access | What stays shared | Evidence |
| --- | --- | --- | --- |
| Database | one account per site, database-level grant (E1); network on an internal Docker network (E9); optional host scope, TLS, connection limit (E10) | the DB server process if two stacks share an instance (standard tier) | E1, E9, E10 |
| Runtime | one stack per app: own containers, Redis, `sites/` volume | host kernel, Docker daemon, edge proxy | E3, E8 |
| Identity | OAuth login at one site, grants provisioned (E4, E5 "shared identity") | the identity site itself | E4, E5 |
| Cross-app data | versioned API plus signed events (E4, E7) | the contract | E4, E7 |

Thin or missing evidence (**UNRESOLVED**, do not rely on it): Frappe Cloud's real per-site isolation (marketing page and a search snippet only; the "isolation-mechanisms" page returned 404); Atlassian and Salesforce pooled designs and SAP multi-database models (not opened); documented failures of premature database splitting (not opened); container escape rates and sandboxing limits (Kubernetes page truncated); whether Frappe sessions live in Redis cache; whether Frappe login can map roles from claims; OIDC conformance (no `jwks` found); secrets-manager research (not done, so the design uses static per-stack credentials with a rotation runbook).

### 3.3 Tests you can run yourself to prove isolation

Run them on a **staging copy or throwaway stacks** after Phase 2, never on production. Replace placeholders; never paste secrets into a ticket. `bench --site <site> mariadb` opens a SQL client as that site's own account without printing the password (**UNRESOLVED**: needs the `mysql` client inside the image; if absent, use `docker compose exec` into the DB with a test account created for this purpose).

| # | What it proves | Command (run from the repository root unless stated) | Expected result |
| --- | --- | --- | --- |
| T1 | Helpdesk's DB account cannot read ERPNext's tables | `docker compose -p nxerp-hd exec backend bash -lc 'cd /home/frappe/frappe-bench && bench --site hd.<domain> mariadb -e "SELECT 1 FROM <erp_db_name>.tabCustomer LIMIT 1;"'` (find `<erp_db_name>` with T3 on the erp stack; it is not a secret) | `ERROR 1142` or `1044` (command denied), not a row |
| T2 | it cannot write there either | same, with `DELETE FROM <erp_db_name>.tabCustomer WHERE 1=0;` | `ERROR 1142`/`1044` |
| T3 | the account has exactly one database grant | `docker compose -p nxerp-hd exec backend bash -lc 'cd /home/frappe/frappe-bench && bench --site hd.<domain> mariadb -e "SHOW GRANTS FOR CURRENT_USER;"'` | one line `GRANT ALL PRIVILEGES ON <its own db>.* TO ...`; no `*.*`, no `GRANT OPTION`, host is not `%` |
| T4 | no long-running app container holds the DB root password | `for s in backend websocket queue-worker scheduler; do docker compose -p nxerp-hd exec -T $s bash -c 'printenv NXERP_DB_ROOT_PASSWORD \| wc -c'; done` | `0` for every service (prints a count, never the value) |
| T5 | the Helpdesk stack cannot reach the other stacks' databases or Redis | `docker compose -p nxerp-hd exec backend bash -c 'for h in mariadb-restricted redis-cache-erp; do timeout 3 bash -c "</dev/tcp/$h/3306" && echo "$h REACHABLE" \|\| echo "$h blocked"; done'` | `blocked` for both (name does not resolve or connection fails) |
| T6 | only the edge publishes a port | `docker ps --format '{{.Names}} {{.Ports}}' \| grep -- '0.0.0.0'` | only the edge container |
| T7 | a direct password login on an app site is refused | `curl -s -o /dev/null -w '%{http_code}\n' -c /tmp/j -d 'usr=<test-user>' -d 'pwd=<test-password>' https://hd.<domain>/api/method/login; grep -c sid /tmp/j` (**UNRESOLVED**: exact status code unknown) | no `sid` cookie issued |
| T8 | a grant revoked at `id` removes access on the app | revoke in the UI or with `set_app_access` (Phase 3), then request `https://hd.<domain>/helpdesk/home` with the user's old session | 403 or redirect to `/nxerp/no-access` within the reconcile bound |
| T9 | the bridge refuses callers without a valid token | `curl -s -o /dev/null -w '%{http_code}\n' "http://erp-backend:8000/api/method/nxerp.bridge.v1.customer_context?customer=TEST"` from inside the hd backend container, once with no token and once with the token of a different service user | `401`/`403` both times |
| T10 | a webhook with a bad signature is refused | `curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'X-Frappe-Webhook-Signature: bad' -d '{}' http://hd-backend:8000/api/method/helpdesk.integrations.erpnext.events.receive_customer_event` from inside the erp backend container | `401`/`403`; and nothing written |
| T11 | per-app backup and restore works alone | take a backup of one stack, restore it into a throwaway project (`deploy/scripts/restore.sh --yes <dir>` with `NXERP_COMPOSE_PROJECT=nxerp-scratch`), run `deploy/scripts/healthcheck.sh` | restore exits 0, health passes, other stacks untouched |
| T12 | no secrets in git or images | `gitleaks detect --source . --no-banner` and `docker history --no-trunc <image> \| grep -ci password` | zero findings, `0` |

## Section 4. Codebase impact

Paths were discovered in the repository. **JUDGMENT** on the amount of change; this refines the earlier `05-codebase-impact.md`: the deploy scripts are already parameterised per site and compose project, and one image can serve all three stacks at first.

### 4.1 Unchanged

| Item | Why it stays | Evidence |
| --- | --- | --- |
| `apps/nxerp_platform/nxerp/enforcement.py`, `access.py`, `guard.py` | role-based, in-process, per site: they run unchanged on each app site against that site's own users | **FACT** (agent-read): `access.py:29-70`, `guard.py:168-220` |
| `apps/nxerp_platform/nxerp/www/login.py` | Frappe's own `/login`, now served by `id` | `apps/nxerp_platform/nxerp/www/login.py:194,219` |
| `apps/helpdesk/helpdesk/auth.py` | local `auth_hook` only | `hooks.py:162` |
| `scripts/check_architecture.py` (apps never import each other) | still the right guard | ADR-005 |
| `deploy/scripts/migrate.sh`, `rollback.sh`, `deploy.sh`, `smoke.sh` | parameterised by `NXERP_SITE`, `NXERP_COMPOSE_FILE`, `NXERP_COMPOSE_PROJECT`, `NXERP_ENV_FILES` (`deploy/scripts/lib.sh` header): run once per stack | **FACT** |
| Image build (`deploy/docker/Dockerfile`, `install_apps.sh`) | one image can serve all three stacks: Frappe only loads an app's hooks on sites where it is installed (**UNRESOLVED**: confirm in Phase 2, test T-image). Per-stack images stay a later hardening, not a requirement | **JUDGMENT** |
| `deploy/versions.env`, `deploy/apps.json` pins | no new dependency, so no ADR-002 update | **FACT** |

### 4.2 Adapt

| Item | Change | Risk |
| --- | --- | --- |
| `apps/nxerp_platform/nxerp/registry.py:109-112` | an app is active when installed **or** when the site is the identity site; new `AppEntry.origin` | **High**: core gate predicate |
| `apps/nxerp_platform/nxerp/routing.py` (`safe_target`, lines 31-64) and `launcher.py:336-368` | exact-match allowlist of app origins; tiles link to origins | **High**: open-redirect defence |
| `apps/nxerp_platform/nxerp/api/access.py:53` (`set_app_access`) | enqueue provisioning after a grant change | Medium |
| `apps/nxerp_platform/nxerp/hooks.py:82-87` | add provisioning hook to the existing `User` events | Medium |
| `apps/nxerp_platform/nxerp/install.py`, `apps/nxerp_platform/nxerp/patches/create_access_roles.py` | roles per site: all on `id`, only the app's own on an app site; new roles `NXERP Provisioner`, `NXERP Bridge Reader` | Low |
| `apps/helpdesk/helpdesk/hooks.py:82-100`, `apps/helpdesk/helpdesk/integrations/erpnext/` (all files), `apps/helpdesk/helpdesk/helpdesk/doctype/hd_customer/hd_customer.py:376-434` | remove write paths (D2, D4, D5); consume events and the read API | **High**: behaviour change |
| `apps/helpdesk/helpdesk/integrations/erpnext/utils.py:19-22` (`should_sync`) | today false whenever ERPNext is not on the same site, so the sync would **silently stop** at cutover; replace with "bridge configured" | **High**: silent failure |
| `apps/helpdesk/hd-frontend/src/components/erpnext-integration/ERPNextIntegrationSettings.vue:166` | `installed = window.apps?.includes("erpnext")` is false on the Helpdesk site; switch to bridge status from `get_sync_info` | Medium |
| `deploy/docker/compose/staging-like/compose.yaml:83-93` (`create-site`) | installs every app in `sites/apps.txt`; needs a per-stack apps list and a host-scoped DB account | Medium |
| `deploy/scripts/healthcheck.sh:9` | default `NXERP_EXPECT_APPS` per stack | Low |
| `deploy/scripts/backup.sh`, `restore.sh` | optional encryption (`age`), per-stack key | Medium |
| `.github/workflows/deploy-staging.yml`, `deploy-production.yml`, `ci.yml` | deploy per stack; multi-origin test jobs (none has run on GitHub: **FACT**) | Medium |
| `apps/nxerp_platform/nxerp/tests/utils.py:89-90`, `test_access_matrix.py`, `test_erpnext_smoke.py`, `test_unified_experience.py`, `apps/nxerp_platform/browser-tests/site.sh` | single `NXERP_TEST_BASE` becomes several origins | Medium |
| `docs/adr/ADR-003-access-model.md`, `docs/architecture/overview.md:14`, `adding-an-app.md`, `docs/PROGRESS.md` | "one site" becomes "one identity, one stack per app" | Low |

### 4.3 Replace

| Item | Replaced by |
| --- | --- |
| Helpdesk `doc_events` on `Customer`, `User Permission`, `DocShare` (`hooks.py:82-100`) and `mirror_sync.py`, `user_permission.py`, `doc_share.py` | a signed-webhook receiver and a read-only pull client |
| The single `mariadb` service and shared `redis-*` services in `deploy/docker/compose/staging-like/compose.yaml` | per-stack Redis; two MariaDB instances (kept in place until cutover so rollback stays possible) |
| `docs/architecture/adding-an-app.md` steps | the stack-template procedure (section 2.6) |

### 4.4 New

| Item | Path (NEW, follows existing naming) |
| --- | --- |
| Isolated deploy files | `deploy/docker/compose/isolated/` (`db.compose.yaml`, `stack.compose.yaml`, `edge.compose.yaml`, `edge/nginx.conf.template`), `deploy/env/isolated/` (`db.env.example`, `id.env.example`, `erp.env.example`, `hd.env.example`), `deploy/scripts/stack.sh` |
| Federation (platform code) | `apps/nxerp_platform/nxerp/federation/` (`__init__.py`, `api.py`, `outbox.py`, `reconcile.py`) and DocTypes `NXERP Provisioning Outbox`, `NXERP Peer` under `apps/nxerp_platform/nxerp/nxerp_platform/doctype/` (module name `NXERP Platform` from `modules.txt`) |
| ERP bridge, provider side | `apps/nxerp_platform/nxerp/bridge/` (`__init__.py`, `v1.py`); no import of `erpnext` (same rule Helpdesk follows today) |
| Helpdesk consumer | `apps/helpdesk/helpdesk/integrations/erpnext/events.py`, `bridge_client.py` |
| Cutover tooling | `apps/nxerp_platform/nxerp/cutover.py` (bench-run functions), `deploy/scripts/cutover.sh` |
| Audit and tests | `scripts/isolation_audit.sh`, `apps/nxerp_platform/nxerp/tests/test_federation.py`, `test_bridge.py`, `test_cutover.py` |
| Docs | `docs/adr/ADR-008-application-isolation.md`, `docs/runbooks/isolation-cutover.md`, `docs/runbooks/isolation-rollback.md` |

## Section 5. Risks

| Risk | Likelihood and impact (**JUDGMENT**) | Mitigation |
| --- | --- | --- |
| Customer sync silently stops after the split (`should_sync` is same-site) | high, medium | Phase 4 replaces the predicate; a contract test fails if no event arrives |
| Open redirect through the new cross-origin allowlist | medium, high | exact-match origins from the registry only; keep the 35 hostile payloads in `test_routing.py`; add cross-origin cases; two reviewers (CODEOWNERS) |
| Lockout: app login disabled before `id` login works | medium, high | break-glass `Administrator` per app; follow `docs/runbooks/login-recovery.md`; never set `disable_user_pass_login` before T7 and a working SSO test |
| Provisioning drift (user can sign in at `id` but not exist on the app, or the reverse) | medium, medium | deny by default; outbox with retry; nightly reconcile; alert on non-zero drift |
| `uninstall-app erpnext` on the cloned Helpdesk site fails or leaves rows | medium, high | rehearse (Phase 5); fallback is a documented prune script |
| ERP personal data left in `hd` core tables (Contact, Communication, File) | medium, medium | classification decision (A-owner); prune script; reconciliation report |
| Real people emailed from a rehearsal clone | medium, high | neutralise the clone first (mute emails, disable scheduler, clear Email Account credentials) |
| Duplicate tickets from two mailbox pollers | medium, medium | one site polls at a time; duplicate check on `message_id` |
| Old bookmarks and emails point at `/helpdesk/...` on the old host | high, low | edge 301 to the `hd` origin |
| Sessions: users must sign in again at `id` after cutover | certain, low | announce; SSO afterwards |
| Helpdesk search index and scheduled jobs after restore | medium, low | `after_migrate` rebuilds the index (`hooks.py:25-28`); run the migration step; check SLA jobs |
| Shared host remains a single failure and compromise domain | certain, medium | stated in 2.8; dedicated-host trigger |
| Work needs production access only a human has | certain | USER-ACTION-REQUIRED steps in every phase |

## Section 6. Production data migration and rollback

**Approach (JUDGMENT): extract and load per app with a short freeze; no dual-run.** The only two-way write path between Helpdesk and ERPNext is the feature being removed; Frappe has no multi-master replication, so dual-run would need a hand-built two-way sync of tickets, emails and files.
**Which app moves first:** Helpdesk and identity are extracted from the existing site; the existing site keeps serving ERPNext (as the interim `erp` site, attached to the identity site) until M6, when its data is restored into the new `erp` stack on the restricted instance. ERPNext holds the larger and more sensitive data, so its site stays untouched until the new topology has proven itself.
**How Helpdesk is extracted:** restore a full backup of the live site into the new `hd` site, then run `bench --site hd.<domain> uninstall-app erpnext` (and `payments`) and prune orphaned core rows. Frappe has no per-app export, so this keeps record names, creation and modified stamps, Versions, comments, assignments, email threads (`Communication`), attachments (`File` rows plus the file tree) and `Dynamic Link` rows exactly (**UNRESOLVED** until rehearsed).
**How `id` is built:** a fresh site with `nxerp` only, then an identity-only copy of `User`, `Has Role`, `Role`, `Role Profile` and the user rows of `__Auth` (password hashes and 2FA secrets), so logins and 2FA keep working without a forced reset (**UNRESOLVED**: `__Auth` layout in v16.53.0 to confirm).
**Users on the app sites** keep their rows (ownership and audit links need them); the identity site is the source of truth for who is enabled.

| What to preserve | Mechanism | Check |
| --- | --- | --- |
| Records and identifiers | whole-backup restore | row count and `name` set equality per Helpdesk DocType, source vs `hd` |
| Relationships | same | every Link in Helpdesk DocTypes resolves in `hd` |
| History, comments, assignments, tags | same | counts per reference DocType in `Version`, `Comment`, `ToDo` |
| Email threads | `Communication` | counts for `reference_doctype = 'HD Ticket'`; `message_id` set equality; sample 20 threads |
| Attachments | `File` rows plus the file tree | SHA-256 manifest of referenced files equal on both sides |
| In-flight mail | polling on one side at a time; flush the outgoing queue before the freeze | zero duplicate tickets |
| Logins and 2FA | identity-only copy | a test user per role signs in; the 2FA user is prompted |
| SLA timers | `hourly_long` job only on `hd` after cutover | open-ticket SLA status equal within one cycle |
| ERP untouched | n/a | ERP counts for Customer, Sales Invoice, GL Entry unchanged |

| Step | Action | Rollback at this step |
| --- | --- | --- |
| M0 | harden the current site (Phase 1) | revert configuration |
| M1 | build empty stacks, run T1 to T6 (Phase 2) | discard the new stacks; the old stack never stopped |
| M2 | federation and bridge on staging with fake users (Phases 3 and 4) | discard |
| M3 | dress rehearsal on a restored, neutralised copy, twice clean (Phase 5) | discard |
| M4 | production window: freeze, backup RP0, restore into `hd` and `id`, prune, reconcile, **agent-only canary**, open to customers | below |
| M5 | after decision point D: remove Helpdesk and telephony from the `erp` site | forward-fix only |
| M6 | restore the `erp` data (after Helpdesk removal) into the new `erp` stack on the restricted instance, then flip the edge | restore point RP-erp; the old stack is kept stopped for 30 days |

**Rollback is real only because the original site is untouched until D.** Reverting code does not reverse database changes, so rollback means pointing users back at a database that was never modified, plus replaying writes made elsewhere.

| Phase | State | Action | What can be lost |
| --- | --- | --- | --- |
| before the canary opens | source untouched except maintenance mode | re-enable polling on the source, lift maintenance, point the edge back, discard `hd` and `id` | nothing |
| canary to D | customers and email write to `hd`; the source Helpdesk data is frozen at T0 | maintenance on `hd`; **delta export** (`modified > T0` for every Helpdesk DocType plus `Communication`, `File`, `Comment`, `ToDo` and new files) imported into the source; lift the source freeze; flip the edge | naming-series collisions (mitigation: reserve a series offset on `hd` at cutover); rehearsed |
| after D | Helpdesk removed from the `erp` site | **no rollback**; forward-fix on `hd`; a backup restore is disaster recovery only | every change after the backup |

D = the earlier of 7 days after opening to customers or the owner's sign-off after one full business cycle, always preceded by RP-final (full backups of `erp` and `hd`, restore drill passed). Restore points: RP0 (source at T0), RP1 (`hd` after prune), RP2 (daily on `hd`), RP-final (before M5), RP-erp (before M6). Divergent writes exist only between the canary and D; the delta tool (NEW `nxerp/cutover.py`) handles them and is a hard prerequisite of M4.

## Section 7. Unverified items, with the check

See the appendix at the end of the document: every item there has a command. The summary:

| Item | Why it matters |
| --- | --- |
| Production site count and layout (U1) | scope of Phase 5 |
| Tables by owning app, cross-app Link fields, grants of the live account (U2 to U5) | turns Part 1 from static analysis into measured facts |
| Whether ERPNext reads Helpdesk data (U6) | hidden coupling |
| Sessions in Redis cache; role mapping from login claims; `__Auth` layout (U7 to U9) | federation and migration design |
| `uninstall-app` on a restored copy; identity-only copy keeps logins (U10, U11) | migration feasibility |
| One image serving three stacks (U12) | whether Phase 2 needs a build change |

**Parallel work not analysed here.** When this document was finished, the shared working copy had been switched to the branch `feature/helpdesk-tasks-module` with someone else's staged changes (an `HD Task` module and HTTP clients to external HRMS and PBT services, for example `apps/helpdesk/helpdesk/integrations/external/hrms.py`; **FACT**: seen in the git index on 2026-11-03, read-only, not part of the analysed commit). Two consequences (**JUDGMENT**): the clients call the other systems over HTTP with an API key, which fits this design (API only, no shared tables) provided the key lives in the `hd` stack's secrets; and the new `HD Task` DocTypes add Helpdesk-owned tables that the Phase 5 clone must carry. Re-run Appendix U3 and U5 after that branch merges, and check that Phase 4's "Helpdesk only reads other systems" rule still holds for it.

---

# PART 3. Implementation phases

Five phases, in order. Each phase is independent enough to stop after: the old single-site stack keeps running untouched until the cutover in Phase 5, so every phase before it is reversible by switching the new things off.

| Phase | Delivers | Needs your hands for |
| --- | --- | --- |
| 1 | Decisions, measured facts, hardened backups | a restored production backup copy, key custody, schedules |
| 2 | Three empty stacks, two database tiers, network boundaries, edge routing | host, DNS, certificates, firewall, secrets |
| 3 | Identity site and login federation, grant provisioning | OAuth clients, service tokens, the lockout-safe switch |
| 4 | ERP bridge and Helpdesk decoupling | service tokens, webhooks, the owner decision on writes |
| 5 | Rehearsed migration, cutover, cleanup, restricted database tier | maintenance windows, cutover, decision point |

## How every Claude Code prompt below is built

Each prompt is a copy box. They all start with the same safety block (repeated inside each so any one works alone): new branch, no production, no secrets printed, no push or merge, do not wait for approval, and a `USER-ACTION-REQUIRED` section for anything a human must do.

## Glossary (terms you will meet in the steps)

| Term | Meaning |
| --- | --- |
| **Docker / container / image** | Docker runs programs in isolated boxes called containers. An image is the frozen recipe a container starts from. |
| **Docker Compose / project / service** | Compose starts several containers from one YAML file. A project is one running copy of that file (named with `-p`); a service is one container definition inside it. |
| **Volume** | Storage that survives when a container is deleted. `docker compose down -v` deletes volumes, and with them the data. |
| **Docker network, `internal`** | A private virtual network between containers. An `internal` network has no route to the outside world. Two containers talk only if they share a network. |
| **Frappe site / bench** | A site is one Frappe installation with its own database. A bench is the folder that holds Frappe's code and many sites. `bench` is the command-line tool. |
| **MariaDB, database, account, root** | MariaDB is the database server. A database holds tables. An account is a login with listed rights. Root is the all-powerful account; its password must never sit in an app container. |
| **Grant** | A right given to an account, for example "everything on database X and nothing else". `SHOW GRANTS` lists them. |
| **Redis** | A fast in-memory store Frappe uses for cache, background-job queues and live updates. |
| **Reverse proxy / edge** | A web server in front of the apps that receives all browser traffic and forwards it to the right app by host name. Here: nginx. |
| **DNS A record** | A public entry that maps a name such as `id.example.test` to your server's IP address. |
| **TLS certificate / HTTPS** | The file that lets browsers talk to your server encrypted. Let's Encrypt issues them free with the `certbot` tool. |
| **Environment file (`.env`)** | A text file of `NAME=value` lines holding passwords. Never commit it; set permission 600 (only you can read it). |
| **Secret** | Any password, key or token. Generate with `python3 -c 'import secrets; print(secrets.token_urlsafe(24))'`. |
| **age** | A small free tool that encrypts files with a public key; only the matching private key opens them. |
| **Backup, restore, restore drill** | A backup is a copy; a restore puts it back; a drill proves the restore works by doing it on a scratch copy. |
| **OAuth / SSO / Social Login Key** | OAuth lets one site vouch for a user to another. SSO means signing in once. In Frappe, a Social Login Key is the setting that tells a site to accept logins from another provider. |
| **API key and secret / token** | A pair that lets a program (not a person) call Frappe's API; sent as `Authorization: token key:secret`. |
| **Webhook / HMAC** | A webhook is a message one system posts to another when something changes. HMAC is a signature computed with a shared secret so the receiver can reject forgeries. |
| **Provisioning / reconcile** | Provisioning creates or disables a user on another site. Reconcile compares both sides and repairs differences. |
| **Maintenance mode** | A Frappe site setting that answers "under maintenance" instead of serving users. |
| **Freeze window, canary** | A freeze window is a short agreed period when nobody writes. A canary is a first small group (here: agents only) that uses the new system before everyone. |
| **Restore point (RP)** | A named, verified backup you can return to. |

## The safety block (inside every prompt)

```
SAFETY (applies to everything below)
- Work on a NEW git branch off the current branch (name given below). Never push, merge, force-push or rewrite history.
- Never connect to or change production, and never run `bench migrate`, `bench restore`, `bench backup` or schema changes against any shared or live database. Database work only on a throwaway dev site or a restored COPY that you state in writing before touching it.
- Never print, log or commit secrets (passwords, tokens, site_config.json values, encryption_key). Use [REDACTED]; report key NAMES and paths only.
- Use fake data such as user@example.test. Do not copy customer or employee personal data into files.
- Do not claim anything works unless you ran it and saw it work; quote the command and redacted output. Label statements FACT, EVIDENCE, JUDGMENT or UNRESOLVED.
- Do NOT stop to ask for approval. If a human must do something (servers, DNS, certificates, production backups, secret storage, maintenance windows), write it under a heading USER-ACTION-REQUIRED in the phase document, mark the dependent checks UNVERIFIED with the exact command, and continue.
- Follow CLAUDE.md: tabs in Python, ruff config in pyproject.toml, small commits "type: summary", every patch idempotent and listed in patches.txt, update docs/PROGRESS.md.
- Commit message trailer: Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>
```

---

## Phase 1: Decide, measure and harden the current site

### 1. Goal, completion criteria and risks

**Goal:** turn the unverified parts of Part 1 into measured facts, record the owner decisions, and remove the cheap exposures on the stack that exists today. No architecture change yet.

| Done when | Evidence |
| --- | --- |
| Decisions A1 to A7 are confirmed or changed in `docs/adr/ADR-008-application-isolation.md` (NEW) | ADR status changes from Proposed to Accepted by the owner |
| Appendix queries U1 to U5 have been run on a restored copy and the redacted output sits in `docs/architecture-isolation/measurements.md` (NEW) | table filled, no secrets |
| Backups are encrypted with `age`; a restore drill from an encrypted backup passed | drill log with timings |
| A nightly backup runs on the production host | `crontab -l` line and a first encrypted file |
| `scripts/isolation_audit.sh` (NEW) exists and its baseline output on today's single site is recorded | PASS/FAIL table |

**Risks:** a restored production copy puts personal data on a machine (encrypt the disk, delete afterwards); losing the `age` private key makes every backup unreadable (keep two offline copies); a backup taken at peak hours slows users (run off-peak).

### 2. Prompt to paste into Claude Code

```prompt
OBJECTIVE
Phase 1 of the NXERP application-data-isolation plan: harden today's single-site stack and prepare the measurement tooling. No architecture change. Branch name: phase-1/isolation-baseline (create it from the current branch).

SAFETY (applies to everything below)
- Work on a NEW git branch off the current branch (name given below). Never push, merge, force-push or rewrite history.
- Never connect to or change production, and never run `bench migrate`, `bench restore`, `bench backup` or schema changes against any shared or live database. Database work only on a throwaway dev site or a restored COPY that you state in writing before touching it.
- Never print, log or commit secrets (passwords, tokens, site_config.json values, encryption_key). Use [REDACTED]; report key NAMES and paths only.
- Use fake data such as user@example.test. Do not copy customer or employee personal data into files.
- Do not claim anything works unless you ran it and saw it work; quote the command and redacted output. Label statements FACT, EVIDENCE, JUDGMENT or UNRESOLVED.
- Do NOT stop to ask for approval. If a human must do something (servers, DNS, certificates, production backups, secret storage, maintenance windows), write it under a heading USER-ACTION-REQUIRED in the phase document, mark the dependent checks UNVERIFIED with the exact command, and continue.
- Follow CLAUDE.md: tabs in Python, ruff config in pyproject.toml, small commits "type: summary", every patch idempotent and listed in patches.txt, update docs/PROGRESS.md.
- Commit message trailer: Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>

READ FIRST (in this order)
1. CLAUDE.md and docs/PROGRESS.md
2. docs/architecture-isolation/NXERP_Isolation_Blueprint.md (Part 1, Section 6, Appendix U1-U14)
3. deploy/scripts/lib.sh, backup.sh, restore.sh, migrate.sh, healthcheck.sh; deploy/docker/compose/staging-like/compose.yaml; deploy/env/staging-like/.env.example, deploy/env/production/production.env.example; docs/runbooks/backup-restore.md
4. docs/adr/ADR-002-version-matrix.md and ADR-003-access-model.md (for ADR format)

DELIVERABLES (exact)
1. scripts/isolation_audit.sh (NEW): bash, `set -euo pipefail`, subcommands: `grants` (runs SHOW GRANTS FOR CURRENT_USER and `SELECT user,host FROM mysql.user` through `bench --site "$NXERP_SITE" mariadb` inside the bench service, flags any global privilege, wildcard host or GRANT OPTION), `root-env` (for each of backend websocket queue-worker scheduler prints PASS if NXERP_DB_ROOT_PASSWORD is absent from the container env, printing only a character count, never the value), `ports` (lists published ports, PASS only if exactly one service publishes), `all`. It must reuse deploy/scripts/lib.sh (NXERP_SITE, NXERP_COMPOSE_FILE, NXERP_COMPOSE_PROJECT, NXERP_ENV_FILES), print PASS/FAIL lines, never print secrets, exit non-zero on any FAIL.
2. deploy/scripts/backup.sh: when NXERP_BACKUP_AGE_RECIPIENT is set, after the existing verification create <dir>.tar.age with `tar -C <dir> -cf - . | age -r "$NXERP_BACKUP_AGE_RECIPIENT"`, write its sha256 next to it, and delete the plaintext directory only when NXERP_BACKUP_DELETE_PLAINTEXT=1. Document both variables in the script header. Behaviour without the variable must be unchanged.
3. deploy/scripts/restore.sh: accept a <dir>.tar.age; when given, require NXERP_BACKUP_AGE_IDENTITY (path to the private key file), decrypt into a mode-700 temp directory, verify SHA256SUMS, restore, and remove the temp directory in a trap. Behaviour for plain directories unchanged.
4. deploy/env/staging-like/.env.example and deploy/env/production/production.env.example: add the new variable NAMES as commented lines with explanations (no values).
5. deploy/docker/compose/staging-like/compose.yaml: add `security_opt: ["no-new-privileges:true"]` to the shared x-nxerp anchor only. Do not change anything else in this file.
6. docs/runbooks/backup-restore.md: add "Encrypted backups" (generate key with age-keygen, where the private key must live, how to restore) and "Restore drill" sections.
7. docs/architecture-isolation/measurements.md (NEW): a template with the Appendix queries U1-U5 as headed sections and empty result tables (columns: query, date, database touched, redacted output, interpretation). Leave results empty: a human fills them.
8. docs/adr/ADR-008-application-isolation.md (NEW): status Proposed; context, decision, consequences and alternatives taken from the blueprint Sections 1, 2 and 6; list assumptions A1-A7 as "owner to confirm".
9. docs/PROGRESS.md: short entry for this phase.

TESTS TO RUN
- `bash -n` on every changed or new shell script; `shellcheck` if installed.
- If Docker is available: run backup.sh with a throwaway age key against the DEV stack site (not production), confirm the .tar.age exists, run restore.sh from it into a scratch compose project (NXERP_COMPOSE_PROJECT=nxerp-scratch), run deploy/scripts/healthcheck.sh, then scripts/isolation_audit.sh all. Quote results.
- `docker compose -f deploy/docker/compose/staging-like/compose.yaml config -q` with dummy env values.
- python -I scripts/check_architecture.py
If Docker is not available, mark each of these UNVERIFIED with the exact command.

USER-ACTION-REQUIRED (write this section into docs/architecture-isolation/phase-1-user-actions.md)
List: installing age on the host, generating and storing the key pair, taking a production backup copy, building the scratch stack, filling measurements.md, scheduling the nightly backup, running the restore drill, confirming A1-A7. Refer to the blueprint Phase 1 section 3 for exact commands.

DO NOT WAIT FOR APPROVAL. Report: files changed, test output (redacted), what is UNVERIFIED and why.
```

### 3. What I must do myself

These steps use the existing stack in `deploy/docker/compose/staging-like/compose.yaml` (the "old stack"). Replace `<...>` placeholders. Run commands from the repository root unless stated.

#### Step 1.1 Check Docker works

Docker runs the stack. You need Docker Desktop (Windows or macOS) or Docker Engine (Linux), running.

```
docker version
docker compose version
```

**Expected:** both print a client and server version with no error. **Check:** `docker ps` prints a header line. **Undo:** nothing to undo.

#### Step 1.2 Install `age` and make the backup key pair

`age` encrypts a file so only the holder of the private key can open it.

```
# Linux (Debian/Ubuntu):   sudo apt install age
# macOS:                   brew install age
# Windows:                 winget search age   (install the entry from FiloSottile), or scoop install age
age --version
age-keygen -o nxerp-backup.key
```

**Expected:** `age-keygen` prints `Public key: age1...`. The file `nxerp-backup.key` holds the private key. **Check:** `age --version` prints a version. **Do now:** copy `nxerp-backup.key` to two offline places (an encrypted USB stick and a password manager attachment) and then delete it from the working folder. Write the `age1...` public key into your notes: this is `<age-public-key>`.
**Undo:** you cannot undo key loss. **Warning:** if every copy of the private key is lost, every backup encrypted with it is permanently unreadable.

#### Step 1.3 Take a production backup copy (read-only on the data, but it loads the server)

A backup is a copy of the database and files. Run it off-peak. This is the only step that touches the production host, and it only reads data.

```
# on the production host, in the deployment directory (for example /opt/nxerp)
NXERP_ENV_FILES=.env NXERP_BACKUP_DIR=/var/backups/nxerp deploy/scripts/backup.sh
```

**Expected:** the last line printed is a directory such as `/var/backups/nxerp/<UTC stamp>-<site>`. **Check:** the directory holds `*-database.sql.gz`, file archives, `SHA256SUMS`, `MANIFEST`. After Phase 1's code is merged you can instead set `NXERP_BACKUP_AGE_RECIPIENT=<age-public-key>` to get an encrypted `.tar.age`.
Copy it to the scratch machine encrypted in transit: `scp -r <user>@<prod-host>:/var/backups/nxerp/<dir> ./scratch-backup/`.
**Undo:** delete the backup directory when finished (`rm -rf`). It contains personal data and `encryption_key`; keep it only on an encrypted disk.

#### Step 1.4 Build a scratch copy of the old stack

This is a separate, disposable copy of the stack (project name `nxerp-scratch`) on your scratch machine, with its own database. It never talks to production.

```
cp deploy/env/staging-like/.env.example deploy/env/staging-like/.env
# edit .env: set NXERP_IMAGE_TAG to the tag you run in production, NXERP_SITE=<production site name>,
# and generate NXERP_DB_ROOT_PASSWORD and NXERP_ADMIN_PASSWORD with:
python3 -c 'import secrets; print(secrets.token_urlsafe(24))'
chmod 600 deploy/env/staging-like/.env

export NXERP_COMPOSE_PROJECT=nxerp-scratch NXERP_ENV_FILES=deploy/env/staging-like/.env NXERP_HTTP_PORT=18080
docker compose -p nxerp-scratch --env-file deploy/env/staging-like/.env -f deploy/docker/compose/staging-like/compose.yaml up -d mariadb redis-cache redis-queue configurator
docker compose -p nxerp-scratch --env-file deploy/env/staging-like/.env -f deploy/docker/compose/staging-like/compose.yaml --profile init run --rm create-site
docker compose -p nxerp-scratch --env-file deploy/env/staging-like/.env -f deploy/docker/compose/staging-like/compose.yaml up -d
```

**Expected:** `create-site` ends without error; `docker compose -p nxerp-scratch ps` shows the services running. **Check:** `curl -s http://localhost:18080/api/method/ping` prints `{"message":"pong"}`. **Undo:** `docker compose -p nxerp-scratch down -v` (this deletes the scratch data, which is the point).

#### Step 1.5 Restore the production copy into the scratch stack

```
NXERP_SITE=<production site name> NXERP_COMPOSE_PROJECT=nxerp-scratch NXERP_ENV_FILES=deploy/env/staging-like/.env \
  deploy/scripts/restore.sh --yes ./scratch-backup/<dir>
```

**Expected:** the script verifies checksums, takes a safety backup, restores, and runs a health check. **Check:** it exits 0. If encrypted passwords do not decrypt afterwards, copy the backup's `encryption_key` into the scratch site (this puts a secret in the container's process list on a scratch machine only):

```
docker compose -p nxerp-scratch --env-file deploy/env/staging-like/.env -f deploy/docker/compose/staging-like/compose.yaml \
  cp ./scratch-backup/<dir>/<stamp>-<site>-site_config_backup.json backend:/tmp/site_config_backup.json
docker compose -p nxerp-scratch --env-file deploy/env/staging-like/.env -f deploy/docker/compose/staging-like/compose.yaml \
  exec -T backend bash -lc 'cd /home/frappe/frappe-bench && key=$(python3 -c "import json;print(json.load(open(\"/tmp/site_config_backup.json\"))[\"encryption_key\"])") && bench --site <production site name> set-config encryption_key "$key" && rm /tmp/site_config_backup.json'
```

**Undo:** `docker compose -p nxerp-scratch down -v` and re-run Step 1.4.

#### Step 1.6 Neutralise the scratch copy so it cannot contact real people

A restored copy still holds real email settings and webhooks. Without this step it could email customers or call external systems.

```
S="docker compose -p nxerp-scratch --env-file deploy/env/staging-like/.env -f deploy/docker/compose/staging-like/compose.yaml exec -T backend bash -lc"
$S 'cd /home/frappe/frappe-bench && bench --site <site> set-config mute_emails 1 && bench --site <site> disable-scheduler'
$S 'cd /home/frappe/frappe-bench && bench --site <site> mariadb' <<'SQL'
UPDATE `tabEmail Account` SET enable_incoming=0, enable_outgoing=0;
UPDATE tabWebhook SET enabled=0;
SELECT COUNT(*) AS active_email_accounts FROM `tabEmail Account` WHERE enable_incoming=1 OR enable_outgoing=1;
SQL
```

**Expected:** the last query prints `0`. **Check:** same. **Undo:** discard the scratch copy; never re-enable on it. (**UNRESOLVED:** `bench ... mariadb` needs the MariaDB client in the image; if the command fails, run the SQL with `docker compose -p nxerp-scratch exec -T mariadb mariadb -uroot` using `MYSQL_PWD` set from your env file.)

#### Step 1.7 Run the measurement queries (Appendix U2 to U5) and record them

Run each query in the appendix against the scratch copy and paste the redacted output into `docs/architecture-isolation/measurements.md`. State at the top: "Database touched: scratch copy of production backup `<stamp>`, project `nxerp-scratch`". Replace real names with placeholders, for example `[Customer Name]`.
**Expected:** a table of DocTypes per app, cross-app Link counts, the single per-site account with one `ALL PRIVILEGES` grant on its own database. **Check:** the grant line has no `*.*`, no `GRANT OPTION`, and a host that is not `%` (if it is `%`, write that down: it is a finding). **Undo:** nothing changes in the database.

#### Step 1.8 Record the baseline isolation result

```
NXERP_SITE=<site> NXERP_COMPOSE_PROJECT=nxerp-scratch NXERP_ENV_FILES=deploy/env/staging-like/.env scripts/isolation_audit.sh all
```

**Expected:** `grants` shows one account for all six apps (the problem, measured); `root-env` PASS; `ports` PASS (only the proxy publishes). **Check:** save the output in `measurements.md`. **Undo:** none.

#### Step 1.9 Schedule the nightly encrypted backup on the production host

```
crontab -e
# add one line (the host's own scheduler; 02:15 every night):
15 2 * * * cd /opt/nxerp && NXERP_ENV_FILES=.env NXERP_BACKUP_DIR=/var/backups/nxerp NXERP_BACKUP_AGE_RECIPIENT=<age-public-key> NXERP_BACKUP_DELETE_PLAINTEXT=1 NXERP_BACKUP_KEEP_DAYS=30 deploy/scripts/backup.sh >> /var/log/nxerp-backup.log 2>&1
```

**Expected:** tomorrow `/var/backups/nxerp` holds a `.tar.age` and no plaintext directory. **Check:** `ls -l /var/backups/nxerp` and `tail /var/log/nxerp-backup.log`. Copy backups off the host (set `NXERP_BACKUP_UPLOAD_CMD`, for example an `rclone` wrapper; the choice of storage is yours). **Undo:** `crontab -e` and delete the line.

#### Step 1.10 Run a restore drill from an encrypted backup

```
NXERP_BACKUP_AGE_IDENTITY=./nxerp-backup.key NXERP_SITE=<site> NXERP_COMPOSE_PROJECT=nxerp-scratch \
  NXERP_ENV_FILES=deploy/env/staging-like/.env deploy/scripts/restore.sh --yes ./scratch-backup/<dir>.tar.age
deploy/scripts/healthcheck.sh
```

**Expected:** restore exit 0 and health pass. Write down how long it took: that is your real recovery time. **Undo:** `docker compose -p nxerp-scratch down -v`.

#### Step 1.11 Confirm the decisions

Open `docs/adr/ADR-008-application-isolation.md`, and for each of A1 to A7 write "confirmed" or your change. Answer open questions on hosting and data classification in the same file. **Check:** status set to Accepted by you. **Undo:** edit the ADR.

### 4. Files changed

| Path | What changes | Why |
| --- | --- | --- |
| `deploy/scripts/backup.sh` | optional `age` encryption (`NXERP_BACKUP_AGE_RECIPIENT`, `NXERP_BACKUP_DELETE_PLAINTEXT`) | backups hold personal data and `encryption_key` and are unencrypted today |
| `deploy/scripts/restore.sh` | accepts `.tar.age` with `NXERP_BACKUP_AGE_IDENTITY` | restore must work from encrypted backups |
| `deploy/docker/compose/staging-like/compose.yaml` | `security_opt: no-new-privileges` on the shared anchor | cheap container hardening |
| `deploy/env/staging-like/.env.example`, `deploy/env/production/production.env.example` | new variable names, commented | documentation of the new options |
| `docs/runbooks/backup-restore.md` | encrypted backups and restore drill sections | the runbook says no drill has been done |
| `docs/PROGRESS.md` | phase entry | repository rule |

### 5. Files added

| Path | Purpose |
| --- | --- |
| `scripts/isolation_audit.sh` | repeatable grant, root-credential and port checks (NEW) |
| `docs/architecture-isolation/measurements.md` | where you record the measured facts (NEW) |
| `docs/architecture-isolation/phase-1-user-actions.md` | the human checklist (NEW) |
| `docs/adr/ADR-008-application-isolation.md` | the decision record (NEW) |

### 6. Endpoints modified

None.

### 7. Endpoints created

None.

### 8. Config and infrastructure, verification, rollback

**Config and infrastructure:** new env variable names `NXERP_BACKUP_AGE_RECIPIENT`, `NXERP_BACKUP_AGE_IDENTITY`, `NXERP_BACKUP_DELETE_PLAINTEXT`; a cron entry on the production host; an `age` key pair held offline; a scratch Docker project `nxerp-scratch`.
**How to verify the phase worked:** `bash -n` and `shellcheck` clean; an encrypted backup exists and a restore drill from it passed; `measurements.md` has real outputs; `scripts/isolation_audit.sh all` output recorded; ADR-008 Accepted.
**How to roll back:** revert the commits (code only); remove the cron line; plaintext backups continue to work because the new variables are optional. Reverting code does not reverse database changes; this phase makes none.

---

## Phase 2: Stack template, database tiers and network boundaries

### 1. Goal, completion criteria and risks

**Goal:** stand up three **empty** stacks (`id`, `erp`, `hd`), two MariaDB instances (standard and restricted) and one edge proxy, so the isolation controls can be tested before any data moves. The old stack keeps running untouched.

| Done when | Evidence |
| --- | --- |
| Each stack has its own site, database, database account, Redis and secrets volume | `deploy/scripts/stack.sh <stack> bench list-apps` per stack; `docker volume ls` shows one `sites` volume per project |
| `erp` is on the restricted instance; `id` and `hd` share the standard instance with separate accounts | `docker ps` shows two MariaDB containers; Appendix U4 per stack |
| Tests T1 to T6 pass | `measurements.md` section "Phase 2 tests" with outputs |
| `https://id.<domain>`, `erp.<domain>`, `hd.<domain>` each answer `ping` | `curl` outputs |
| The old stack is unchanged and healthy | `deploy/scripts/healthcheck.sh` against it |

**Risks:** Docker adds each service name as an alias on every network it joins, so identical names (`backend`) on a shared network collide: the stack file must give unique aliases (the prompt says how). One image serving three stacks is assumed (Appendix U12): if Frappe loads an app's hooks on a site that does not have it installed, a build change is needed. A host-scoped database account depends on the Docker subnet you choose.

### 2. Prompt to paste into Claude Code

```prompt
OBJECTIVE
Phase 2 of the NXERP isolation plan: build the isolated deployment files (empty stacks, two MariaDB tiers, networks, edge proxy). Do not touch the existing staging-like stack or anything in apps/. Branch: phase-2/isolated-stacks (from the branch that contains Phase 1, or the current branch).

SAFETY (applies to everything below)
- Work on a NEW git branch off the current branch (name given below). Never push, merge, force-push or rewrite history.
- Never connect to or change production, and never run `bench migrate`, `bench restore`, `bench backup` or schema changes against any shared or live database. Database work only on a throwaway dev site or a restored COPY that you state in writing before touching it.
- Never print, log or commit secrets (passwords, tokens, site_config.json values, encryption_key). Use [REDACTED]; report key NAMES and paths only.
- Use fake data such as user@example.test. Do not copy customer or employee personal data into files.
- Do not claim anything works unless you ran it and saw it work; quote the command and redacted output. Label statements FACT, EVIDENCE, JUDGMENT or UNRESOLVED.
- Do NOT stop to ask for approval. If a human must do something (servers, DNS, certificates, production backups, secret storage, maintenance windows), write it under a heading USER-ACTION-REQUIRED in the phase document, mark the dependent checks UNVERIFIED with the exact command, and continue.
- Follow CLAUDE.md: tabs in Python, ruff config in pyproject.toml, small commits "type: summary", every patch idempotent and listed in patches.txt, update docs/PROGRESS.md.
- Commit message trailer: Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>

READ FIRST
1. CLAUDE.md, docs/PROGRESS.md, docs/architecture-isolation/NXERP_Isolation_Blueprint.md (Sections 2 and 4, Phase 2, Appendix)
2. deploy/docker/compose/staging-like/compose.yaml and nginx.conf.template (the pattern to copy), deploy/docker/entrypoint.sh, deploy/docker/Dockerfile, deploy/docker/install_apps.sh
3. deploy/scripts/lib.sh, healthcheck.sh, deploy.sh, backup.sh, restore.sh (they are parameterised by NXERP_SITE, NXERP_COMPOSE_FILE, NXERP_COMPOSE_PROJECT, NXERP_ENV_FILES, NXERP_EXPECT_APPS: reuse, do not fork them)
4. docs/runbooks/deploy.md, .github/workflows/ci.yml (the `docker compose config -q` step with dummy env)

DELIVERABLES (exact; this is the fixed design, implement it as written)
- Directory deploy/docker/compose/isolated/ (NEW) with: db.compose.yaml, stack.compose.yaml, edge.compose.yaml, edge/nginx.conf.template, README.md.
- db.compose.yaml, project name nxerp-db: services mariadb-standard and mariadb-restricted (image ${MARIADB_IMAGE:-mariadb:11.8}, same command flags and healthcheck as staging-like), separate volumes, root passwords from NXERP_DB_ROOT_PASSWORD_STANDARD and NXERP_DB_ROOT_PASSWORD_RESTRICTED (required). Two user-defined networks named nxerp-db-standard and nxerp-db-restricted, both `internal: true`, with fixed ipam subnets 172.30.10.0/24 and 172.30.20.0/24 (make the subnets variables with those defaults). No ports published.
- stack.compose.yaml (one file, instantiated three times by project name nxerp-id, nxerp-erp, nxerp-hd): copy of staging-like WITHOUT mariadb and proxy. Services: configurator, create-site (profile init), backend, websocket, queue-worker, scheduler, redis-cache, redis-queue. Variables: NXERP_STACK (id|erp|hd), NXERP_SITE, NXERP_DB_HOST (mariadb-standard or mariadb-restricted), NXERP_DB_NETWORK (nxerp-db-standard or nxerp-db-restricted), NXERP_DB_USER_SCOPE (for example 172.30.10.%), NXERP_STACK_APPS (space-separated app list to install, in order).
  * Networks: default (own project network); `db` = external network ${NXERP_DB_NETWORK} joined ONLY by configurator, create-site, backend, queue-worker, scheduler (websocket and redis do not join it); `api` = external network nxerp-api joined ONLY by backend.
  * Unique aliases (Compose adds the service name as an alias on every network, which would collide on shared networks): give backend the alias ${NXERP_STACK}-backend on the default and api networks, and websocket the alias ${NXERP_STACK}-websocket on the default network.
  * create-site: like staging-like but install only $NXERP_STACK_APPS, pass --mariadb-user-host-login-scope "$NXERP_DB_USER_SCOPE", then set-config host_name from NXERP_PUBLIC_URL, `bench use`. The DB root password is given ONLY to create-site (never to a long-running service).
  * Add security_opt no-new-privileges to the shared anchor. Do not publish any port.
- edge.compose.yaml, project nxerp-edge: one nginx service publishing 127.0.0.1:${NXERP_EDGE_PORT:-8080}:8080, joined to the external networks nxerp-id_default, nxerp-erp_default and nxerp-hd_default. edge/nginx.conf.template: one server block per host (id.${NXERP_DOMAIN}, erp.${NXERP_DOMAIN}, hd.${NXERP_DOMAIN}) proxying to <stack>-backend:8000 and /socket.io to <stack>-websocket:9000, pinning X-Frappe-Site-Name to that stack's site (same headers as staging-like/nginx.conf.template), and in every server block return 404 for ~ ^/api/method/(nxerp\.federation|nxerp\.bridge|helpdesk\.integrations\.erpnext\.events)\. so peer-only endpoints are never public.
- deploy/env/isolated/ (NEW): db.env.example, edge.env.example (NXERP_DOMAIN, NXERP_EDGE_PORT, optional NXERP_LEGACY_HOST), id.env.example, erp.env.example, hd.env.example with CHANGE_ME placeholders and comments only (no secrets). Ensure the real *.env files are git-ignored (the root .gitignore already ignores .env and .env.*; verify with `git check-ignore`).
- deploy/scripts/stack.sh (NEW): usage `stack.sh <id|erp|hd|db|edge> <up|down|ps|logs|create-site|bench ARGS...|health|backup>`; it sets NXERP_COMPOSE_FILE, NXERP_COMPOSE_PROJECT (nxerp-<stack>), NXERP_ENV_FILES (deploy/env/isolated/<stack>.env), NXERP_SERVICE=backend and NXERP_EXPECT_APPS per stack (id: "frappe nxerp"; erp: "frappe payments erpnext nxerp"; hd: "frappe telephony helpdesk nxerp") and then calls docker compose or the existing deploy/scripts/*.sh. Make `down` refuse `-v` unless NXERP_ALLOW_DESTROY=1.
- scripts/isolation_audit.sh (from Phase 1; if absent create it): add subcommands `cross-read` (as one stack's account try SELECT and DELETE ... WHERE 1=0 on another stack's database and expect error 1142 or 1044), `reach` (from a stack backend try TCP to the other stacks' databases and Redis and expect failure), `hostnames`. PASS/FAIL, never print secrets.
- docs/runbooks/deploy.md: add a section "Isolated stacks" pointing to deploy/docker/compose/isolated/README.md. .github/workflows/ci.yml: add `docker compose config -q` for the three new compose files with dummy env, in the same style as the existing step. Do not change any other job.

TESTS TO RUN
- `docker compose -f <each new file> config -q` with dummy env values; `bash -n` and `shellcheck` on stack.sh and isolation_audit.sh; `python -I scripts/check_architecture.py`.
- If Docker is available: start nxerp-db, create the three stacks with throwaway passwords on a DEV machine, run `stack.sh <stack> bench list-apps`, then `scripts/isolation_audit.sh cross-read reach hostnames`. Quote results. Also settle Appendix U12: with ONE image, confirm the erp site does not load Helpdesk hooks (frappe.get_hooks on the erp site shows no "helpdesk" entries) and say so.
- If Docker is not available mark all runtime tests UNVERIFIED with exact commands.

USER-ACTION-REQUIRED (write docs/architecture-isolation/phase-2-user-actions.md)
Host, DNS A records, TLS certificates and host reverse proxy, firewall, generating secrets, creating the env files, first start of the DB tier and stacks, running the tests on the real host. Use the blueprint's Phase 2 section 3 as the source.

DO NOT WAIT FOR APPROVAL. Report: files, test output (redacted), UNVERIFIED items.
```

### 3. What I must do myself

Assumes Phase 1 is done and Phase 2's files are merged. Replace `<domain>` with your real domain, for example `example.test` in documentation.

#### Step 2.1 Create DNS records

DNS maps names to IP addresses. You need three names pointing at the server that will run the stacks.

```
# at your DNS provider's control panel, create three A records:
id.<domain>   A   <server public IP>
erp.<domain>  A   <server public IP>
hd.<domain>   A   <server public IP>
# then check from your own machine:
nslookup id.<domain>
nslookup erp.<domain>
nslookup hd.<domain>
```

**Expected:** each answers with your server IP (it can take minutes to hours). **Check:** same. **Undo:** delete the three records.

#### Step 2.2 Open only the ports that are needed

A firewall decides which network ports the outside world can reach. Only web ports should be open. **Warning:** allow SSH first, or you will lock yourself out.

```
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status
```

**Expected:** status lists only 22, 80, 443. **Check:** from another machine, `nc -zv <server IP> 3306` fails. **Undo:** `sudo ufw disable`. (Docker publishes ports around `ufw`, which is why the edge binds to `127.0.0.1` only and the host proxy in the next step is the public entry.)

#### Step 2.3 Install the host reverse proxy and certificates

HTTPS needs a certificate. `certbot` obtains free ones from Let's Encrypt. The host's nginx receives public traffic and forwards it to the edge container on `127.0.0.1:8080`.

```
sudo apt install nginx certbot python3-certbot-nginx
sudo tee /etc/nginx/sites-available/nxerp >/dev/null <<'EOF'
server {
  listen 80;
  server_name id.<domain> erp.<domain> hd.<domain>;
  client_max_body_size 50m;
  location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 120s;
  }
}
EOF
sudo ln -s /etc/nginx/sites-available/nxerp /etc/nginx/sites-enabled/nxerp
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d id.<domain> -d erp.<domain> -d hd.<domain>
```

**Expected:** certbot reports "Successfully received certificate" and edits the nginx file to add HTTPS. **Check:** `curl -sI https://id.<domain>` returns a response over HTTPS (a 502 is normal until the edge is running). **Undo:** `sudo certbot delete --cert-name id.<domain>` and remove the nginx file and link.

#### Step 2.4 Create the secret files

Each stack gets its own passwords. Never reuse one password for two stacks. These files stay on the server and are never committed.

```
mkdir -p deploy/env/isolated
for f in db edge id erp hd; do cp deploy/env/isolated/$f.env.example deploy/env/isolated/$f.env; chmod 600 deploy/env/isolated/$f.env; done
python3 -c 'import secrets; print(secrets.token_urlsafe(24))'    # run once per CHANGE_ME value; paste into the file
git check-ignore -v deploy/env/isolated/db.env
```

Fill: `edge.env` gets `NXERP_DOMAIN=<domain>` and `NXERP_EDGE_PORT=8080`; `db.env` gets the two root passwords (standard and restricted); each stack file gets its own `NXERP_ADMIN_PASSWORD`, site name (`id.<domain>` and so on), `NXERP_DB_HOST`, `NXERP_DB_NETWORK`, `NXERP_DB_USER_SCOPE` (`172.30.10.%` for `id` and `hd`, `172.30.20.%` for `erp`), `NXERP_STACK_APPS` (`nxerp` for `id`; `payments erpnext nxerp` for `erp`; `telephony helpdesk nxerp` for `hd`), and `NXERP_IMAGE_TAG` (the tag you run today).
**Expected:** `git check-ignore -v` prints the matching ignore rule. **Check:** `ls -l deploy/env/isolated` shows `-rw-------`. **Undo:** delete the filled files and regenerate (before any site exists; after a site exists changing a password needs the rotation procedure).

#### Step 2.5 Start the database tier

```
deploy/scripts/stack.sh db up
docker ps --format '{{.Names}} {{.Status}}'
docker network ls | grep nxerp-db
```

**Expected:** two MariaDB containers `healthy`; networks `nxerp-db-standard` and `nxerp-db-restricted` exist. **Check:** `docker network inspect nxerp-db-restricted --format '{{.Internal}}'` prints `true`. **Undo:** `deploy/scripts/stack.sh db down` (keeps data). Deleting data requires `NXERP_ALLOW_DESTROY=1` and `-v`: only for rehearsal.
Create the API network once: `docker network create nxerp-api`. **Undo:** `docker network rm nxerp-api`.

#### Step 2.6 Create the three sites

A site is created once per stack; this is the only moment the database root password is used.

```
deploy/scripts/stack.sh id create-site
deploy/scripts/stack.sh erp create-site
deploy/scripts/stack.sh hd create-site
for s in id erp hd; do deploy/scripts/stack.sh $s up; deploy/scripts/stack.sh $s bench list-apps; done
```

**Expected:** `id` lists `frappe nxerp`; `erp` lists `frappe payments erpnext nxerp`; `hd` lists `frappe telephony helpdesk nxerp`. **Check:** `deploy/scripts/stack.sh <stack> health`. **Undo:** `NXERP_ALLOW_DESTROY=1 deploy/scripts/stack.sh <stack> down -v` deletes that stack's data (the old production stack is untouched).

#### Step 2.7 Start the edge and check each name

```
deploy/scripts/stack.sh edge up
curl -s https://id.<domain>/api/method/ping
curl -s https://erp.<domain>/api/method/ping
curl -s https://hd.<domain>/api/method/ping
```

**Expected:** `{"message":"pong"}` three times. **Check:** `curl -s -o /dev/null -w '%{http_code}\n' https://hd.<domain>/api/method/nxerp.bridge.v1.customer_context` prints `404` (peer-only endpoints are hidden from the public edge). **Undo:** `deploy/scripts/stack.sh edge down`.

#### Step 2.8 Run the isolation tests T1 to T6 and record them

Use Section 3.3 of this document (T1 to T6) with the real names, or `scripts/isolation_audit.sh cross-read reach ports hostnames`. Paste redacted outputs into `docs/architecture-isolation/measurements.md` under "Phase 2 tests".
**Expected:** every test shows the expected denial or `blocked`. **Check:** if T1 returns a row, stop: the account is too broad; fix before continuing (look at `SHOW GRANTS`). **Undo:** none (read-only tests).

### 4. Files changed

| Path | What changes | Why |
| --- | --- | --- |
| `docs/runbooks/deploy.md` | new "Isolated stacks" section | operators need the procedure |
| `.github/workflows/ci.yml` | `docker compose config -q` for the new files (none of the workflows has run on GitHub yet: **FACT**) | syntax guard |
| `scripts/isolation_audit.sh` | `cross-read`, `reach`, `hostnames` subcommands | repeatable proof |
| `docs/PROGRESS.md` | phase entry | repository rule |

### 5. Files added

| Path | Purpose |
| --- | --- |
| `deploy/docker/compose/isolated/db.compose.yaml` | two MariaDB tiers on internal networks (NEW) |
| `deploy/docker/compose/isolated/stack.compose.yaml` | one app stack, instantiated per project (NEW) |
| `deploy/docker/compose/isolated/edge.compose.yaml`, `deploy/docker/compose/isolated/edge/nginx.conf.template` | host routing, peer-only routes hidden (NEW) |
| `deploy/docker/compose/isolated/README.md` | how the pieces fit (NEW) |
| `deploy/env/isolated/db.env.example`, `edge.env.example`, `id.env.example`, `erp.env.example`, `hd.env.example` | secret and setting templates (NEW) |
| `deploy/scripts/stack.sh` | one command per stack, wrapping the existing scripts (NEW) |
| `docs/architecture-isolation/phase-2-user-actions.md` | the human checklist (NEW) |

### 6. Endpoints modified

None in application code. The edge adds a rule: requests to `/api/method/nxerp.federation.*`, `/api/method/nxerp.bridge.*` and `/api/method/helpdesk.integrations.erpnext.events.*` answer `404` on the public hosts (those endpoints are created in Phases 3 and 4 and are reachable only over the `nxerp-api` network).

### 7. Endpoints created

None.

### 8. Config and infrastructure, verification, rollback

**Config and infrastructure:** three DNS records; host firewall; host nginx plus certificates; Docker networks `nxerp-db-standard`, `nxerp-db-restricted`, `nxerp-api`; compose projects `nxerp-db`, `nxerp-id`, `nxerp-erp`, `nxerp-hd`, `nxerp-edge`; env files under `deploy/env/isolated/` (git-ignored, mode 600).
**How to verify the phase worked:** `list-apps` per stack matches the expected list; T1 to T6 pass; `docker ps` shows one published port (loopback edge); the old stack still passes `deploy/scripts/healthcheck.sh`.
**How to roll back:** `deploy/scripts/stack.sh edge down`, then each stack and the DB tier `down` (without `-v` they keep data, which is empty anyway); remove DNS records and the host nginx file if you abandon the plan. The old stack never changed, so users are unaffected. Reverting the code does not delete Docker volumes or networks: remove them with `docker volume rm` and `docker network rm` after confirming they hold no data you need.

---

## Phase 3: Identity site and login federation

### 1. Goal, completion criteria and risks

**Goal:** the user signs in once at the identity site `id`; the app sites accept that login; grants given on `id` reach the app sites; the existing gate keeps enforcing on each site. Everything is **off by default**: a site without the new setting `nxerp_site_role` behaves exactly as today, so merging the code changes nothing on the live stack.

| Done when | Evidence |
| --- | --- |
| A spike document records what Frappe v16.53.0 really does for the OAuth flow, userinfo, sign-up policy and role claims | `docs/architecture-isolation/spike-federation.md` (NEW) with commands and redacted outputs |
| All existing `nxerp` tests still pass on a site without `nxerp_site_role` | `bench --site <dev-site> run-tests --app nxerp` output |
| New tests pass: provisioning, deprovisioning, reconcile, token scope, origin allowlist | `test_federation.py`, extended `test_routing.py`, `test_registry.py` |
| On staging: login at `id`, open `hd` with no second prompt; revoke on `id` disables the user on `hd`; direct password login on `hd` refused | tests T7 and T8 |
| The 35 hostile redirect payloads in `test_routing.py` are still refused, plus new cross-origin cases | test output |

**Risks:** open redirect through the origin allowlist; lockout when local login is disabled before SSO works; drift between `id` and app users; the userinfo-only flow (no JWKS) and role mapping are unproven until the spike.

### 2. Prompt to paste into Claude Code

```prompt
OBJECTIVE
Phase 3 of the NXERP isolation plan: build login federation and grant provisioning in the platform app, default-off. Branch: phase-3/federation (from the branch containing Phases 1-2, or the current branch).

SAFETY (applies to everything below)
- Work on a NEW git branch off the current branch (name given below). Never push, merge, force-push or rewrite history.
- Never connect to or change production, and never run `bench migrate`, `bench restore`, `bench backup` or schema changes against any shared or live database. Database work only on a throwaway dev site or a restored COPY that you state in writing before touching it.
- Never print, log or commit secrets (passwords, tokens, site_config.json values, encryption_key). Use [REDACTED]; report key NAMES and paths only.
- Use fake data such as user@example.test. Do not copy customer or employee personal data into files.
- Do not claim anything works unless you ran it and saw it work; quote the command and redacted output. Label statements FACT, EVIDENCE, JUDGMENT or UNRESOLVED.
- Do NOT stop to ask for approval. If a human must do something (servers, DNS, certificates, production backups, secret storage, maintenance windows), write it under a heading USER-ACTION-REQUIRED in the phase document, mark the dependent checks UNVERIFIED with the exact command, and continue.
- Follow CLAUDE.md: tabs in Python, ruff config in pyproject.toml, small commits "type: summary", every patch idempotent and listed in patches.txt, update docs/PROGRESS.md.
- Commit message trailer: Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>

READ FIRST
1. CLAUDE.md, docs/PROGRESS.md, docs/architecture-isolation/NXERP_Isolation_Blueprint.md (Sections 2, 4, 5; Phase 3; Appendix)
2. docs/adr/ADR-003-access-model.md, ADR-003-amendment-1.md, ADR-004-route-map.md, ADR-004-amendment-1.md, ADR-005-code-placement-and-dependency-rules.md, docs/architecture/routes.md, adding-an-app.md, docs/runbooks/login-recovery.md
3. apps/nxerp_platform/nxerp/: hooks.py, registry.py, access.py, enforcement.py, guard.py, routing.py, launcher.py, install.py, api/access.py, www/login.py, www/login.html, www/nxerp/go.py, www/nxerp/apps.py, patches.txt, patches/create_access_roles.py, tests/test_scaffold.py, test_registry.py, test_routing.py, test_unified_experience.py, tests/utils.py, tests/world.py
4. scripts/check_architecture.py (apps never import each other; nxerp must not import erpnext or helpdesk)

STEP 0: SPIKE (do first, write docs/architecture-isolation/spike-federation.md)
On a DEV bench with two throwaway sites (an identity site and an app site; never a restored production copy) answer, with commands and redacted outputs, from the pinned Frappe v16.53.0 source in the bench (apps/frappe): (a) the exact fields and values of an OAuth Client and a Social Login Key of provider "Frappe" that make the authorization-code flow work (frappe/integrations/oauth2.py, oauth2_logins.py, utils/oauth.py); (b) what happens for an unknown user with sign_ups Deny and Allow; (c) whether any role or claim from the provider is mapped to roles (read frappe/utils/oauth.py: login_oauth_user); (d) what System Settings.disable_user_pass_login does to /login, /api/method/login and the login page; (e) cookie scope (host-only?) for sid; (f) whether the Webhook DocType supports custom headers. If the flow cannot work with userinfo only (no JWKS), say so and propose the smallest alternative. Everything below assumes the spike confirms the flow; if not, record the deviation and adapt.

DELIVERABLES (exact; this is the fixed design, implement it as written)
- New site config key `nxerp_site_role` with values "identity" or "app". Unset = current behaviour, unchanged (prove with the existing test suite). Follow the naming and style of existing keys nxerp_keep_desk_root, nxerp_stock_login.
- registry.py: add `origin: str = ""` to AppEntry; add `active_entries()` returning installed entries on app/unset sites and, on an identity site, every entry that has an enabled NXERP Peer record; add `allowed_origins()` (exact origins from enabled NXERP Peer records). Keep installed_entries() semantics for unset sites. Do not import any other app.
- routing.py safe_target: keep refusing every scheme, host, `//`, backslash and control character, EXCEPT an absolute https URL (http only when conf developer_mode) whose origin is exactly in allowed_origins(). Keep all existing tests green and add cross-origin cases (userinfo `https://evil.test@id.<domain>`, `https://id.<domain>.evil.test`, port tricks, mixed case, trailing dot, unicode homoglyph, `javascript:`).
- launcher.py / www/nxerp/go.py / www/nxerp/apps.py: on an identity site tiles and router targets use the app's origin plus its route.
- New DocType `NXERP Peer` (module "NXERP Platform", under apps/nxerp_platform/nxerp/nxerp_platform/doctype/nxerp_peer/): fields app_key (Data, unique), origin (Data, browser URL), internal_url (Data, server-to-server URL, for example http://hd-backend:8000), site_name (Data, sent as X-Frappe-Site-Name), api_key (Data), api_secret (Password), webhook_secret (Password), enabled (Check). System Manager only. Passwords are read only with get_decrypted_password.
- New DocType `NXERP Provisioning Outbox`: user, app_key, action (Enable/Disable), status (Pending/Sent/Failed), attempts, last_error (never store tokens), idempotency_key (unique). Created in on_update of User (hooks.py doc_events["User"]["on_update"] = "nxerp.federation.outbox.on_user_change") when enabled flag or an NXERP Access role changes, only when nxerp_site_role == "identity".
- nxerp/federation/ package (NEW): outbox.py (on_user_change, process: send due rows with exponential backoff, mark Sent/Failed, called by scheduler_events "all" and enqueued after commit), reconcile.py (run: page through each peer's list_provisioned, diff against identity grants, fix toward identity, log counts, run daily via scheduler_events "daily"), api.py (below), setup.py (idempotent helpers configure_identity_site and configure_app_site for tests and dev; they read secrets only from environment variables, never from arguments, and never print them).
- New roles via patch nxerp/patches/create_federation_roles.py (idempotent, listed in patches.txt under [post_model_sync]): "NXERP Provisioner" (desk_access 0, is_custom 1). Provisioning API calls use `Authorization: token <key>:<secret>` and header `X-Frappe-Site-Name`.
- Login on app sites: www/login.py and login.html show a single "Sign in with NXERP" button (the Social Login Key redirect) when nxerp_site_role == "app"; identity and unset sites unchanged. Never set disable_user_pass_login from code.
- Hard rules for provisioning on an app site: create users with send_welcome_email=0 and no password; add or remove ONLY the role "NXERP Access: <app>" of the app the site owns; refuse Administrator, Guest and any attempt to grant System Manager; disable, never delete; every call is idempotent by idempotency_key; every denial is logged through nxerp/audit.py.
- tests/test_scaffold.py pins the exact hook set: update it deliberately for the new doc_events and scheduler_events and say why in the commit.

ENDPOINTS TO CREATE (all in apps/nxerp_platform/nxerp/federation/api.py, whitelisted, POST/GET as stated, NOT allow_guest; role NXERP Provisioner required, checked server-side)
1. nxerp.federation.api.provision_user (POST): email, full_name, enabled=1, user_type ("System User" or "Website User"), app_key, grant=1, idempotency_key -> {"user", "created", "enabled", "app_access"}
2. nxerp.federation.api.deprovision_user (POST): email, idempotency_key -> {"user", "enabled": false}
3. nxerp.federation.api.list_provisioned (GET): after (email cursor, optional), limit (max 200) -> {"users": [{"email","enabled","user_type","apps":[...]}], "next": cursor or null}
ENDPOINTS TO MODIFY: nxerp.api.access.set_app_access (POST: also enqueue provisioning on identity sites; add "provisioning": "queued" to the response), frappe.apps.get_apps override nxerp.launcher.get_apps, /nxerp/go, /nxerp/apps, /login.

TESTS TO RUN (dev site only)
- bench --site <dev-site> run-tests --app nxerp  (all existing tests must pass with nxerp_site_role unset)
- New tests/test_federation.py: idempotent provision, deprovision never deletes, Administrator and System Manager refused, wrong-role token refused (401/403), outbox retry and no secret in last_error, reconcile fixes drift, nothing happens when nxerp_site_role is unset. Extend test_registry.py and test_routing.py as designed.
- ruff check and ruff format --check (config in pyproject.toml), bandit if the repo uses it, python -I scripts/check_architecture.py
If no dev site is available, mark runtime tests UNVERIFIED with the exact commands and still write the code and tests.

DOCS: docs/adr/ADR-003-amendment-2.md (NEW: grants provisioned from the identity site; business roles stay per app), docs/architecture/routes.md (new endpoints), docs/runbooks/login-recovery.md (per-app break-glass), docs/PROGRESS.md.

USER-ACTION-REQUIRED (write docs/architecture-isolation/phase-3-user-actions.md): creating service users and API keys, entering NXERP Peer records, creating OAuth Clients and Social Login Keys on the real staging stacks, testing with a test user, and only then disabling local login. Use the blueprint's Phase 3 section 3.

DO NOT WAIT FOR APPROVAL. Report files changed, test output (redacted), spike conclusions, UNVERIFIED items.
```

### 3. What I must do myself

Do these on the **staging stacks from Phase 2**, never first on the live stack. Replace `<domain>`. Use fake users such as `user@example.test` for tests.

#### Step 3.1 Read the spike and decide go or no-go

Open `docs/architecture-isolation/spike-federation.md`. **Expected:** it states, with evidence, that login at one site works for the other site and what happens to unknown users and roles. **Check:** every question (a) to (f) in the prompt has an answer. If it says the flow cannot work, stop and send the document back for a replan. **Undo:** nothing.

#### Step 3.2 Turn on the site roles (configuration, reversible)

`nxerp_site_role` tells a site whether it is the identity site or an app site. Run once per stack:

```
deploy/scripts/stack.sh id  bench set-config nxerp_site_role identity
deploy/scripts/stack.sh erp bench set-config nxerp_site_role app
deploy/scripts/stack.sh hd  bench set-config nxerp_site_role app
```

**Expected:** each prints nothing and exits 0. **Check:** `deploy/scripts/stack.sh hd bench get-config nxerp_site_role` is not available in every bench version; instead run `docker compose -p nxerp-hd exec backend bash -lc 'cd /home/frappe/frappe-bench && python3 -c "import json;print(json.load(open(\"sites/hd.<domain>/site_config.json\")).get(\"nxerp_site_role\"))"'` (prints only that one key). Note Frappe caches site config for up to 60 seconds. **Undo:** `bench --site <site> set-config nxerp_site_role ""`, or delete the key.

#### Step 3.3 Create the provisioning service user on each app site

A service user is an account for a program, not a person. It may only do one thing: receive grants from `id`. Do this on `erp` and on `hd`.

1. Open `https://<stack host>/app/user/new` and sign in as the stack's `Administrator` (password from `deploy/env/isolated/<stack>.env`; local login is still enabled).
2. Set Email `svc-provisioner@<domain>`, First Name `Provisioner`, User Type `System User`. Untick "Send Welcome Email".
3. In Roles tick only `NXERP Provisioner`. Save.
4. In the section "API Access" click "Generate Keys". A dialog shows the API Secret **once**. Copy it into your password manager immediately; the API Key stays visible on the form.

**Expected:** the user exists with one role and an API key. **Check:** the user's role list shows exactly `NXERP Provisioner`. **Undo:** disable the user (untick Enabled); regenerate keys any time with "Generate Keys" (this invalidates the old secret).

#### Step 3.4 Register the app sites on the identity site

On `https://id.<domain>/app/nxerp-peer/new` create one record per app site:

| Field | `erp` record | `hd` record |
| --- | --- | --- |
| App Key | `erpnext` | `helpdesk` |
| Origin | `https://erp.<domain>` | `https://hd.<domain>` |
| Internal URL | `http://erp-backend:8000` | `http://hd-backend:8000` |
| Site Name | `erp.<domain>` | `hd.<domain>` |
| API Key / API Secret | from step 3.3 on `erp` | from step 3.3 on `hd` |
| Enabled | ticked | ticked |

**Expected:** two saved records; the secret fields show dots. **Check:** reopen a record: the secret is masked. **Undo:** untick Enabled (stops all provisioning to that site).

#### Step 3.5 Create the OAuth clients on the identity site

An OAuth Client is the identity site's list of apps allowed to ask it "who is this user?". One per app site. At `https://id.<domain>/app/oauth-client/new`:

| Field | Value (for `hd`; repeat for `erp` with its host) |
| --- | --- |
| App Name | `NXERP Helpdesk` |
| Skip Authorization | ticked (no consent screen for your own apps) |
| Scopes | `all openid` |
| Redirect URIs | `https://hd.<domain>/api/method/frappe.integrations.oauth2_logins.login_via_frappe` |
| Default Redirect URI | the same URL |
| Grant Type | Authorization Code |
| Response Type | Code |

Save, then copy the generated Client ID and Client Secret. **Expected:** a saved client with an id and secret. **Check:** the spike document lists any field name that differs in v16.53.0: follow the spike where it disagrees with this table. **Undo:** delete the OAuth Client (that app can then no longer log in through `id`).

#### Step 3.6 Tell each app site to accept logins from the identity site

At `https://hd.<domain>/app/social-login-key/new` (as `Administrator`), per the spike's confirmed values:

| Field | Value |
| --- | --- |
| Social Login Provider | `Frappe` |
| Client ID / Client Secret | from step 3.5 |
| Base URL | `https://id.<domain>` |
| Authorize URL | `/api/method/frappe.integrations.oauth2.authorize` |
| Access Token URL | `/api/method/frappe.integrations.oauth2.get_token` |
| Redirect URL | `/api/method/frappe.integrations.oauth2_logins.login_via_frappe` |
| API Endpoint | `/api/method/frappe.integrations.oauth2.openid_profile` |
| Auth URL Data | `{"response_type": "code", "scope": "openid"}` |
| Enable Social Login | ticked |
| Sign ups | `Deny` (users arrive only by provisioning) |

Repeat on `erp`. **Expected:** saved. **Check:** open `https://hd.<domain>/login` and see a "Login with Frappe" (or "Sign in with NXERP") button. **Undo:** untick Enable Social Login.

#### Step 3.7 Test single sign-on with a fake user

1. On `id` create user `user@example.test` (Website or System User as appropriate), set a password, and grant Helpdesk access (User form: tick role `NXERP Access: Helpdesk`, or call `set_app_access`).
2. Wait up to one minute. On `hd` open `https://hd.<domain>/app/user/user@example.test`: it should exist, enabled, with role `NXERP Access: Helpdesk` and no password.
3. In a private browser window open `https://id.<domain>/login`, sign in as the test user, then open `https://hd.<domain>/helpdesk`.

**Expected:** no second password prompt; you land in Helpdesk. **Check:** `https://erp.<domain>/desk/home` for the same user shows the friendly "no access" page (no ERP grant). **Undo:** disable the test user on `id`; the next reconcile disables it on `hd`.

#### Step 3.8 Make sure you cannot be locked out, then disable local login

Local login means typing a password on the app site itself. Disable it only after steps 3.2 to 3.7 work, because if SSO is broken you will be locked out of that site.

1. Set a break-glass `Administrator` password on each app site and store it offline: `deploy/scripts/stack.sh hd bench set-admin-password '<new password>'` (it appears in your shell history; clear it with `history -c`). Read `docs/runbooks/login-recovery.md` now: it says how to re-enable local login if SSO fails.
2. On the app site open `https://hd.<domain>/app/system-settings`, tick "Disable Username/Password Login", Save.
3. Re-run T7 (Section 3.3).

**Expected:** the `/login` page offers only the SSO button; a direct password POST issues no `sid` cookie. **Check:** the test user still gets in through `id`. **Undo (if locked out):** in an interactive terminal run `deploy/scripts/stack.sh hd bench console` and type `frappe.db.set_single_value("System Settings", "disable_user_pass_login", 0)` then `frappe.db.commit()`. (**UNRESOLVED:** the runbook's commands are untested; test this undo on staging before relying on it.)

#### Step 3.9 Test revocation and reconcile

1. On `id` remove the test user's `NXERP Access: Helpdesk` role.
2. Within a minute, check `https://hd.<domain>/app/user/user@example.test`: disabled or role removed.
3. Run the reconcile once by hand: `deploy/scripts/stack.sh id bench execute nxerp.federation.reconcile.run`.

**Expected:** the reconcile prints "0 differences". **Check:** the daily schedule exists (`deploy/scripts/stack.sh id bench doctor` shows the scheduler active). **Undo:** re-grant the role.

### 4. Files changed

| Path | What changes | Why |
| --- | --- | --- |
| `apps/nxerp_platform/nxerp/registry.py` | `AppEntry.origin`; `active_entries()`; `allowed_origins()` | the identity site lists apps that are not installed on it |
| `apps/nxerp_platform/nxerp/routing.py` | `safe_target` accepts only exact allowlisted app origins | tiles and the router must reach app origins; nothing else |
| `apps/nxerp_platform/nxerp/launcher.py` | tiles use origins on the identity site | one launcher over three sites |
| `apps/nxerp_platform/nxerp/api/access.py` | `set_app_access` enqueues provisioning | grants must reach the app site |
| `apps/nxerp_platform/nxerp/hooks.py` | `doc_events["User"]["on_update"]`; `scheduler_events` (`all`, `daily`) | outbox and reconcile |
| `apps/nxerp_platform/nxerp/install.py` | roles per site role | an app site holds only its own access role |
| `apps/nxerp_platform/nxerp/patches.txt` | add `nxerp.patches.create_federation_roles` | repository rule: every patch listed |
| `apps/nxerp_platform/nxerp/www/login.py`, `apps/nxerp_platform/nxerp/www/login.html` | SSO button on app sites | one login, no local password |
| `apps/nxerp_platform/nxerp/www/nxerp/go.py`, `apps/nxerp_platform/nxerp/www/nxerp/apps.py` | cross-origin targets validated by the allowlist | routing across sites |
| `apps/nxerp_platform/nxerp/tests/test_scaffold.py`, `test_registry.py`, `test_routing.py`, `test_unified_experience.py` | new hooks pinned; cross-origin and origin cases | tests must keep proving the defence |
| `docs/architecture/routes.md`, `docs/runbooks/login-recovery.md`, `docs/PROGRESS.md` | documentation | repository rules |

### 5. Files added

| Path | Purpose |
| --- | --- |
| `apps/nxerp_platform/nxerp/federation/` (directory: `__init__.py`, `api.py`, `outbox.py`, `reconcile.py`, `setup.py`) | provisioning, retry, drift repair, helpers (NEW) |
| `apps/nxerp_platform/nxerp/nxerp_platform/doctype/nxerp_peer/` (`__init__.py`, `nxerp_peer.json`, `nxerp_peer.py`) | peer registry with encrypted secrets (NEW) |
| `apps/nxerp_platform/nxerp/nxerp_platform/doctype/nxerp_provisioning_outbox/` (same three files) | reliable delivery queue (NEW) |
| `apps/nxerp_platform/nxerp/patches/create_federation_roles.py` | idempotent role creation (NEW) |
| `apps/nxerp_platform/nxerp/tests/test_federation.py` | federation tests (NEW) |
| `docs/architecture-isolation/spike-federation.md`, `docs/architecture-isolation/phase-3-user-actions.md` | spike result, human checklist (NEW) |
| `docs/adr/ADR-003-amendment-2.md` | the access-model amendment (NEW) |

### 6. Endpoints modified

| Route | Method | File and function | Old behaviour | New behaviour |
| --- | --- | --- | --- | --- |
| `/api/method/frappe.apps.get_apps` (override) | GET | `apps/nxerp_platform/nxerp/launcher.py` `get_apps` | tiles with same-origin routes | on an identity site tiles carry the app's origin plus route; unchanged elsewhere |
| `/api/method/nxerp.api.access.set_app_access` | POST | `apps/nxerp_platform/nxerp/api/access.py` `set_app_access` | writes the role row on the local user | same, plus enqueues provisioning on identity sites; response adds `"provisioning": "queued"` |
| `/nxerp/go` | GET | `apps/nxerp_platform/nxerp/www/nxerp/go.py` | redirects to a same-origin path only | may redirect to an exactly allowlisted app origin |
| `/nxerp/apps` | GET | `apps/nxerp_platform/nxerp/www/nxerp/apps.py` | same-origin tiles | origin tiles on identity sites |
| `/login` | GET | `apps/nxerp_platform/nxerp/www/login.py` | NXERP-branded Frappe login | on app sites: SSO button only; identity and unset sites unchanged |

### 7. Endpoints created

| Route | Method | File and function | Inputs | Output | Who may call |
| --- | --- | --- | --- | --- | --- |
| `/api/method/nxerp.federation.api.provision_user` | POST | `apps/nxerp_platform/nxerp/federation/api.py` `provision_user` | `email`, `full_name`, `enabled`, `user_type`, `app_key`, `grant`, `idempotency_key` | `{user, created, enabled, app_access}` | token of a user with role `NXERP Provisioner`; hidden on public hosts by the edge |
| `/api/method/nxerp.federation.api.deprovision_user` | POST | same file, `deprovision_user` | `email`, `idempotency_key` | `{user, enabled: false}` | same |
| `/api/method/nxerp.federation.api.list_provisioned` | GET | same file, `list_provisioned` | `after`, `limit` (max 200) | `{users: [...], next}` | same |

The OAuth endpoints used for login (`frappe.integrations.oauth2.authorize`, `get_token`, `openid_profile`, `/.well-known/openid-configuration`) are Frappe's own and are configured, not created.

### 8. Config and infrastructure, verification, rollback

**Config and infrastructure:** site config key `nxerp_site_role` per site; OAuth Clients on `id`; Social Login Keys and `disable_user_pass_login` on app sites; `NXERP Peer` records on `id`; service users with API keys on app sites; scheduler enabled on every stack.
**How to verify the phase worked:** the existing suite passes with the key unset; `test_federation.py` passes; T7 and T8 pass on staging; the 35 hostile redirect payloads plus new cross-origin cases are refused; a reconcile reports "0 differences"; the live stack is untouched.
**How to roll back:** unset `nxerp_site_role` (federation and the SSO button switch off); re-enable local login (Step 3.8 undo); untick Enabled on the Peer records; revert the code. Reverting code does not reverse data: users created on app sites by provisioning stay (disabled ones stay disabled) and Outbox rows remain; delete test users and rows by hand on staging.

---

## Phase 4: ERP bridge and Helpdesk decoupling

### 1. Goal, completion criteria and risks

**Goal:** Helpdesk reads customer context from ERPNext through a versioned, read-only API and keeps its `HD Customer` mirror up to date from signed events. Helpdesk stops writing into ERPNext. The old in-process sync keeps working on the live single-site stack until the cutover (the new behaviour is behind `nxerp_bridge_mode`).

| Done when | Evidence |
| --- | --- |
| The contract `bridge-v1` is written down and covered by contract tests on both sides | `docs/architecture/bridge-v1.md` (NEW), `test_bridge.py`, `test_bridge_client.py` |
| With `nxerp_bridge_mode` unset the Helpdesk suite behaves as before (577 tests were passing at last run: **FACT** from `docs/PROGRESS.md`) | Helpdesk test output |
| With it set: a new, changed, renamed and deleted ERP customer reaches `hd`; Helpdesk never writes to `Customer` | tests on a two-site dev bench |
| T9 and T10 pass | outputs |

**Risks:** the sync would silently stop if `should_sync()` is not replaced (it tests "ERPNext installed on this site"); webhook delivery is not guaranteed (3 tries, then only logged), so a nightly pull is mandatory; the DTO's ERPNext field names must be checked against the pinned ERPNext; losing the write path changes what support teams can do (owner decision A3).

### 2. Prompt to paste into Claude Code

```prompt
OBJECTIVE
Phase 4 of the NXERP isolation plan: build the ERP bridge (provider in the platform app, consumer in Helpdesk) behind a mode switch, without changing today's single-site behaviour. Branch: phase-4/erp-bridge (from the branch containing Phases 1-3, or the current branch).

SAFETY (applies to everything below)
- Work on a NEW git branch off the current branch (name given below). Never push, merge, force-push or rewrite history.
- Never connect to or change production, and never run `bench migrate`, `bench restore`, `bench backup` or schema changes against any shared or live database. Database work only on a throwaway dev site or a restored COPY that you state in writing before touching it.
- Never print, log or commit secrets (passwords, tokens, site_config.json values, encryption_key). Use [REDACTED]; report key NAMES and paths only.
- Use fake data such as user@example.test. Do not copy customer or employee personal data into files.
- Do not claim anything works unless you ran it and saw it work; quote the command and redacted output. Label statements FACT, EVIDENCE, JUDGMENT or UNRESOLVED.
- Do NOT stop to ask for approval. If a human must do something (servers, DNS, certificates, production backups, secret storage, maintenance windows), write it under a heading USER-ACTION-REQUIRED in the phase document, mark the dependent checks UNVERIFIED with the exact command, and continue.
- Follow CLAUDE.md: tabs in Python, ruff config in pyproject.toml, small commits "type: summary", every patch idempotent and listed in patches.txt, update docs/PROGRESS.md.
- Commit message trailer: Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>

READ FIRST
1. CLAUDE.md, docs/PROGRESS.md, docs/architecture-isolation/NXERP_Isolation_Blueprint.md (Sections 1.3, 2.3, 4, 5; Phases 3-4)
2. apps/helpdesk/helpdesk/hooks.py (lines 77-125), apps/helpdesk/helpdesk/integrations/erpnext/ (all files: api.py, customer.py, user_permission.py, doc_share.py, mirror_sync.py, utils.py, test_erpnext_integration.py, test_utils.py), apps/helpdesk/helpdesk/helpdesk/doctype/hd_customer/hd_customer.py and hd_customer.json, apps/helpdesk/helpdesk/helpdesk/doctype/erpnext_hd_settings/, apps/helpdesk/hd-frontend/src/components/erpnext-integration/ERPNextIntegrationSettings.vue
3. apps/nxerp_platform/nxerp/federation/ (Phase 3), nxerp_platform/doctype/nxerp_peer/, docs/architecture/routes.md, docs/adr/ADR-005-code-placement-and-dependency-rules.md, scripts/check_architecture.py
4. The pinned ERPNext Customer and Sales Invoice DocType JSON in the bench (apps/erpnext/erpnext/selling/doctype/customer/customer.json and accounts/doctype/sales_invoice/sales_invoice.json) to confirm every field name used below. If a field does not exist at the pinned version, drop it from the DTO and say so in docs/architecture/bridge-v1.md. Also read the Webhook DocType at the pinned Frappe (frappe/integrations/doctype/webhook/) and confirm custom headers and the HMAC option.

DELIVERABLES (exact; this is the fixed design, implement it as written)
- Mode switch: site config `nxerp_bridge_mode` (truthy = bridge mode). Unset = today's behaviour exactly (legacy in-process hooks active). In Helpdesk, `should_sync()` (integrations/erpnext/utils.py) returns False in bridge mode and every legacy handler (Customer, User Permission, DocShare hooks; HD Customer after_insert/on_update/on_trash writes to Customer; set_links; cascade rename) must be a no-op in bridge mode. Do NOT delete the legacy code or remove the hooks yet (that is Phase 5, after the decision point). Helpdesk must not import nxerp or erpnext: read the config key only.
- Provider side, in apps/nxerp_platform/nxerp/bridge/ (NEW; ERPNext is upstream and must not be forked; use frappe.get_doc/get_all on "Customer" and "Sales Invoice" dynamically, with NO `import erpnext`): v1.py with the two endpoints below; setup.py with idempotent `install_customer_webhooks` creating three Webhook records on Customer (after_insert, on_update, on_trash) with enable_security, a webhook secret and an Authorization header, reading the receiver URL, secret and token ONLY from environment variables NXERP_BRIDGE_RECEIVER_URL, NXERP_BRIDGE_WEBHOOK_SECRET, NXERP_BRIDGE_RECEIVER_TOKEN (never from arguments, never printed). New role "NXERP Bridge Reader" via patch nxerp/patches/create_bridge_roles.py (idempotent, in patches.txt).
- DTO version 1 (confirm fields against the pinned ERPNext): api_version=1, customer, customer_name, customer_type, customer_group, territory, disabled, modified, open_invoice_count (count of submitted Sales Invoice with outstanding_amount > 0). No financial amounts, no addresses, no contact data. Reject unknown query parameters.
- Consumer side, in apps/helpdesk/helpdesk/integrations/erpnext/: bridge_client.py (HTTP client using the NXERP Peer record for app_key "erpnext": internal_url, X-Frappe-Site-Name, `Authorization: token key:secret`; timeouts 5 s; at most 2 retries; cache context in Redis for 5 minutes; on error return None so the UI shows mirror data only) and events.py with `receive_customer_event` (below) plus `run_daily_pull` (a function in events.py registered in scheduler_events "daily") that calls list_customers(modified_since=last_pull) and upserts HD Customer records. Helpdesk only READS ERPNext data. On a delete event do not delete the HD Customer: clear its erpnext_customer value and add a Comment explaining it.
- Frontend: ERPNextIntegrationSettings.vue must not use `window.apps?.includes("erpnext")` in bridge mode; use the bridge status returned by get_sync_info.
- Contract document docs/architecture/bridge-v1.md: endpoints, DTO, error codes, versioning rule (providers support n and n-1; consumers pin), rate limits, and the statement that no table, view or database grant is ever shared.

ENDPOINTS TO CREATE
1. nxerp.bridge.v1.customer_context (GET, apps/nxerp_platform/nxerp/bridge/v1.py): input customer (ERPNext Customer name) -> DTO; 404 if unknown; role "NXERP Bridge Reader" required; not allow_guest; frappe.rate_limiter rate_limit 60 per 60 seconds per caller; every call written through nxerp/audit.py (caller, customer id, result; no payload).
2. nxerp.bridge.v1.list_customers (GET, same file): inputs modified_since (datetime, optional), after (customer name cursor, optional), limit (max 200) -> {"api_version": 1, "customers": [DTO...], "next": cursor or null}; same auth and limits.
3. helpdesk.integrations.erpnext.events.receive_customer_event (POST, apps/helpdesk/helpdesk/integrations/erpnext/events.py): input the Frappe Webhook JSON body plus headers X-NXERP-Event (after_insert, on_update, on_trash) and X-Frappe-Webhook-Signature; output {"ok": true}. Not allow_guest: callable only by a service user with new role "NXERP Bridge Receiver" (patch in helpdesk, idempotent, in helpdesk patches.txt). Verify the HMAC-SHA256 signature (hmac.compare_digest) with the secret from the Peer record BEFORE touching any data, reject bodies over 64 KB, be idempotent on (customer, modified).
ENDPOINTS TO MODIFY
- helpdesk.integrations.erpnext.api.get_sync_info (GET): in bridge mode return {"enabled": bool, "in_sync": bool, "bridge": {"configured", "last_event_at", "last_pull_at", "errors_24h"}} and do not read ERPNext Customer.
- helpdesk.integrations.erpnext.api.sync_hd_erpnext_customers (POST): in bridge mode enqueue a paged pull through bridge_client.list_customers instead of get_all("Customer").

TESTS TO RUN (dev bench only)
- Helpdesk suite and nxerp suite with nxerp_bridge_mode UNSET: everything that passed before must pass.
- New tests/test_bridge.py (nxerp): auth (no token, wrong role, right role), rate limit, DTO contains only the listed keys, unknown parameter rejected, 404, audit entry written, no `import erpnext` (the architecture checker).
- New apps/helpdesk/helpdesk/integrations/erpnext/test_bridge_client.py: signature accepted and rejected, oversized body, idempotency, delete-event behaviour, no write to Customer in bridge mode (assert frappe.db.set_value/insert on Customer is never called), client timeout returns None.
- Contract test: both sides load the same JSON schema file docs/architecture/bridge-v1.schema.json (NEW) and fail on any drift.
- ruff, ruff format --check, python -I scripts/check_architecture.py.
If no dev bench is available, write the code and tests and mark running them UNVERIFIED with exact commands.

USER-ACTION-REQUIRED (write docs/architecture-isolation/phase-4-user-actions.md): confirming the owner policy A3, creating service users and tokens on staging, entering Peer records, installing the webhooks with the helper, running T9 and T10. Use the blueprint's Phase 4 section 3.

DO NOT WAIT FOR APPROVAL. Report files changed, test output (redacted), field checks against the pinned ERPNext, UNVERIFIED items.
```

### 3. What I must do myself

On the staging stacks. Replace `<domain>`. Use fake customers only.

#### Step 4.1 Confirm the policy decision

Answer in `docs/adr/ADR-008-application-isolation.md`: "Helpdesk may read ERPNext customer data but never write it" (assumption A3). **Expected:** recorded as confirmed or changed. If you need Helpdesk to keep creating ERPNext customers, stop: a write API is a different, larger design. **Undo:** edit the ADR.

#### Step 4.2 Create the reader service user on `erp` and register it on `hd`

1. On `https://erp.<domain>/app/user/new` create `svc-helpdesk@<domain>`, User Type `System User`, no welcome email, role `NXERP Bridge Reader` only. Click "Generate Keys" and copy the API Secret into your password manager.
2. On `https://hd.<domain>/app/nxerp-peer/new` create a record: App Key `erpnext`, Internal URL `http://erp-backend:8000`, Site Name `erp.<domain>`, the API Key and Secret, Enabled.

**Expected:** two records saved. **Check:** from inside the `hd` backend run `curl -s -o /dev/null -w '%{http_code}\n' -H "X-Frappe-Site-Name: erp.<domain>" http://erp-backend:8000/api/method/ping` (expect `200`). **Undo:** disable the user on `erp`; untick Enabled on the Peer.

#### Step 4.3 Create the receiver service user on `hd` and install the webhooks on `erp`

The webhook is a message ERPNext posts to Helpdesk when a customer changes. It carries a signature so Helpdesk can reject forgeries.

1. On `hd` create `svc-erp@<domain>` with role `NXERP Bridge Receiver` only; generate keys; save the secret.
2. Generate a shared signing secret: `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. On `hd`, put it in the Peer record `erpnext` field "Webhook Secret".
3. Install the three webhooks on `erp` (the helper reads secrets from the environment, so they do not enter the command line):

```
export NXERP_BRIDGE_RECEIVER_URL='http://hd-backend:8000/api/method/helpdesk.integrations.erpnext.events.receive_customer_event'
export NXERP_BRIDGE_WEBHOOK_SECRET='<signing secret>'
export NXERP_BRIDGE_RECEIVER_TOKEN='<svc-erp api key>:<svc-erp api secret>'
docker compose -p nxerp-erp --env-file deploy/env/isolated/erp.env -f deploy/docker/compose/isolated/stack.compose.yaml \
  exec -T -e NXERP_BRIDGE_RECEIVER_URL -e NXERP_BRIDGE_WEBHOOK_SECRET -e NXERP_BRIDGE_RECEIVER_TOKEN backend \
  bash -lc 'cd /home/frappe/frappe-bench && bench --site erp.<domain> execute nxerp.bridge.setup.install_customer_webhooks'
unset NXERP_BRIDGE_WEBHOOK_SECRET NXERP_BRIDGE_RECEIVER_TOKEN
```

**Expected:** the helper reports three webhooks created or already present. **Check:** `https://erp.<domain>/app/webhook` lists three, each enabled, on `Customer`. **Undo:** untick Enabled on each Webhook.

#### Step 4.4 Switch bridge mode on (staging) and test with a fake customer

```
deploy/scripts/stack.sh hd  bench set-config nxerp_bridge_mode 1
deploy/scripts/stack.sh erp bench set-config nxerp_bridge_mode 1
```

1. On `erp` create Customer `Fake Customer One` (Customer Type Company).
2. Within a minute open `https://hd.<domain>/app/hd-customer`: `Fake Customer One` exists with its ERPNext id in `erpnext_customer`.
3. Rename it on `erp`, then delete it on `erp`.

**Expected:** the rename arrives; after delete the HD Customer remains with its link cleared and an explanatory comment. **Check:** `https://erp.<domain>/app/webhook-request-log` shows each delivery as successful. **Undo:** `bench set-config nxerp_bridge_mode ""` on both sites.

#### Step 4.5 Run the negative tests T9 and T10, and the daily pull

Run T9 and T10 from Section 3.3, then `deploy/scripts/stack.sh hd bench execute helpdesk.integrations.erpnext.events.run_daily_pull`. **Expected:** no token gives `401`/`403`; a bad signature gives `401`/`403` and writes nothing; the pull reports the number of customers upserted (0 if nothing changed). **Check:** note the counts in `measurements.md`. **Undo:** none (no data written by the tests).

#### Step 4.6 Watch the contract in CI

Open the pull request and wait for the new contract test to pass. If you change the DTO later, bump the version (`v2`) and keep `v1` for one release. **Expected:** green. **Undo:** n/a.

### 4. Files changed

| Path | What changes | Why |
| --- | --- | --- |
| `apps/helpdesk/helpdesk/integrations/erpnext/utils.py` | `should_sync()` returns False in bridge mode; legacy helpers guard on the mode | the sync predicate is "ERPNext on this site" |
| `apps/helpdesk/helpdesk/integrations/erpnext/customer.py`, `user_permission.py`, `doc_share.py`, `mirror_sync.py` | handlers no-op in bridge mode (code kept until Phase 5) | live behaviour unchanged until cutover |
| `apps/helpdesk/helpdesk/helpdesk/doctype/hd_customer/hd_customer.py` | `after_insert`/`on_update`/`on_trash` (lines 376-434) no longer write to `Customer` in bridge mode | Helpdesk becomes read-only toward ERPNext |
| `apps/helpdesk/helpdesk/integrations/erpnext/api.py` | `get_sync_info`, `sync_hd_erpnext_customers` bridge-aware | UI status and bulk sync |
| `apps/helpdesk/helpdesk/hooks.py` | `scheduler_events["daily"]` gets the pull job | safety net for lost webhooks |
| `apps/helpdesk/hd-frontend/src/components/erpnext-integration/ERPNextIntegrationSettings.vue` | status from the bridge, not `window.apps` | the app is never "installed" on the Helpdesk site |
| `apps/helpdesk/helpdesk/integrations/erpnext/test_erpnext_integration.py`, `test_utils.py` | cover both modes | prove nothing changed with the switch unset |
| `apps/helpdesk/helpdesk/patches.txt` | add the receiver-role patch | repository rule |
| `apps/nxerp_platform/nxerp/patches.txt`, `docs/architecture/routes.md`, `docs/PROGRESS.md`, `deploy/scripts/stack.sh` (env pass-through for `bench execute`) | register patch, document routes, progress, helper | repository rules |

### 5. Files added

| Path | Purpose |
| --- | --- |
| `apps/nxerp_platform/nxerp/bridge/` (directory: `__init__.py`, `v1.py`, `setup.py`) | provider endpoints and webhook installer (NEW) |
| `apps/nxerp_platform/nxerp/patches/create_bridge_roles.py` | role `NXERP Bridge Reader` (NEW) |
| `apps/nxerp_platform/nxerp/tests/test_bridge.py` | provider tests (NEW) |
| `apps/helpdesk/helpdesk/integrations/erpnext/events.py`, `apps/helpdesk/helpdesk/integrations/erpnext/bridge_client.py` | receiver and client (NEW) |
| `apps/helpdesk/helpdesk/integrations/erpnext/test_bridge_client.py` | consumer tests (NEW) |
| `apps/helpdesk/helpdesk/patches/create_bridge_receiver_role.py` | role `NXERP Bridge Receiver` (NEW) |
| `docs/architecture/bridge-v1.md`, `docs/architecture/bridge-v1.schema.json` | the contract and its machine-readable schema (NEW) |
| `docs/architecture-isolation/phase-4-user-actions.md` | human checklist (NEW) |

### 6. Endpoints modified

| Route | Method | File and function | Old behaviour | New behaviour |
| --- | --- | --- | --- | --- |
| `/api/method/helpdesk.integrations.erpnext.api.get_sync_info` | GET | `apps/helpdesk/helpdesk/integrations/erpnext/api.py` `get_sync_info` | counts `Customer` and `HD Customer` rows without a link, only if ERPNext is installed on the site | in bridge mode returns bridge status and never reads `Customer`; unchanged when the mode is unset |
| `/api/method/helpdesk.integrations.erpnext.api.sync_hd_erpnext_customers` | POST | same file, `sync_hd_erpnext_customers` | enqueues `sync_all_customers`, which reads `get_all("Customer")` and inserts both sides | in bridge mode enqueues a paged pull from the bridge API and writes only `HD Customer`; unchanged when the mode is unset |

### 7. Endpoints created

| Route | Method | File and function | Inputs | Output | Who may call |
| --- | --- | --- | --- | --- | --- |
| `/api/method/nxerp.bridge.v1.customer_context` | GET | `apps/nxerp_platform/nxerp/bridge/v1.py` `customer_context` | `customer` | DTO version 1 | token of a user with role `NXERP Bridge Reader` (service user `svc-helpdesk`); 60 calls per minute; hidden on public hosts |
| `/api/method/nxerp.bridge.v1.list_customers` | GET | same file, `list_customers` | `modified_since`, `after`, `limit` (max 200) | `{api_version, customers, next}` | same |
| `/api/method/helpdesk.integrations.erpnext.events.receive_customer_event` | POST | `apps/helpdesk/helpdesk/integrations/erpnext/events.py` `receive_customer_event` | Webhook JSON body; headers `X-NXERP-Event`, `X-Frappe-Webhook-Signature` | `{ok: true}` | token of a user with role `NXERP Bridge Receiver` (service user `svc-erp`) and a valid HMAC; hidden on public hosts |

### 8. Config and infrastructure, verification, rollback

**Config and infrastructure:** site config `nxerp_bridge_mode`; Peer record `erpnext` on `hd` (internal URL, keys, webhook secret); service users `svc-helpdesk` (on `erp`) and `svc-erp` (on `hd`) with API keys; three Webhook records on `erp`; `nxerp-api` network (Phase 2).
**How to verify the phase worked:** both suites pass with the mode unset; with it set the fake-customer test passes end to end; T9 and T10 pass; contract test green; `Webhook Request Log` shows successful deliveries.
**How to roll back:** unset `nxerp_bridge_mode` on both sites (legacy behaviour returns because the legacy code and hooks were kept); disable the three Webhooks; disable the service users; revert the code. Reverting code does not reverse data: customers mirrored into `HD Customer` and entries in the Webhook Request Log stay.

---

## Phase 5: Migration, cutover, cleanup and the restricted database tier

### 1. Goal, completion criteria and risks

**Goal:** move Helpdesk and the identity data out of the live site without losing or changing records, prove it twice on a restored copy first, cut over in a short freeze window, keep a real way back until a decision point, then clean up and put ERPNext on its own restricted database instance.

| Done when | Evidence |
| --- | --- |
| Two consecutive clean rehearsals on a restored, neutralised copy, each with timings and a passing reconciliation report | `docs/architecture-isolation/rehearsal-<n>.md` (NEW, you fill) |
| The delta export and import rehearsed: tickets created on `hd` after cutover replayed into the source with zero loss | rehearsal report section "rollback" |
| Cutover done: `hd` and `id` serve users; the source site still holds everything | reconciliation report; health checks |
| Decision point D recorded, RP-final restore drill passed, Helpdesk removed from the old site | signed entry in `docs/architecture-isolation/decision-point.md` (NEW) |
| ERPNext data restored into the `erp` stack on the restricted instance and live | tests T1 to T6 on production hosts; `healthcheck.sh` |
| Legacy in-process sync code removed in a separate change **after D** | merged PR `phase-5/retire-legacy-sync` |

**Risks:** `bench uninstall-app` on a restored copy may fail or leave rows (UNVERIFIED until rehearsed); ERP personal data may remain in Helpdesk's core tables (Contact, Communication, File); a clone can email real people if it is not neutralised; two mailbox pollers create duplicate tickets; naming-series collisions on rollback; ERP is finance data, so its own move needs its own freeze and restore point.

### 2. Prompt to paste into Claude Code

```prompt
OBJECTIVE
Phase 5 of the NXERP isolation plan: write the migration, rollback and cleanup tooling and runbooks. Build and test everything on dev data only; never run it against production. Branch: phase-5/cutover-tooling (from the branch containing Phases 1-4, or the current branch). The removal of legacy sync code goes on a SEPARATE branch phase-5/retire-legacy-sync that must NOT be merged before the decision point; create it, commit the removal, and leave it unmerged.

SAFETY (applies to everything below)
- Work on a NEW git branch off the current branch (name given below). Never push, merge, force-push or rewrite history.
- Never connect to or change production, and never run `bench migrate`, `bench restore`, `bench backup` or schema changes against any shared or live database. Database work only on a throwaway dev site or a restored COPY that you state in writing before touching it.
- Never print, log or commit secrets (passwords, tokens, site_config.json values, encryption_key). Use [REDACTED]; report key NAMES and paths only.
- Use fake data such as user@example.test. Do not copy customer or employee personal data into files.
- Do not claim anything works unless you ran it and saw it work; quote the command and redacted output. Label statements FACT, EVIDENCE, JUDGMENT or UNRESOLVED.
- Do NOT stop to ask for approval. If a human must do something (servers, DNS, certificates, production backups, secret storage, maintenance windows), write it under a heading USER-ACTION-REQUIRED in the phase document, mark the dependent checks UNVERIFIED with the exact command, and continue.
- Follow CLAUDE.md: tabs in Python, ruff config in pyproject.toml, small commits "type: summary", every patch idempotent and listed in patches.txt, update docs/PROGRESS.md.
- Commit message trailer: Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>

READ FIRST
1. CLAUDE.md, docs/PROGRESS.md, docs/architecture-isolation/NXERP_Isolation_Blueprint.md (Section 6; Phases 1-5; Appendix)
2. deploy/scripts/backup.sh, restore.sh, migrate.sh, rollback.sh, healthcheck.sh, lib.sh, stack.sh (Phase 2); deploy/docker/compose/isolated/ (Phase 2); docs/runbooks/migration-planning.md, backup-restore.md, rollback.md
3. apps/nxerp_platform/nxerp/federation/, bridge/ (Phases 3-4), migration.py (existing grant dry-run tool; do not break it), audit.py
4. apps/helpdesk/helpdesk/hooks.py (lines 25-28 after_migrate search build; 77-125 doc_events), apps/helpdesk/helpdesk/integrations/erpnext/ (to be retired after D), apps/helpdesk/helpdesk/patches.txt
5. In the bench (apps/frappe): frappe/commands/site.py (uninstall-app, remove-from-installed-apps), frappe/installer.py (remove_app), frappe/utils/password.py and the __Auth DocType (how password hashes, API secrets and 2FA secrets are stored) so the identity copy preserves logins and 2FA

DELIVERABLES (exact)
1. apps/nxerp_platform/nxerp/cutover.py (NEW; flat module like migration.py; functions run with `bench --site <site> execute nxerp.cutover.<fn> --kwargs '<json>'`, all idempotent, all refuse to run unless site config has nxerp_cutover_allowed = 1, which a human sets deliberately):
   - identity_export(path): writes User, Has Role, Role, Role Profile, User Social Login, and the User rows of __Auth (hashes and 2FA secrets) to a mode-600 file; never logs values.
   - identity_import(path): idempotent upsert on the identity site; refuses to overwrite a different Administrator password; counts only in logs.
   - prune_helpdesk_site(): after erpnext and payments are uninstalled from the cloned site, remove core rows that belong only to ERP documents (Communication, Comment, ToDo, File, Version, Dynamic Link, Contact, Tag Link whose reference/attached DocType is not an HD or core-shared one) using an explicit allowlist of HD DocTypes read from Module Def; dry-run by default (--kwargs dry_run=0 to apply); writes counts per table.
   - reconcile(snapshot_path, mode): mode "snapshot" writes per-DocType counts, name-set hashes, File SHA-256 manifest and Communication message_id set for the Helpdesk DocTypes and core rows attached to them; mode "compare" compares two snapshots and writes a PASS/FAIL markdown report with zero tolerance except SLA status (one cycle). No personal data in the report (counts and hashes only).
   - reserve_naming_series_offset(offset): bump HD Ticket's naming series so new tickets on hd cannot collide with the source after rollback.
   - delta_export(since, path) and delta_import(path): export every Helpdesk DocType plus Communication, File (rows and files), Comment, ToDo created or modified after `since`; import into the source with conflict policy "skip identical, report different, never overwrite".
2. deploy/scripts/cutover.sh (NEW; same style as restore.sh: requires --yes for anything destructive, never prints secrets, reuses lib.sh): subcommands freeze, unfreeze, backup-source, clone-hd <backup-dir>, build-id, reconcile, delta-export --since T, delta-import <bundle>, finalize-erp --rp-final <path> (uninstall helpdesk and telephony from the OLD site only when the RP-final path exists and is verified), move-erp <backup-dir> (restore into the erp stack and run reconcile). `freeze` sets maintenance_mode on the source, records and disables incoming Email Accounts, waits for the Email Queue to drain (timeout), prints the freeze timestamp T0. `clone-hd` restores the backup into the hd stack site, runs `bench uninstall-app` for erpnext and payments, runs prune_helpdesk_site, reserve_naming_series_offset, migrate, search index rebuild, and leaves the scheduler DISABLED and inbound email DISABLED until a human enables them.
3. deploy/docker/compose/isolated/legacy-erp.override.yaml (NEW): a compose override that attaches the OLD staging-like backend to the external network nxerp-api with the alias erp-backend, so hd and id can reach the old site as the interim erp site. Do not edit the old compose file.
4. deploy/docker/compose/isolated/edge/nginx.conf.template: add an optional server block for ${NXERP_LEGACY_HOST} that answers 301 for /helpdesk/ and /helpdesk/<path> to https://hd.${NXERP_DOMAIN}/helpdesk/<path> (query kept) and proxies everything else to the old backend.
5. deploy/scripts/healthcheck.sh: no change needed beyond NXERP_EXPECT_APPS per stack (done in stack.sh); confirm and say so.
6. .github/workflows/deploy-staging.yml and deploy-production.yml: read them fully first; add an input `stack` (id, erp, hd, db, edge) that selects the env file and compose project through deploy/scripts/stack.sh; keep the existing behaviour as the default; do not run or enable anything.
7. apps/nxerp_platform/nxerp/tests/test_cutover.py (NEW): fake data only: identity round-trip keeps a password check and a 2FA flag working and logs no secrets; prune dry-run changes nothing and apply removes only ERP-attached rows; reconcile detects a missing row, a changed file hash and a duplicate message_id; delta import reports conflicts and never overwrites; refuses to run without nxerp_cutover_allowed.
8. Runbooks (NEW): docs/runbooks/isolation-cutover.md (the step list in this blueprint, with commands) and docs/runbooks/isolation-rollback.md (the rollback table, decision point D, restore points RP0 RP1 RP2 RP-final RP-erp). Update docs/architecture/overview.md (one site -> one identity, one stack per app), docs/architecture/adding-an-app.md (stack-template procedure), docs/adr/ADR-008-application-isolation.md (status Accepted only if a human has accepted it; otherwise leave Proposed and say so), docs/PROGRESS.md.
9. On branch phase-5/retire-legacy-sync only: remove the legacy hooks (hooks.py doc_events for Customer, User Permission, DocShare), the legacy handlers and mirror_sync.py, the HD Customer writes to Customer, and the same-site `should_sync` path; keep bridge mode as the only mode; update tests.

TESTS TO RUN (dev site only)
- bench --site <dev-site> run-tests --app nxerp (including test_cutover.py) and the Helpdesk suite; ruff, ruff format --check, bandit if used, bash -n and shellcheck on cutover.sh, python -I scripts/check_architecture.py.
- With Docker on a DEV machine: create the three stacks with fake data (user@example.test), run cutover.sh through freeze, clone-hd, build-id, reconcile, delta-export, delta-import, unfreeze, and quote the output. Record in docs/architecture-isolation/rehearsal-dev.md what failed (for example uninstall-app problems) and how the prune script handles it.
- If Docker is unavailable, mark every one of these UNVERIFIED with exact commands.

USER-ACTION-REQUIRED (write docs/architecture-isolation/phase-5-user-actions.md): the rehearsals on a restored production copy, the announcement and maintenance window, the production cutover, the canary, opening to customers, monitoring, the decision point D, RP-final, finalize-erp, and move-erp. Use the blueprint's Phase 5 section 3.

DO NOT WAIT FOR APPROVAL. Report files, test output (redacted), what the rehearsal tooling could not prove, UNVERIFIED items.
```

### 3. What I must do myself

This phase needs real windows and real data, so it is long. Do **not** start Step 5.4 until Steps 5.1 to 5.3 are complete and signed off. Replace `<...>`. Everything in 5.1 and 5.2 happens on a **scratch machine** with a restored, neutralised copy.

#### Step 5.1 Build the rehearsal environment

You need the three stacks and the database tier on the scratch machine, using throwaway names. Names ending in `.localhost` resolve to your own machine, so no DNS is needed.

```
# repeat Phase 2 steps 2.4 to 2.7 on the scratch machine with domain "localhost" and fresh secrets, then:
deploy/scripts/stack.sh db up
docker network create nxerp-api
for s in id hd; do deploy/scripts/stack.sh $s create-site; deploy/scripts/stack.sh $s up; done
deploy/scripts/stack.sh edge up
# the OLD single-site stack, restored from the production backup copy, runs as in Phase 1 steps 1.4 to 1.6 (project nxerp-scratch), then:
export NXERP_CUTOVER_SOURCE_PROJECT=nxerp-scratch
```

**Expected:** all projects running; `curl -s http://id.localhost:8080/api/method/ping` returns `pong`. **Check:** `docker compose ls`. **Undo:** `NXERP_ALLOW_DESTROY=1 deploy/scripts/stack.sh <stack> down -v` for each rehearsal stack (never for production).
Also run Step 1.6 (neutralise) on the restored source: mute emails, disable scheduler, disable Email Accounts and Webhooks. **Never skip it.**

#### Step 5.2 Rehearse the whole cutover, twice

Allow the tools to run on the scratch sites only (this deliberate switch keeps them from running anywhere by accident):

```
deploy/scripts/stack.sh hd bench set-config nxerp_cutover_allowed 1
deploy/scripts/stack.sh id bench set-config nxerp_cutover_allowed 1
date -u +%FT%TZ       # write the start time down
deploy/scripts/cutover.sh freeze --yes
deploy/scripts/cutover.sh backup-source --yes                      # prints RP0 path
deploy/scripts/cutover.sh clone-hd --yes <RP0 path>
deploy/scripts/cutover.sh build-id --yes
deploy/scripts/cutover.sh reconcile
date -u +%FT%TZ       # write the end time down
```

**Expected:** every command exits 0; `reconcile` prints a report path with `RESULT: PASS`. **Check:** open the report: counts per Helpdesk DocType, `Communication` by ticket, file hashes and message ids all equal; ERP counts on the source unchanged. Then run T1 to T8 from Section 3.3 against the rehearsal stacks, and sign in as a seeded fake user at `http://id.localhost:8080` to confirm single sign-on and 2FA. Then rehearse the way back:

```
# create two fake tickets on hd, then:
deploy/scripts/cutover.sh delta-export --since <T0> --yes          # prints a bundle path
deploy/scripts/cutover.sh delta-import --yes <bundle path>        # into the source site
deploy/scripts/cutover.sh unfreeze --yes
```

**Expected:** the delta reports 2 tickets imported, 0 conflicts. **Check:** both tickets exist on the source with their communications. Write the elapsed freeze time in `docs/architecture-isolation/rehearsal-1.md`. **Undo:** destroy the rehearsal stacks (Step 5.1) and start again from a fresh restore. **Pass rule:** two consecutive runs with PASS, no manual fixes, and a freeze time you can accept (assumption A6: 2 hours).

#### Step 5.3 Prepare the production window (T-7 days to T-1 day)

1. Announce the window to users and customers' account managers: when, how long, what changes (sign in again at one address; ticket links keep working).
2. One day before, lower the DNS TTL (the time resolvers keep an answer) of `hd.<domain>` and the old host name to 300 seconds at your DNS provider so a switch takes effect in minutes.
3. Check disk space on the host: `df -h` (you need room for the backup, the restore and the clone; at least three times the database size).
4. Run Phase 1's restore drill again on the newest production backup.
5. Create the production stacks (Phase 2 steps 2.4 to 2.7 with real passwords), create sites `id` and `hd` only; leave `erp` stack stopped for now.
6. Attach the old site as the interim ERP app site: `docker compose -p <old project> -f deploy/docker/compose/staging-like/compose.yaml -f deploy/docker/compose/isolated/legacy-erp.override.yaml up -d backend` and set on the old site `nxerp_site_role app`, `nxerp_bridge_mode 1`, a Peer origin for `erpnext` that points at the old host, a Social Login Key to `id` (Phase 3 steps 3.3 to 3.6; **leave local login enabled** on the old site until Step 5.9). **Check:** from the `hd` backend, `curl -s -H 'X-Frappe-Site-Name: <old site>' http://erp-backend:8000/api/method/ping` returns `pong`. **Undo:** recreate the old backend without the override file.

**Expected:** all checks green. **Do not proceed** if any check is red.

#### Step 5.4 Cutover day: freeze, back up, build

Do this in order. If a step fails, stop and follow the rollback table in Section 6 (or Step 5.10).

```
date -u +%FT%TZ                                        # T0 candidate; write it down
deploy/scripts/cutover.sh freeze --yes                  # prints T0
deploy/scripts/cutover.sh backup-source --yes           # RP0; copy it off the host and encrypt it (age)
deploy/scripts/stack.sh hd bench set-config nxerp_cutover_allowed 1
deploy/scripts/stack.sh id bench set-config nxerp_cutover_allowed 1
deploy/scripts/cutover.sh clone-hd --yes <RP0 path>
deploy/scripts/cutover.sh build-id --yes
deploy/scripts/cutover.sh reconcile
```

**Expected:** each exits 0; the reconcile report says `RESULT: PASS`. **Check:** open the report. If it says FAIL, do **not** continue: go to Step 5.10 (abort and roll back), which for this stage is only "unfreeze".
**Undo for this step:** `deploy/scripts/cutover.sh unfreeze --yes`; users are back on the old site and nothing changed there.

#### Step 5.5 Canary: agents only

The scheduler and inbound email on `hd` are still off, and the customer portal is not announced yet.

1. Point `hd.<domain>` at the new edge (it already does after Phase 2; confirm `curl -s https://hd.<domain>/api/method/ping`).
2. Give the canary agents (3 to 5 people) their Helpdesk grant on `id` if it is not copied; they sign in at `https://id.<domain>`, open Helpdesk, open five existing tickets, reply to one internal test ticket, and open an ERP customer from the ERPNext tile.
3. Compare 10 random tickets with the old site (open both).

**Expected:** history, attachments and comments match; sign-in needs one password. **Check:** support lead signs off in writing. **Undo:** `deploy/scripts/cutover.sh unfreeze --yes` and tell the agents to use the old address; replay any internal canary writes by hand.

#### Step 5.6 Open to customers

```
deploy/scripts/stack.sh hd bench enable-scheduler
# enable ONE mailbox poller only: on hd, enable the incoming Email Account(s) that the old site had enabled (Desk > Email Account);
# the old site's incoming accounts stay disabled (cutover.sh freeze recorded and disabled them).
# add the redirect from the old host: put NXERP_LEGACY_HOST=<old host name> in deploy/env/isolated/edge.env, then reload the edge
deploy/scripts/stack.sh edge up
```

**Expected:** customers who open an old `/helpdesk/...` link are redirected to `hd.<domain>`. **Check:** send a test email to the support address; one ticket appears on `hd` and none on the old site; run `cutover.sh reconcile` for duplicates. **Undo:** disable the incoming account on `hd`, re-enable it on the old site, `deploy/scripts/cutover.sh delta-export` then `delta-import` (the rollback table), unfreeze.

#### Step 5.7 Watch for 48 hours

Check the signals in Section 3 and `docs/architecture-isolation/04-proof-and-validation.md`: grant drift reconcile, Webhook Request Log failures, gate denials, failed database authentications, backup age. Take a daily encrypted backup of `hd` and `id`. **Expected:** no failures. **Undo:** none.

#### Step 5.8 Decision point D

D is the earlier of seven days after Step 5.6 or your written sign-off after one full business cycle. Before D: take RP-final (encrypted backups of `hd`, `id` and the old site) and restore them once on the scratch machine to prove they open. Write the decision in `docs/architecture-isolation/decision-point.md` with the date, the people who agreed, and the RP-final paths. **After D you cannot roll back** (Helpdesk will be removed from the old site). **Expected:** signed entry. **Undo:** none after Step 5.9.

#### Step 5.9 Finalise the ERPNext side, then move it

1. Remove Helpdesk and telephony from the old site (destructive, needs the RP-final path):

```
deploy/scripts/cutover.sh finalize-erp --yes --rp-final <RP-final path>
```

2. Merge the branch `phase-5/retire-legacy-sync` (legacy in-process sync code), deploy, and re-run the Helpdesk and nxerp suites in CI.
3. Move ERPNext onto its restricted instance (its own freeze, because it is finance data): announce a window; `cutover.sh freeze --yes` on the old site; `cutover.sh backup-source --yes` (RP-erp, encrypt, copy off host); start the `erp` stack (`deploy/scripts/stack.sh erp up`); `deploy/scripts/cutover.sh move-erp --yes <RP-erp path>`; run `reconcile`, T1 to T6 on the production hosts, and an accounting spot check (trial balance and ten invoices equal on both sides); point `erp.<domain>` at the new stack; set `disable_user_pass_login` on `erp` only after an SSO test (Phase 3 step 3.8).
4. Stop (do not delete) the old stack: `docker compose -p <old project> stop`. Keep it and RP-erp for 30 days.

**Expected:** ERP users sign in through `id`; reports match. **Check:** the accountant signs off in writing. **Undo (until you delete the old stack):** `docker compose -p <old project> start`, point `erp.<domain>` back, replay the delta by hand from the new `erp` site (finance records: re-enter, do not import); this is why the old stack is kept for 30 days.

#### Step 5.10 Abort and rollback (any time before D)

Follow the rollback table in Section 6, row by row. In short: before the canary, `unfreeze`; after the canary opened, `delta-export` from `hd`, `delta-import` into the source, re-enable the source's mailbox, point the edge back, `unfreeze`. **Expected:** users back on the old site with no lost tickets. **Check:** run `reconcile` in compare mode between the source and the delta. **After D:** there is no rollback; restore the RP-final backups as disaster recovery only.

### 4. Files changed

| Path | What changes | Why |
| --- | --- | --- |
| `deploy/docker/compose/isolated/edge/nginx.conf.template` | optional legacy-host server block, `/helpdesk/` 301 | old links keep working |
| `.github/workflows/deploy-staging.yml`, `deploy-production.yml` | new `stack` input (default keeps today's behaviour) | deploy per stack |
| `docs/architecture/overview.md` (line 14 and 177 statements), `docs/architecture/adding-an-app.md`, `docs/adr/ADR-008-application-isolation.md`, `docs/PROGRESS.md` | describe the new topology | accuracy |
| On `phase-5/retire-legacy-sync` only: `apps/helpdesk/helpdesk/hooks.py` (lines 82-100), `apps/helpdesk/helpdesk/integrations/erpnext/*.py`, `apps/helpdesk/helpdesk/helpdesk/doctype/hd_customer/hd_customer.py`, Helpdesk tests | remove the legacy in-process sync | after D it has no purpose and is the cross-app coupling |

### 5. Files added

| Path | Purpose |
| --- | --- |
| `apps/nxerp_platform/nxerp/cutover.py` | identity copy, prune, reconcile, naming-series offset, delta export and import (NEW) |
| `apps/nxerp_platform/nxerp/tests/test_cutover.py` | tests with fake data (NEW) |
| `deploy/scripts/cutover.sh` | operator interface: freeze, clone, build, reconcile, delta, finalize, move (NEW) |
| `deploy/docker/compose/isolated/legacy-erp.override.yaml` | attaches the old backend to `nxerp-api` as `erp-backend` (NEW) |
| `docs/runbooks/isolation-cutover.md`, `isolation-rollback.md` | runbooks (NEW) |
| `docs/architecture-isolation/phase-5-user-actions.md`, `docs/architecture-isolation/rehearsal-dev.md`, `docs/architecture-isolation/rehearsal-1.md`, `docs/architecture-isolation/rehearsal-2.md`, `docs/architecture-isolation/decision-point.md` | human checklist and records (NEW) |

### 6. Endpoints modified

| Route | Method | File and function | Old behaviour | New behaviour |
| --- | --- | --- | --- | --- |
| `/helpdesk/` and `/helpdesk/<path>` on the **old host** | GET | `deploy/docker/compose/isolated/edge/nginx.conf.template` (legacy server block) | served by the old site | `301` to `https://hd.<domain>/helpdesk/<path>` (query kept) |
| `/desk/*`, `/login`, `/nxerp/*` on the old host | any | same file | served by the old site | unchanged (proxied) until Step 5.9 moves ERP |

No application endpoint changes in this phase; the Helpdesk endpoints `get_sync_info` and `sync_hd_erpnext_customers` lose their legacy branch on `phase-5/retire-legacy-sync`.

### 7. Endpoints created

None. The tools are bench-run functions (`nxerp.cutover.*`) and shell commands, not HTTP routes.

### 8. Config and infrastructure, verification, rollback

**Config and infrastructure:** site config `nxerp_cutover_allowed` (set only during rehearsals and the window, then removed); the compose override attaching the old backend to `nxerp-api`; DNS TTL lowered then restored; an edge legacy-host block; restore points RP0, RP1, RP2, RP-final, RP-erp (encrypted, off-host); the `erp` stack started on the restricted instance; the old stack stopped and kept 30 days.
**How to verify the phase worked:** two clean rehearsals; production reconciliation `PASS`; Helpdesk counts, attachments and thread order match; ERP counts unchanged before M6 and equal after M6; T1 to T6 pass on production hosts; SSO works for ERP and Helpdesk users; D recorded; the legacy-sync branch merged and CI green.
**How to roll back:** the rollback table in Section 6 and Step 5.10: before the canary opens, unfreeze (nothing lost); between the canary and D, delta-export from `hd`, delta-import into the source, point the edge back; after D, **no rollback** (forward-fix; restore RP-final only as disaster recovery). **Reverting code does not reverse database changes:** a code revert leaves `hd`, `id` and any removed Helpdesk tables as they are. For M6, restart the old ERP stack and point `erp.<domain>` back within 30 days.

---

# Appendix. Unverified items and the command to check each

Run on a **throwaway dev site or restored copy**, never production (except U1, which is a read-only listing on the host by you). `<site>` is the dev site. `S` below means `docker compose -p <project> --env-file <env> -f <compose> exec -T backend bash -lc 'cd /home/frappe/frappe-bench && bench --site <site> mariadb'` (Phase 1 step 1.6 defines it); the SQL is fed through standard input so backticks stay literal.

| ID | Item | Command | What the answer decides |
| --- | --- | --- | --- |
| U1 | How many sites production runs | on the production host, read-only: `ls <bench>/sites` and `docker compose ls` | scope of Phase 5 (assumption A1) |
| U2 | Apps on the site | `bench --site <site> list-apps` | H1 confirmed at runtime |
| U3 | DocTypes (and so tables) per owning app | run SQL block U3 below | the real table-by-app inventory |
| U4 | Grants of the live account and all accounts (expect one account with `ALL PRIVILEGES` on its own database; flag any global grant, host `%`, `GRANT OPTION`) | run SQL block U4 below | whether the account is broader than designed |
| U5 | Cross-app Link and Table fields (Frappe adds no SQL foreign keys, so use DocField; repeat the query for Custom Field) | run SQL block U5 below | the measured coupling matrix |
| U6 | Does ERPNext read Helpdesk data | `grep -rn "HD Ticket\|HD Customer\|from helpdesk\|import helpdesk" <bench>/apps/erpnext --include=*.py \| head` (expect nothing) | hidden reverse coupling |
| U7 | Do sessions live in Redis cache | `grep -n "redis\|cache" <bench>/apps/frappe/frappe/sessions.py \| head -40` | residual risk of sites sharing Redis |
| U8 | Can login claims map roles | `grep -n "role" <bench>/apps/frappe/frappe/utils/oauth.py \| head -40` and the Phase 3 spike | whether provisioning is the only way to carry grants |
| U9 | `__Auth` layout (hashes, 2FA secrets, API secrets): prints counts, no values | run SQL block U9 below | whether the identity copy preserves logins and 2FA |
| U10 | `uninstall-app` on a restored copy | `bench --site <scratch hd site> uninstall-app erpnext` on the neutralised scratch copy, then U3 again | migration feasibility |
| U11 | Identity-only copy keeps logins | rehearsal Step 5.2 (a seeded fake user signs in at `id`, 2FA user is prompted) | no forced password reset |
| U12 | One image serves three stacks | on a stack where Helpdesk is not installed: `bench --site <erp site> console`, then `[a for a in frappe.get_hooks("doc_events") if "helpdesk" in str(frappe.get_hooks("doc_events").get(a))]` (expect empty) | whether Phase 2 needs per-stack images |
| U13 | Query Report or Server Script SQL reaches any table (Part 1 row 14) | on a dev site, as a System Manager create a Query Report with `SELECT name FROM tabUser LIMIT 1` | whether report authors are a data-exposure path |
| U14 | MariaDB TLS between a stack and its database | Frappe v16.53.0 `db_ssl_ca` handling: `grep -n "ssl" <bench>/apps/frappe/frappe/database/mariadb/database.py` | whether `REQUIRE SSL` can be enforced for app accounts |

SQL blocks (feed each one through `S`, for example `S <<'SQL'` followed by the block and a line `SQL`; the quoted `SQL` marker keeps the backticks literal):

```
-- U3
SELECT m.app_name, COUNT(*) AS doctypes
FROM tabDocType d JOIN `tabModule Def` m ON m.name = d.module
WHERE d.issingle = 0 AND d.is_virtual = 0
GROUP BY m.app_name;

-- U4
SHOW GRANTS FOR CURRENT_USER;
SELECT user, host FROM mysql.user;

-- U5
SELECT mf.app_name AS from_app, mt.app_name AS to_app, COUNT(*) AS fields
FROM tabDocField f
JOIN tabDocType d ON d.name = f.parent
JOIN `tabModule Def` mf ON mf.name = d.module
JOIN tabDocType t ON t.name = f.options
JOIN `tabModule Def` mt ON mt.name = t.module
WHERE f.fieldtype IN ('Link', 'Table', 'Table MultiSelect') AND mf.app_name <> mt.app_name
GROUP BY 1, 2;

-- U9
SELECT doctype, fieldname, COUNT(*) AS rows_found FROM __Auth GROUP BY 1, 2;
```
