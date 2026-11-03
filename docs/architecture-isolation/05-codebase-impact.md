# 05 Codebase impact

All paths were discovered in Stage 1 and 2 (see 01). "Unchanged" means no code change is needed **for the design**, not that tests need no new rows. Risk: L low, M medium, H high.

## 1. Change inventory

### Unchanged

| Item | Why it stays | Evidence |
| --- | --- | --- |
| `nxerp/enforcement.py` (auth hook, `has_permission` `*`, `permission_query_conditions` `*`) | Runs per site against that site's own users, roles and DocTypes; a DocType absent from a site is already treated as shared/ungated (`registry.py:132-144`) | 01 section 1.3 |
| `nxerp/access.py`, `guard.py` | Role-based and per-site by construction. Last-System-Manager rule becomes per-site, which is correct | `access.py:29-70`, `guard.py:168-220` |
| `nxerp/registry.py` `AppEntry` roles/`owns`/`path_prefixes` logic | Still describes what each app owns | `registry.py:19-71` |
| Frappe `/login` as the credential check | Runs on `id` only | `www/login.py:194,219` |
| Helpdesk `auth.py` (`block_endpoints` auth hook) | App-local | `apps/helpdesk/helpdesk/auth.py:5-105` |
| Helpdesk Frappe-core coupling (D8, D9) | Valid inside the `hd` site, which has its own core tables | 01 section 2 |
| `scripts/check_architecture.py` rules (apps never import each other) | Still the right static guard | ADR-005 |

### Adapt

