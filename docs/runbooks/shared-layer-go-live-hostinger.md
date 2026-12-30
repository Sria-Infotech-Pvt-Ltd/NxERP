# Shared layer on the Hostinger server, with the AIRA employee feed

Who does this: the owner, as `deploy` in the Hostinger web console (the steps with `sudo` need the `deploy` password). Nothing here is run as root. Take the backup in step 0 first; the shared layer is a NEW database and new services, it does not touch the three site databases.

Why it is a separate go-live: the code is already on the server but dormant. This runbook creates the database `nxerp_shared`, its three database accounts, three or four services and one local port (8210). It does not change any site until step 8.

## 0. Before you start
1. Backup is current (nightly timer, `/var/backups/nxdesk`).
2. The server checkout is at the commit that contains this runbook (`/srv/apps/helpdesk/src/NxERP`, then `sudo /srv/apps/deploy-nxerp-apps.sh <sha>` as usual).
3. Know where the MariaDB root password file is (`deploy/baremetal/README.md` names `/srv/apps/helpdesk/.db_password`).

## 1. Config folder and passwords
```
sudo mkdir -p /etc/nxerp-shared/secrets && sudo chown -R root:deploy /etc/nxerp-shared && sudo chmod 750 /etc/nxerp-shared /etc/nxerp-shared/secrets
sudo cp /srv/apps/helpdesk/src/NxERP/deploy/baremetal/shared.env.example /etc/nxerp-shared/shared.env
sudo chmod 640 /etc/nxerp-shared/shared.env
sudo nano /etc/nxerp-shared/shared.env
```
Replace every `CHANGE_ME` with a fresh random value (`python3 -c "import secrets; print(secrets.token_urlsafe(24))"`, one per line). Set `SHARED_AIRA_BASE_URL=https://aira.nxsys.in`. Leave the rest.

## 2. The AIRA key (never in a file in the repository, never in chat)
```
sudo nano /etc/nxerp-shared/aira.key        # paste the AIRA key alone on one line, save
sudo chown root:deploy /etc/nxerp-shared/aira.key && sudo chmod 640 /etc/nxerp-shared/aira.key
```
Use a NEW key from AIRA (the earlier one was shown in a chat).

## 3. Create the database, accounts, tables, grants, views
```
/srv/apps/helpdesk/src/NxERP/deploy/baremetal/setup-shared-layer.sh /srv/apps/helpdesk/.db_password
```
Expected: four lines `1/4 ... 4/4`, then `Done.` Safe to run again.

## 4. Test the AIRA read without any service (writes the 47-ish employees)
```
set -a; . /etc/nxerp-shared/shared.env; set +a
cd /srv/apps/nxerp/frappe-bench
SHARED_PROJECTOR_USER=shared_projector env/bin/python -m nxerp.shared_service aira-employees --once
SHARED_PROJECTOR_USER=shared_projector env/bin/python -m nxerp.shared_service status
```
Expected: one JSON line with `"status": "ok"` and `"inserted"` equal to the number of employees, and `status` showing `entity_employee_ref` with that many rows. `"status": "rejected"` means the key is wrong; `"skipped"` means AIRA was unreachable or answered something unusable.

## 5. Install and start the services
```
sudo cp /srv/apps/helpdesk/src/NxERP/deploy/baremetal/systemd/nxerp-shared-aira.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now nxerp-shared-aira
systemctl status nxerp-shared-aira --no-pager | head -8
```
This starts only the AIRA feed. The other three units (projector, reconciler, api) are for the Frappe owners (NXERP/ERPNext feed) and need the extra steps in `deploy/baremetal/README.md` step 5; they are not needed for AIRA.
If you also want the Read API (`nxerp-shared-api`, port 8210, local only) so Helpdesk can read `employee_ref`: copy `nxerp-shared-api.service`, enable it, then create the Helpdesk token with `tokens create --app helpdesk` (shown once).

## 6. Check
- `journalctl -u nxerp-shared-aira -n 20 --no-pager`: lines `AIRA employee sync: {... "status": "ok" ...}` every 15 minutes, `unchanged` equal to the employee count after the first.
- Change a department in AIRA, wait one interval, run `status`: the row count stays, the value changes.

## 7. Undo
`sudo systemctl disable --now nxerp-shared-aira`. The database can stay; it is read-only derived data. To remove everything: `DROP DATABASE nxerp_shared;` as the MariaDB root user, remove the unit file, `daemon-reload`.

## 8. Switching any site on is a different decision
Nothing above changes how Helpdesk behaves. Helpdesk's task-form employee list reads `employee_ref` only after the Read API is running (step 5), a Helpdesk token exists, `NXDESK_SHARED_API_URL` and `NXDESK_SHARED_API_TOKEN` are set on the Helpdesk site, and `nxerp_shared_employees` is set to `1` in its `site_config.json` (as the number 1 is fine for this one; undo is setting it to `0`). If the copy is older than 45 minutes or the Read API is down, the form silently asks AIRA as before. Customers and contacts on the ticket screen are a separate switch (`nxerp_shared_read`, `deploy/baremetal/README.md` step 6) and are not part of this runbook.
