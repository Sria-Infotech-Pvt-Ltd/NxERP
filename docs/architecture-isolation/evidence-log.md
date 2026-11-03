# Evidence log

Date of run: 2026-11-03. Base commit `84905cec5` on `develop`; work on branch `docs/architecture-isolation`. Secrets: none were read or printed. Values of any credential would appear as `[REDACTED]`.

## A. Commands I ran myself (FACT)

| # | Command | Result |
| --- | --- | --- |
| A1 | `git checkout -b docs/architecture-isolation` | switched to a new branch; working tree was clean |
| A2 | `docker ps` | `failed to connect to the docker API ... dockerDesktopLinuxEngine`: **Docker is not running, so no dev site exists**; all runtime checks are UNVERIFIED (section C) |
| A3 | `grep -rn "^\s*networks:" deploy/docker/compose \| wc -l` | `0` |
| A4 | `grep -n "^  mariadb:\|image: .*mariadb" deploy/docker/compose/*/compose.yaml` | dev `compose.yaml:7`; staging-like `compose.yaml:25-26` (`mariadb:11.8`): one MariaDB service per compose |
| A5 | `sed -n 132,140p deploy/bootstrap/bootstrap.sh` | one `bench new-site "$SITE" --mariadb-root-password ... --admin-password ... --no-mariadb-socket`, then a loop of `install-app` over every row of `apps.json`; no `--db-name`, `--db-password`, `--db-host` |
| A6 | `grep -n "X-Frappe-Site-Name" -r deploy/docker` | `nginx.conf.template:19` and `:26` pin one site |
| A7 | `grep -n "^  [a-z-]*:$" compose/staging-like/compose.yaml` | services: `mariadb`, `redis-cache`, `redis-queue`, `configurator`, `create-site`, `backend`, `websocket`, `queue-worker`, `scheduler`, `proxy`; volumes `mariadb-data`, `redis-queue-data`, `sites` |
| A8 | `grep -rn "db_name\|db_password" deploy scripts docs -l` | no output: the key names are referenced nowhere |
| A9 | `grep -n "redis_socketio" deploy/docker/entrypoint.sh` | `:14` defaults to the queue URL |
| A10 | `grep -n "get_installed_apps\|get_roles" nxerp/registry.py nxerp/access.py` | `registry.py:111`, `access.py:44` |
| A11 | `grep -rnE "^\s*(import\|from)\s+(erpnext\|telephony\|hrms)" --include=*.py apps/helpdesk/helpdesk \| wc -l` | `0` |
| A12 | `grep -rn "tabCommunication" --include=*.py apps/helpdesk/helpdesk` | `hd_ticket.py:1490` |
| A13 | `sed -n 19,22p apps/helpdesk/helpdesk/integrations/erpnext/utils.py` | `should_sync()` returns `"erpnext" in frappe.get_installed_apps() and frappe.db.get_single_value("ERPNext HD Settings", "enabled")` |
| A14 | `grep -rln "TP Call Log" --include=*.py apps/helpdesk/helpdesk` | `api/doc.py`, `helpdesk/doctype/hd_ticket/api.py` |
| A15 | `sed -n 41,72p apps/nxerp_platform/nxerp/registry.py` | `APPS` is a static tuple of two `AppEntry` values (`erpnext` owns `erpnext`,`payments`; `helpdesk` owns `helpdesk`,`telephony`), same-origin `route` paths only |
| A16 | `grep -n "ports:" compose/staging-like/compose.yaml` | only `:132` (the proxy) |
| A17 | WebFetch `frappe/database/db_manager.py` @ v16.53.0 | `CREATE USER IF NOT EXISTS '{user}'@'{host}'...`; `GRANT {ALL PRIVILEGES\|list} ON \`{target}\`.* TO '{user}'@'{host}'` (database level, not `*.*`); SQL built with f-strings |
| A18 | WebFetch `frappe/database/mariadb/setup_db.py` @ v16.53.0 | `create_user(db_user, ...)`, `create_database(db_name)`, `grant_all_privileges(db_name, db_user, ...)` |
| A19 | WebFetch `system_settings.json` @ v16.53.0 | `disable_user_pass_login` exists ("Make sure to configure a Social Login Key before disabling to prevent lockout"); `enable_two_factor_auth`, `session_expiry`, `deny_multiple_sessions` exist |
| A20 | WebFetch `webhook.py` @ v16.53.0 | HMAC-SHA256, header `X-Frappe-Webhook-Signature` when `enable_security`; `for i in range(3)` retry; log to Webhook Request Log |
| A21 | WebFetch AWS SaaS Lens "silo, pool and bridge" and kubernetes.io multi-tenancy | quoted in 02 (K8s page truncated at 100000 chars, sandboxing sections unread) |

