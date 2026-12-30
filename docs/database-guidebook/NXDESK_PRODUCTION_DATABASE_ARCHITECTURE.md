# NXDESK production database architecture

Investigated 2026-12-03 by read-only `ssh` (alias `nxerp-hostinger`, user `deploy`), no database login, no changes. V = verified, I = inferred, U = unknown.

## Hosting (V)

Hostinger host `srv1914640`, Ubuntu 24.04.4 LTS, bare metal: nginx + certbot, systemd units `nxerp-*` and `helpdesk-*`, MariaDB 10.11.14 as a systemd service (active). The same host runs many unrelated benches under `/srv/apps` (agribot, aira, cashora and others); out of scope.

| Site | Bench | DB | Web / socketio | Redis (cache/queue) |
|---|---|---|---|---|
| nxerp.nxsys.in | /srv/apps/nxerp/frappe-bench | `nxerp_db` | 8005 / 9005 | 13005 / 11005 |
| nxdesk.nxsys.in (identity) | same bench | `_cff2e701e0382be5` | same | same |
| helpdesk.nxsys.in | /srv/apps/helpdesk/frappe-bench | `helpdesk_db` | 8006 / 9006 | 13006 / 11006 |

## Connectivity (V config, I behaviour)

Frappe maps the Host header to a site folder, reads `site_config.json` for db_name/user/password and the bench's `common_site_config.json` for redis and ports, and connects over TCP to MariaDB at 127.0.0.1:3306 on the same machine. There is no `DATABASE_URL`: credentials live in per-site JSON created by `bench new-site`.

## Persistence (I)

A request commits into MariaDB's data directory on the server disk. App deploys, service restarts and asset builds do not touch it. MariaDB data directory path, bind address, disk redundancy: U.

## Deployment relationship (V)

- Live path: `/srv/apps/deploy-nxerp-apps.sh <sha>` rsyncs apps and builds assets. It does not migrate and does not back up. Migration is run by hand: `bench --site <site> migrate`, then clear-cache and restart.
- The repo's Docker pipelines (`ci.yml`, `deploy-staging.yml`, `deploy-production.yml`) run backup, maintenance mode, migrate, health check and rollback, but target Docker hosts, not this server. Whether they have run on GitHub: U.
- Git push or merge never moves records.

## Migrations

`bench migrate` creates tables for new DocTypes and applies patches. No down-migrations; backup is the rollback. Pending: commit `c45eac2df` (NXERP Enquiry DocType) is on GitHub but was not deployed or migrated at the last check.

## Backups

| Item | Finding |
|---|---|
| Script and timer in repo | `deploy/baremetal/backup/nxdesk-backup.{sh,service,timer}`: daily 02:30, keep 14 days, optional age encryption and rsync off-site (V) |
| Timer on server | not listed by `systemctl list-timers --all` (V) |
| Existing backups | `20261125_233510-nxerp_nxsys_in-*` (database, files, private files, site_config) in the nxerp site's `private/backups` (V) |
| Site coverage | script lists helpdesk and nxerp only; identity site commented out (V) |
| Off-server, retention, restore test | not configured or not proven (U) |

## Access gaps

To finish: MariaDB admin or per-site read-only credentials (table counts, sizes, datadir, bind address, `max_connections`); sudo to read systemd unit files and `/var/backups`; GitHub Actions history and environments; owner decision on off-site backup target.

## Recommended next actions

1. Backup before every manual migrate.
2. Install and enable the backup timer; add `nxdesk.nxsys.in`; test a restore into a scratch site.
3. Pick an off-site target and encryption key (owner decision).
4. Rotate the credentials that appeared in a screenshot during setup.
