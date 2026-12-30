# Deploy b0c2b85 to the Hostinger server (corrected plan)

Commit: `b0c2b85ead45bb0e1e7a60109cdbaa9d488ff069` (branch `hybrid/phase-8-cutover`). Server: `srv1914640`, user `deploy`. Based on the team's plan
"NXDESK hosting plan for the server team", with four corrections, marked **[CHANGED]**.

Pre-check done 2026-12-30 06:39 UTC (read-only): server on `6cc9f1092`; no failed units; maintenance mode 0 on all three sites;
143 GB free; GitHub tip equals `b0c2b85`; `project.nxsys.in` answers 200, `aira.nxsys.in` answers 307.

Sites: `helpdesk.nxsys.in` (Helpdesk bench), `nxerp.nxsys.in` and **`nxdesk.nxsys.in` (already exists, identity site, NXERP bench)** **[CHANGED]**.

Run everything in an interactive session: `ssh -t deploy@<server>`. Use `umask 022` first. The deploy script and the restarts ask for the sudo password.
Expected downtime about 15 minutes.

## Step 1. Backups **[CHANGED: three sites]**

```
umask 022
git -C /srv/apps/helpdesk/src/NxERP rev-parse HEAD        # expect 6cc9f1092034e20c71ad74731cd63f3e010dbba2: this is the rollback point
df -h /srv /var
cd /srv/apps/helpdesk/frappe-bench && bench --site helpdesk.nxsys.in backup --with-files
cd /srv/apps/nxerp/frappe-bench && bench --site nxerp.nxsys.in backup --with-files
cd /srv/apps/nxerp/frappe-bench && bench --site nxdesk.nxsys.in backup --with-files
ls -lt /srv/apps/*/frappe-bench/sites/*/private/backups | head -30
```

Write down the newest four file names per site (`-database.sql.gz`, `-files.tar`, `-private-files.tar`, `-site_config_backup.json`).
Copy **all three** sites' newest backups to your own computer (`scp deploy@<server>:<path>/<newest>* .`) and check `gunzip -t <file>-database.sql.gz` (prints nothing = good).

Expected: three new timestamped sets. Stop if any backup fails.

## Step 2. Maintenance mode and deploy **[CHANGED: nxdesk added]**

```
cd /srv/apps/helpdesk/frappe-bench && bench --site helpdesk.nxsys.in set-config maintenance_mode 1
cd /srv/apps/nxerp/frappe-bench && bench --site nxerp.nxsys.in set-config maintenance_mode 1
cd /srv/apps/nxerp/frappe-bench && bench --site nxdesk.nxsys.in set-config maintenance_mode 1
/srv/apps/deploy-nxerp-apps.sh b0c2b85ead45bb0e1e7a60109cdbaa9d488ff069
git -C /srv/apps/helpdesk/src/NxERP rev-parse HEAD        # expect b0c2b85e...
```

Expected: `##### DEPLOY b0c2b85... FINISHED OK`. The script loads Node 24.22.1 itself (via `helpdesk-env.sh`); the plan's "Node 22" line is outdated.
If it prints `REAL LOCAL CHANGES ... stopping` or a build error: Rollback A. Nothing is migrated yet.

## Step 3. Secrets for AIRA and Project Budgeting (unchanged)

Keys come from the owner privately. Create `/etc/nxdesk/helpdesk-integrations.env` (mode 640, root:deploy) with `HRMS_API_BASE_URL`, `HRMS_API_KEY`,
`PBT_API_BASE_URL`, `PBT_API_KEY` (one `NAME=value` per line, no quotes). Add the systemd drop-in for `helpdesk-web`, `helpdesk-worker-short`,
`helpdesk-worker-long`, `helpdesk-scheduler`, then `sudo systemctl daemon-reload`. Check names only:
`sudo cut -d= -f1 /etc/nxdesk/helpdesk-integrations.env` and `ls -l /etc/nxdesk/helpdesk-integrations.env` (`-rw-r----- root deploy`).
Exact commands are in the team's plan, Step 3. Never put the keys in site config, Git or chat.