## B. Findings reported by sub-agents (read-only; I spot-checked the rows marked "checked")

| # | Finding | Status |
| --- | --- | --- |
| B1 | Infra map (sites, DB, Redis, workers, backup, CI): `compose` services, `entrypoint.sh` keys, `backup.sh` scope, workflows never run | checked: A3 to A9, A16; backup, CI and secrets-name rows are the agent's reading, **not re-verified** |
| B2 | Helpdesk coupling table (D1 to D12 sources, Frappe-core touches, 18 Link fields to non-HD DocTypes, custom fields on foreign DocTypes) | checked: A11 to A14, `integrations/erpnext/customer.py` and `utils.py` read directly; the remaining line numbers are the agent's and **not re-verified** |
| B3 | Platform access layer reads (`registry`, `access`, `enforcement`, `guard`, `migration`, `launcher`, `routing`) and the test suites that assume one site | checked: A10, A15; others are the agent's reading |
| B4 | Frappe v16.53.0 source claims (installer, config, redis_wrapper, background_jobs, scheduler, oauth2, social login, LDAP, SAML PR status) | agent-read through a summarising fetch tool; H1 re-read directly (A17, A18) |

## C. UNVERIFIED: run these on a throwaway dev site or restored copy (never production)

State first, in writing, which database you are touching. Replace `<site>` with the dev site. Redact outputs.

| # | Purpose | Command |
| --- | --- | --- |
| C1 | H1: apps on the site | `bench --site <site> list-apps` |
| C2 | Tables by owning app | `bench --site <site> mariadb -e "SELECT m.app_name, COUNT(*) AS doctypes FROM \`tabDocType\` d JOIN \`tabModule Def\` m ON m.name=d.module WHERE d.issingle=0 AND d.is_virtual=0 GROUP BY m.app_name;"` |
| C3 | Cross-app Link / Table fields (Frappe adds no SQL foreign keys, so use DocField) | `bench --site <site> mariadb -e "SELECT mf.app_name AS from_app, mt.app_name AS to_app, COUNT(*) FROM \`tabDocField\` f JOIN \`tabDocType\` d ON d.name=f.parent JOIN \`tabModule Def\` mf ON mf.name=d.module JOIN \`tabDocType\` t ON t.name=f.options JOIN \`tabModule Def\` mt ON mt.name=t.module WHERE f.fieldtype IN ('Link','Table','Table MultiSelect') AND mf.app_name<>mt.app_name GROUP BY 1,2;"` (repeat for `Custom Field`; `Dynamic Link` fields need a separate review) |
| C4 | Grants of the actual account and global privileges | `bench --site <site> mariadb -e "SHOW GRANTS FOR CURRENT_USER; SELECT user,host FROM mysql.user;"` (expect one per-site account with `ALL PRIVILEGES ON \`<db>\`.*`; flag any `*.*`, `%` host, `GRANT OPTION`) |
| C5 | Shared Single DocTypes, roles, workflows, fixtures | `bench --site <site> mariadb -e "SELECT d.name, m.app_name FROM \`tabDocType\` d JOIN \`tabModule Def\` m ON m.name=d.module WHERE d.issingle=1;"` plus `SELECT name FROM \`tabRole\` WHERE is_custom=1;` and `SELECT name, document_type FROM tabWorkflow;` |
| C6 | Does ERPNext read Helpdesk data? | `grep -rn "HD Ticket\|HD Customer\|from helpdesk\|import helpdesk" <bench>/apps/erpnext --include=*.py \| head` (expect none) |
| C7 | Do sessions live in Redis cache? (H2 residual risk) | `grep -n "redis\|cache" <bench>/apps/frappe/frappe/sessions.py \| head -40` |
| C8 | Can login claims map roles? (H5) | `grep -n "role" <bench>/apps/frappe/frappe/utils/oauth.py \| head -40` and an end-to-end spike on two throwaway sites |
| C9 | Custom fields on foreign DocTypes created by Helpdesk | `bench --site <site> mariadb -e "SELECT dt, fieldname FROM \`tabCustom Field\` WHERE module='Helpdesk' OR fieldname IN ('hd_customer');"` |
| C10 | Production site count (owner, read-only, no secrets) | `ls <bench>/sites` and `bench --site all list-apps` on the production host |

Nothing in section C has been executed.
