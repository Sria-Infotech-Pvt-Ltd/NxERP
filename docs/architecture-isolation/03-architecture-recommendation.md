# 03 Architecture recommendation

Status: proposal for owner review. Nothing here is implemented. Labels: FACT / EVIDENCE / JUDGMENT / ASSUMPTION as in 02. Requirement IDs: R1 each app owns and accesses only its own data; R2 an app compromise does not expose another app's data; R3 one working login and role-based app access stay unchanged for users; R4 the platform stays one product; R5 adding an app stays cheap (CLAUDE.md).

## 1. Decision (JUDGMENT)

**A bench-per-app, site-per-app design with a dedicated identity site, default-deny networks, and database instances grouped in two sensitivity tiers.**

| Unit | Contents | DB | Tier |
| --- | --- | --- | --- |
| `id` stack | `nxerp` platform app only: `/login`, launcher, router, grants, OAuth provider. **No business data.** | own DB and user | standard |
| `erp` stack | frappe, payments, erpnext, nxerp (gate only) | own DB and user | **restricted** (own MariaDB instance) |
| `hd` stack | frappe, telephony, helpdesk, nxerp (gate only) | own DB and user | standard (shares an instance with `id`, separate users) |
| Future apps | one stack each | one DB and user each | by the promotion rule (section 5) |

Each stack has its own containers (backend, websocket, worker, scheduler), its own Redis cache and queue, its own `sites/` volume and secrets, and its own network. Apps never share a table, view, or cross-database grant (R1, R2).

## 2. Why this and not less or more

| Choice | Reason | Requirement | Evidence |
| --- | --- | --- | --- |
| Site per app | Frappe creates one DB user per site with database-level grants only, so MariaDB itself blocks cross-app table access | R1, R2 | 02 S1 |
| **Bench per app**, not just site per app | Sites on one bench share workers, Redis, the scheduler process, `common_site_config.json` and the `sites/` volume that holds every site's credentials | R2 | 02 S3 |
| Identity site with no business data | Per-site `User` tables would otherwise force per-app credentials (CLAUDE.md forbids them) and a compromised app site must not be able to mint access to other apps | R3 | 01 section 1.3; 02 H5 |
| Two DB tiers | Finance and future HR data should not share a DB server, root credential or noisy-neighbour budget with the internet-facing app | R2 | 02 S11 (bridge model) |
| Frappe built-ins only | OAuth provider, Social Login Key, Webhook with HMAC, REST tokens, `disable_user_pass_login` all exist in v16.53.0 | R5 | 02 S4 to S6 |

## 3. Component and boundary diagram

```mermaid
flowchart LR
  user([Browser / customer / agent]) --> edge
  subgraph edge_zone[Edge network]
    edge[nginx edge proxy<br/>host routing, TLS by host]
  end
  edge -->|id.host| idb
  edge -->|erp.host| erpb
  edge -->|hd.host| hdb

  subgraph ID[stack: id  net-id]
    idb[backend + worker + scheduler<br/>nxerp platform app]
    idr[(redis id)]
    idb --- idr
  end
  subgraph ERP[stack: erp  net-erp  RESTRICTED]
    erpb[backend + worker + scheduler<br/>frappe + erpnext + nxerp gate]
    erpr[(redis erp)]
    erpb --- erpr
  end
  subgraph HD[stack: hd  net-hd]
    hdb[backend + worker + scheduler<br/>frappe + telephony + helpdesk + nxerp gate]
    hdr[(redis hd)]
    hdb --- hdr
  end

  subgraph DBS[DB instance: standard]
    dbid[(db_id  user_id)]
    dbhd[(db_hd  user_hd)]
  end
  subgraph DBR[DB instance: restricted]
    dberp[(db_erp  user_erp)]
  end
  idb --- dbid
  hdb --- dbhd
  erpb --- dberp

  idb -. "provision grants (scoped token, push)" .-> erpb
  idb -. "provision grants (scoped token, push)" .-> hdb
  hdb -. "customer context: GET, read-only token, net-api" .-> erpb
  erpb -. "customer events: signed webhook" .-> hdb
```

Boundary rules (all JUDGMENT, each enforceable and testable in 04):