## Step 4. Migrate **three** sites, restart, leave maintenance **[CHANGED]**

```
cd /srv/apps/nxerp/frappe-bench && bench --site nxerp.nxsys.in migrate
cd /srv/apps/nxerp/frappe-bench && bench --site nxdesk.nxsys.in migrate
cd /srv/apps/helpdesk/frappe-bench && bench --site helpdesk.nxsys.in migrate
sudo systemctl restart helpdesk-web helpdesk-socketio helpdesk-worker-short helpdesk-worker-long helpdesk-scheduler
sudo systemctl restart nxerp-web nxerp-socketio nxerp-worker-short nxerp-worker-long nxerp-scheduler
systemctl --no-pager --failed | grep -E 'helpdesk|nxerp' || echo "no failed units"
cd /srv/apps/helpdesk/frappe-bench && bench --site helpdesk.nxsys.in set-config maintenance_mode 0
cd /srv/apps/nxerp/frappe-bench && bench --site nxerp.nxsys.in set-config maintenance_mode 0
cd /srv/apps/nxerp/frappe-bench && bench --site nxdesk.nxsys.in set-config maintenance_mode 0
```

Expected: each migrate ends without a traceback (Helpdesk runs `add_hd_employee_role`, `clear_pbt_task_assignees`, `require_confirmed_aira_links`).
Stop on any error: Rollback B. `nxdesk` migrate is what creates the NXERP Enquiry table for the Contact form.
Quick check: `/login` opens on all three names, and an agent sees tickets.

## Step 5. Helpdesk settings (owner decision needed for sign-up)

```
cd /srv/apps/helpdesk/frappe-bench && bench --site helpdesk.nxsys.in set-config PBT_WEB_URL https://project.nxsys.in
bench --site helpdesk.nxsys.in show-config | grep -E 'host_name|mute_emails'     # host_name https://helpdesk.nxsys.in, mute_emails 0 or absent
```

Desk, Role list shows `HD Employee`. **Open sign-up (Website Settings, untick Disable Signup) only after the owner confirms that anyone may register**;
then test with a non-AIRA email: it must not get agent screens.

## Step 6. Keep the login page as home on the two app sites

```
cd /srv/apps/helpdesk/frappe-bench && bench --site helpdesk.nxsys.in set-config nxerp_keep_login_home 1 && bench --site helpdesk.nxsys.in clear-cache && bench --site helpdesk.nxsys.in clear-website-cache
cd /srv/apps/nxerp/frappe-bench && bench --site nxerp.nxsys.in set-config nxerp_keep_login_home 1 && bench --site nxerp.nxsys.in clear-cache && bench --site nxerp.nxsys.in clear-website-cache
```

Do not set it on `nxdesk.nxsys.in`: that is the front door and keeps its public home page.
Check in a private window: `helpdesk.nxsys.in/` and `nxerp.nxsys.in/` show the login page; `/products` shows the AIRA HRMS and Project Budgeting cards.

## Step 7. Switch on the Project Budgeting sync

1. `bench --site helpdesk.nxsys.in scheduler status` prints enabled.
2. Desk, Scheduled Job Type: `sync_tasks` and `reconcile_tasks` not stopped; **`sync_aira_employee_ids` Stopped** (check it again after the migrate in Step 4: migrate can recreate job records).
3. Set `PBT_TASK_SYNC` to the **text** `"1"` in `sites/helpdesk.nxsys.in/site_config.json` (edit the file, keep mode 600). **Do not use `bench set-config PBT_TASK_SYNC 1`**: it stores the number 1, and the code's `get_setting()` calls `.strip()` on it, which raises `AttributeError`, so every scheduled run silently does nothing (found on 2026-12-30). The same applies to any other setting the integrations read.
4. After 5 minutes: Scheduled Job Log shows `sync_tasks` Complete; Error Log has no new `pbt_task_sync` or `hrms` entries; Super Admin sees the tasks read-only.
Switch off any time: `set-config PBT_TASK_SYNC 0` (nothing is deleted).