| Item | Change | Risk |
| --- | --- | --- |
| `nxerp/registry.py:109-112` ("installed" = `frappe.get_installed_apps()`) | On `id`, an app is *registered* but not installed. Add an optional `origin` to `AppEntry` and treat an entry as active when installed **or** when running on the identity site. Keep today's behaviour on app sites | **H**: touches the gate's core predicate; needs the full matrix re-run |
| `nxerp/routing.py` (`safe_target`, lines 31-64, 105, 163-175) and `launcher.py:336-368` | `safe_target` rejects any scheme or host by design. Add one narrow exception: exact-match **allowlisted app origins** from the registry. Everything else stays refused | **H**: this is the open-redirect defence; keep the ~35 hostile payloads and add cross-origin cases |
| `nxerp/api/access.py:244-290` (`set_app_access`) and `guard.py` | After a grant change, enqueue a provisioning job (outbox) | M |
| `nxerp/install.py:25-36`, `patches/create_access_roles.py` | Per-site role creation: on `id` all roles, on an app site only that app's role | L |
| `apps/helpdesk/helpdesk/hooks.py:82-100` and `integrations/erpnext/*` | Remove D2/D4/D5 write paths; keep D1/D6 as consumers of the ERP events/API; rename settings to "ERP bridge". Telephony stays required (D7) | **H**: customer data sync behaviour changes (owner decision Q4) |
| `apps/helpdesk/helpdesk/helpdesk/doctype/hd_customer/hd_customer.py:376-434` | Stop creating and deleting ERPNext Customers from Helpdesk | M |
| `deploy/docker/entrypoint.sh`, `install_apps.sh`, `Dockerfile` | One image per stack (frappe plus that stack's apps; `nxerp` always) instead of one image with all apps (`Dockerfile:34-35,84`); `install_apps.sh:77` keeps `nxerp` last | M |
| `deploy/docker/compose/staging-like/compose.yaml` | Split into per-stack compose projects: own `redis`, own `sites` volume, own networks (none exist today), two MariaDB services, `create-site` per stack; remove root password from any long-running service | **H**: it is the whole runtime topology |
| `deploy/docker/compose/staging-like/nginx.conf.template:19,26` | Today hard-pins `X-Frappe-Site-Name ${NXERP_SITE}`. Route by host to three backends, pinning the site per host | M |
| `deploy/scripts/backup.sh`, `restore.sh`, `migrate.sh`, `deploy.sh`, `rollback.sh`, `healthcheck.sh:9,20` | Loop over stacks; per-stack backup, encryption, restore; health expectations per stack (today it already omits payments and telephony) | M |
| `.github/workflows/deploy-*.yml`, `ci.yml` | Deploy per stack; `access-matrix` and `erpnext-smoke` jobs run against multiple base URLs | M (none has ever run on GitHub) |
| `apps/nxerp_platform/nxerp/tests/utils.py:89-90` (`NXERP_TEST_BASE`), `world.py`, `test_access_matrix.py`, `test_erpnext_smoke.py`, `test_unified_experience.py` | Personas and records span one site today; add a multi-origin harness. The in-process unit tests (`test_enforcement_unit.py`, `test_access_resolver.py`) remain valid per site | M |
| `apps/nxerp_platform/browser-tests/site.sh` | Create three throwaway stacks instead of one site | M |
| `docs/adr/ADR-003`, `ADR-005`, `docs/architecture/overview.md:14,177`, `adding-an-app.md` | "One site" statements become "one identity, one stack per app". New ADR (ADR-008). Pins in `deploy/versions.env` unchanged (no ADR-002 update needed) | L |

### Replace

| Item | Replaced by | Risk |
| --- | --- | --- |
| Helpdesk `doc_events` on `Customer`, `User Permission`, `DocShare` (`hooks.py:82-100`) and `mirror_sync.py`, `user_permission.py`, `doc_share.py` | A webhook receiver plus a read-only pull client for the ERP bridge API (v1) | **H** |
| `docs/architecture/adding-an-app.md` steps 1-5 | New-stack template (compose project, DB user, Redis, network, site, `AppEntry`, grant) | L |
| The single `mariadb` service and shared `redis-*` services | Per-stack Redis; two MariaDB instances (tiers) | M |

### New

| Item | Where (proposed) | Risk |
| --- | --- | --- |
| Federation: provisioning API, outbox, reconcile job, revoke | `apps/nxerp_platform/nxerp/federation/` (platform code, per CLAUDE.md placement rules); runs on `id` (push) and app sites (receive) | **H**: security-critical |
| ERP bridge, provider side: `nxerp.bridge.v1.customer_context` and Customer event webhooks | `apps/nxerp_platform/nxerp/bridge/` because ERPNext is upstream and must not be forked; it uses `frappe.get_doc("Customer")` dynamically and **no import of erpnext**, same as Helpdesk does today (0 imports, 01 finding 2) | M |
| Per-stack provisioning one-shot: create site, DB user (host-scoped, `REQUIRE SSL`, `MAX_USER_CONNECTIONS`), token for peers; holds the only DB root credential | `deploy/scripts/` | M |
| Network policy: per-stack networks plus `net-api` | compose files | M |
| Backup encryption (age) and per-stack key custody | `deploy/scripts/backup.sh` | M |
| Validation suite V1 to V12 (04) | `scripts/isolation_audit.sh` and CI jobs | L |
| Customer identities on `id` (DECISION Q7) | `nxerp/federation/` | M |

## 2. Cross-app hook disposition (H4)

| ID | Today | After |
| --- | --- | --- |
| D1 `Customer` events to Helpdesk | in-process `doc_events` | signed webhook from ERP (`enable_security`, S5) to a Helpdesk endpoint; idempotent; Helpdesk nightly pull as the safety net (webhooks retry 3 times, then only log, S5) |
| D2 HD Customer to ERPNext Customer writes | in-process | **removed** (owner decision) |
| D3 `Customer.hd_customer` custom field | writes onto ERPNext schema | removed; Helpdesk keeps `erpnext_customer` |
| D4, D5 User Permission / DocShare mirrors | in-process | **removed**; each app scopes from its own grants |
| D6 bulk sync | `get_all("Customer")` on the shared DB | paged pull from the bridge API with a read-only token |
| D7 telephony | `required_apps` | unchanged, inside the `hd` stack |
| D12 identity | one `User` table | `id` plus provisioning (03 section 4.2) |

## 3. Does existing technology suffice?

Yes (06). Needed from outside Frappe: Docker networks, MariaDB grants/TLS, an encryption tool for backups. No service mesh, secrets platform or Kubernetes is required at this scale.

## 4. Gate 5 summary

Unchanged 7, adapt 14, replace 3, new 7. Highest-risk items: registry predicate, `safe_target` allowlist, compose topology, Helpdesk sync removal, federation code.