| Rule | Control |
| --- | --- |
| A stack can reach only its own DB | the DB's network is attached to that stack only; user host-scoped (`--mariadb-user-host-login-scope`); `REQUIRE SSL`; `MAX_USER_CONNECTIONS` |
| No stack holds a DB root credential at runtime | root password exists only in a one-shot provisioning job; never in a long-running container (today the dev `bench` container holds it, `compose/dev/compose.yaml:39`) |
| Apps talk only through two named channels | `net-api` carries only app-to-app HTTPS to the peer's backend; no peer DB, Redis or worker port is routable |
| Browsers reach only the edge | only the edge proxy publishes a port (already true: `compose/staging-like/compose.yaml:132`) |
| Secrets are per stack | each stack has its own `common_site_config.json` and `sites/` volume; no volume is mounted in two stacks |

## 4. Data ownership and exchange

| Data | Owner | Others may |
| --- | --- | --- |
| Users, passwords, 2FA secrets, app grants (`NXERP Access: *` roles) | `id` | receive a **provisioned copy** of the user (name, email, enabled) and the per-app grant; never the password hash |
| Customer master, invoices, payments, HR | `erp` | Helpdesk reads a **versioned minimal DTO** over a read-only API; no writes |
| Tickets, agents, SLAs, KB, HD Customer mirror | `hd` | nobody |
| Business roles inside an app (`Agent`, `Sales User`, ...) | each app's own administrators | `id` does not manage them (DECISION Q5) |
| Customer (portal) identities | `id` (ASSUMPTION Q7: one identity per person, so customers log in at `id` too and are provisioned to `hd` only; `id` then holds customer personal data and must be classified accordingly) | `hd` receives name, email, enabled flag |

Exchange rules: versioned APIs or signed events only; scoped, read-only service credentials per consumer; **no shared tables, views, or cross-database grants**.

### 4.1 Data flow: a Helpdesk request that needs customer context

```mermaid
sequenceDiagram
  autonumber
  participant A as Agent browser
  participant H as hd backend
  participant HR as hd redis
  participant E as erp backend
  A->>H: open ticket T (session cookie, issued after id login)
  H->>H: nxerp gate: enabled user with Helpdesk grant? else 403
  H->>H: read HD Customer mirror (local DB)
  alt context needed (credit hold, open invoices)
    H->>HR: cache hit? (TTL 5 min)
    HR-->>H: miss
    H->>E: GET /api/method/nxerp.bridge.v1.customer_context?customer=ID<br/>token: svc-hd (read-only role)
    E->>E: validate token, rate limit, audit log, return minimal DTO
    E-->>H: {customer_id, status, credit_hold, open_invoice_count}
    H->>HR: store
  else ERP down or token revoked
    H-->>A: render mirror data only + "context unavailable"
  end
  H-->>A: ticket + context
```

Today's equivalent writes both ways through in-process hooks (`hooks.py:82-100`). Under this design the write path HD to ERPNext (D2, D4, D5) is **removed**, not ported.

### 4.2 Login and grants (the minimum change that keeps today's behaviour)

1. The user logs in once at `id` (Frappe `/login`, unchanged). The post-login router (`/nxerp/go`) and launcher (`/nxerp/apps`) run on `id`.
2. The tile for an app links to that app's origin. The app site has a `Social Login Key` of provider "Frappe" pointing to `id` and `disable_user_pass_login = 1`. The user returns signed in with no second prompt while `id` holds a session (SSO).
3. A grant (`NXERP Access: <App>` on `id`) triggers provisioning: `id` pushes the user (create or enable) to that app's site with a token scoped to the provisioning method. Revocation disables the user there. A nightly reconcile compares both sides and fixes drift.
4. The existing gate (`nxerp.enforcement`, `registry`, `access`) runs unchanged on each app site against that site's own users and roles. Server-side enforcement stays on the server (CLAUDE.md).
5. **Users never hold passwords on app sites.** Break-glass: one local Administrator per app site, password in the offline secret store, `disable_user_pass_login` documented in `docs/runbooks/login-recovery.md` as the lockout warning in S6.

DECISIONS for the owner (flagged, not decided): (Q5) business roles are managed per app site vs on `id`; (Q6) is the one-time cross-site redirect acceptable for the "one login" experience versus a single host with path routing (path routing is possible only if the edge maps `/helpdesk` and `/desk` to different sites; cookies are then shared across stacks, which weakens R2; **not recommended**).

## 5. Tier and promotion rules (JUDGMENT; thresholds are proposals)