## Step 8. NXDESK front door **[CHANGED: it already exists, do not run `new-site`]**

`nxdesk.nxsys.in` already has DNS, nginx, a certificate, `nxerp_site_role = identity`, and the Helpdesk and NXERP peers registered.
Do **not** run `bench new-site nxdesk.nxsys.in` and do not recreate its nginx file. What is left:
- Check `https://nxdesk.nxsys.in/`, `/products`, `/get-in-touch` (send the form once with `user@example.test`), `/nxerp/apps` after signing in.
- Give the site an outgoing Email Account (Gmail needs an App Password typed by a person).
- Only after those checks pass, set `nxerp_public_site_url https://nxdesk.nxsys.in` on `helpdesk.nxsys.in` and `nxerp.nxsys.in` (one `set-config` each, then `clear-cache`).
- Keep password login on every site: single sign-on is not set up or tested.
- The older Django service `nxdesk-web` and the `nxdesk.in` nginx block are unrelated: leave them alone.

## Step 9. Daily backups **[CHANGED: include nxdesk]**

The repo's `nxdesk-backup.sh` lists only helpdesk and nxerp; the nxdesk line is commented out. Make that one-line change in the repo
(a branch and pull request) and redeploy before enabling the timer, so all three sites are covered. Until then take a manual `nxdesk` backup before each change.
Then, as in the team's plan, Step 9: create `/var/backups/nxdesk`, copy the `.service` and `.timer` files to `/etc/systemd/system/`,
`daemon-reload`, `enable --now nxdesk-backup.timer`, start the service once and check `ls -lh /var/backups/nxdesk`.
Set `AGE_RECIPIENT` and `OFFSITE` for an off-server copy (owner chooses the destination). Restore-test monthly.

## Step 10. Go-live checks

Use the checklist in the team's plan, Step 10, and add: `nxdesk.nxsys.in` `/get-in-touch` form stores a message (Desk, NXERP Enquiry);
the three sites show no new Error Log entries after 30 minutes; today's backup exists.

## Rollback **[CHANGED: all three sites]**

- C, only the sync misbehaves: `bench --site helpdesk.nxsys.in set-config PBT_TASK_SYNC 0`.
- D, only the AIRA check misbehaves: remove the keys from the env file and restart the Helpdesk units.
- A, deploy failed and nothing migrated: put maintenance mode on, run `/srv/apps/deploy-nxerp-apps.sh 6cc9f1092034e20c71ad74731cd63f3e010dbba2`, then Step 4 restarts and leave maintenance mode.
- B, migrate failed or sites misbehave: rollback A, then restore each site from its Step 1 files (asks for the MariaDB root password; loses anything entered after the backup):

```
cd /srv/apps/helpdesk/frappe-bench && bench --site helpdesk.nxsys.in --force restore sites/helpdesk.nxsys.in/private/backups/<step1>-database.sql.gz --with-public-files sites/helpdesk.nxsys.in/private/backups/<step1>-files.tar --with-private-files sites/helpdesk.nxsys.in/private/backups/<step1>-private-files.tar
cd /srv/apps/nxerp/frappe-bench && bench --site nxerp.nxsys.in --force restore sites/nxerp.nxsys.in/private/backups/<step1>-database.sql.gz --with-public-files sites/nxerp.nxsys.in/private/backups/<step1>-files.tar --with-private-files sites/nxerp.nxsys.in/private/backups/<step1>-private-files.tar
cd /srv/apps/nxerp/frappe-bench && bench --site nxdesk.nxsys.in --force restore sites/nxdesk.nxsys.in/private/backups/<step1>-database.sql.gz --with-public-files sites/nxdesk.nxsys.in/private/backups/<step1>-files.tar --with-private-files sites/nxdesk.nxsys.in/private/backups/<step1>-private-files.tar
```

Then restart all services and leave maintenance mode.

## Not verified by me

The AIRA sign-up flow, the role limits, and the Project Budgeting sync were not run against the live AIRA and Project Budgeting servers: only the team's progress notes say they passed locally.
Whether sign-up should be open to the public is the owner's decision.
