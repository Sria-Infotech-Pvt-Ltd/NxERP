# NXDESK environment and configuration inventory

Investigated 2026-12-03. Variable names only; no values were printed. V = verified, I = inferred, U = unknown.

| File | Environment | Purpose | Consumer | In git? | Secrets? |
|---|---|---|---|---|---|
| `deploy/docker/compose/nxerp-develop/.env` | local | IMAGE, SITE_NAME, DB_ROOT_PASSWORD, ADMIN_PASSWORD, HRMS_*, PBT_* | older single-stack dev compose | ignored | yes |
| `deploy/bootstrap/.env` | local | NXERP_DB_ROOT_PASSWORD, NXERP_ADMIN_PASSWORD + same keys | `deploy/bootstrap/bootstrap.sh`, `up.sh` | ignored | yes |
| `deploy/docker/compose/develop/.env.example`, `nxerp-develop/.env.example`, `deploy/env/staging-like/.env.example` | templates | placeholders | humans copy them | tracked | no |
| `deploy/env/isolated/*.env.example` (app, db, edge, erp, hd, id, stacks.list) | local isolated stacks | NXERP_DB_HOST, passwords, site names | `deploy/scripts/stack.sh` | examples tracked; real `*.env`, `stacks.list`, `LOGINS.txt` ignored | real files yes |
| `deploy/env/{production,staging,shared}/*.example` | templates | per-environment settings | deploy scripts and workflows | tracked | no |
| `deploy/baremetal/shared.env.example` | Hostinger | SHARED_DB_*, SHARED_*_PASSWORD, SHARED_SOURCES_FILE | `setup-shared-layer.sh`, systemd units | tracked | placeholder |
| `sites/common_site_config.json` | every bench | db_host, db_port, redis URLs, ports, workers | Frappe | never | redis URLs only (use_redis_auth false locally) |
| `sites/<site>/site_config.json` | every site | db_name, db_user, db_password, encryption_key, installed_apps, NXERP flags and keys | Frappe | never | yes |
| `deploy/apps.json`, `deploy/versions.env` | build | pinned app versions | Dockerfile, CI `check_pins.py` | tracked | no |
| `.github/workflows/{ci,deploy-staging,deploy-production,release,upstream-watch}.yml` | CI | pipelines | GitHub Actions | tracked | use `secrets.DEPLOY_SSH_KEY`, no values in file |
| `.gitignore` | repo | ignores `.env`, `.env.*` (not `.env.example`), `*.pem`, `*.key`, isolated and shared real files | git | tracked | no |

Loading mechanisms:
- Compose reads `--env-file` / `env_file` and passes values to containers; a one-shot "configurator" container per stack (exited 0) writes `common_site_config.json` (I).
- Frappe reads `common_site_config.json` then `site_config.json`; site overrides common (upstream behaviour, I).
- Database host/port: `common_site_config.json` (local: `mariadb-restricted` for erp, `mariadb-standard` for hd and id; prod: 127.0.0.1). Database name/user/password: `site_config.json`. Redis: `common_site_config.json`.

Git security (V): searched all commits by file name; no `.env`, `site_config.json`, `.pem` or `id_rsa` was ever committed. A heuristic pattern search of tracked files found no hard-coded long secrets. Not proven by a dedicated scanner: add gitleaks.

Redundant or unclear: the two ignored `.env` files belong to the older single-stack flow and are probably unused now (I). The scratch stack's configs are throw-away.

Unknown: the real `deploy/env/isolated/*.env` values (not opened); production server environment variables and systemd `EnvironmentFile` contents (not read); GitHub repository secrets and environments (not accessible).