| Level | Trigger to move an app up |
| --- | --- |
| Standard instance (shared DB server, own DB and user) | default |
| **Restricted instance** (own MariaDB container, own root credential, own backup job) | stores payroll, tax, bank or other regulated data; or is internet-facing **and** holds finance data; or needs a different restore point objective |
| Dedicated host or VM | a client contract or regulator requires physical separation; or a separate admin team with no shared host access; or measured resource contention that cannot be limited by cgroup limits |

## 6. Administration, backup and new-app rules

- **Admins:** each stack has its own `Administrator`; the `id` System Manager role grants nothing on app sites. DB root credentials: one per instance, held by the infrastructure owner role, not by app developers.
- **Backups:** `bench backup` per site (not per bench), per-site schedule, **encrypted** with a per-stack key (age or equivalent, 06), stored per stack. A restore drill per app is a release criterion (04).
- **Adding an app:** add a stack template (compose project, network, Redis, site, DB user) plus one `AppEntry` (`registry.py`) with its origin, then grant via `id`. No existing stack changes.
- **Schema changes:** an app migrates only its own site. App-to-app contracts are versioned (`v1`); a consumer pins a version, a provider supports `n` and `n-1`. Contract tests run in CI (04).

## 7. Failure points (diagram)

```mermaid
flowchart TD
  F1[id down] -->|new logins fail; existing app sessions continue until expiry| X1[mitigate: session_expiry policy, id HA later, break-glass admin per app]
  F2[provisioning push fails] --> X2[user not yet created on app: deny by default; retry queue + nightly reconcile]
  F3[erp down] --> X3[Helpdesk shows mirror data only; no ticket loss]
  F4[bridge token leaked] --> X4[read-only DTO only; rotate token; rate limit + audit]
  F5[DB root credential leaked] --> X5[scope = one instance: why restricted tier has its own]
  F6[host or kernel compromise] --> X6[NOT PROTECTED: all stacks on that host; see section 8]
  F7[drift between id and app grants] --> X7[nightly reconcile alerts; reconcile fixes toward id]
```

## 8. What this design does NOT protect against (Gate 4)

| Not protected | Why | Residual control |
| --- | --- | --- |
| Host or container-runtime compromise (shared kernel, Docker socket) | All stacks run on one host by default (S12: namespace-style isolation is not "hard") | Dedicated host trigger in section 5; host hardening |
| Compromise of `id` | It can grant users access to every app | No business data on `id`; MFA for admins; audit of grants; break-glass per app |
| A valid user with a valid grant misusing it | Authorisation is by role | Existing Frappe permissions, audit, `nxerp` gate |
| Malicious infrastructure administrator holding DB roots or backups | Roots exist | Separate custodians, backup encryption keys held apart from backups |
| Shared upstream code (Frappe is in every stack) | A Frappe RCE exists in all stacks, but each yields only that stack's DB user | Pinned versions, upstream security runbook (`docs/runbooks/upstream-security-update.md`) |
| Resource exhaustion on a shared host or DB instance | cgroup limits are not set today | container limits, `MAX_USER_CONNECTIONS`, restricted tier |
| Backup theft | Backups include `encryption_key` (`deploy/scripts/backup.sh`) | encryption at rest, access control, drill |

## 9. Rejected alternatives

| Alternative | Why rejected | What would change the decision |
| --- | --- | --- |
| Keep one site and harden (network, secrets, backups) | Cannot meet R1/R2: one DB user reaches all tables (02 H1). Kept as **step 0** because it is cheap and needed anyway | n/a |
| Sites per app on one bench | Shares Redis, workers, `sites/` credentials (02 H2) | A measured need to save operational cost while accepting the runtime exposure |
| Separate DB users inside one Frappe site | Frappe uses a single `db_user` per connection (`frappe/__init__.py` `connect()`); no support for per-app credentials | Upstream feature |
| Cross-DB grants, views or shared tables for integration | Reintroduces the exposure (P5); forbidden by the brief | none |
| ERPNext site as identity provider (no `id` site) | One fewer stack, but couples login availability and blast radius to the finance site | Owner prefers fewer moving parts and accepts coupling |
| Full dedicated stack and host per app now | Cost and operational weight not justified by a threat model with a single organisation and no regulator mandate on record | Triggers in section 5 |
| Rewrite apps as services / Virtual DocTypes for cross-app data | Large effort; Virtual DocTypes need hand-written fetch code (02 S7) | A need for real-time cross-app joins |
| SAML or an external IdP (Keycloak) now | v16.53.0 has no native SAML (02 H5); extra service to run. `Social Login Key` already supports Keycloak later | Enterprise SSO requirement |
