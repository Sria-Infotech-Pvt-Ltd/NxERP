# The shared layer and the linked products: a guide for the next developer

Read this first if you are going to work on the shared database layer, on feeding it from AIRA HRMS or Project Budgeting, or on making Helpdesk and NXERP read from it. It explains the idea, what was built, what was deliberately not built, how to run and test it, and how to extend it. Statements are labelled **FACT** (verified, with the evidence named), **ASSUMPTION** or **DECISION**.

**Where the code is.** Branch `feat/shared-layer-external-sources`, pull request #23 into `hybrid/phase-8-cutover`. It is **not merged and not deployed**: the team has not approved taking it to the Hostinger server yet. Everything below was built and tested locally only (state on 2026-12-30). If the PR is merged or the branch is gone when you read this, search the history for the commit subjects `feat(shared): AIRA HRMS employees feed the shared layer` and `feat(helpdesk): task-form employee list reads the shared copy`.

## 1. The idea in plain words

NXDESK is several products: NXERP (ERPNext), Sria Helpdesk, the identity site, and two linked products that are not part of this repository: **AIRA HRMS** and **Project Budgeting (PBT)**. Each app has its own database. Today, when Helpdesk needs a fact from another product, it calls that product's API every time (for example the employee list from AIRA).

The shared layer is a separate, read-only database, `nxerp_shared`, that sits *below* the app databases and holds small, safe reference facts about shared things (a customer's name, an employee's name and department). One service is the only writer. Apps read it through a small authenticated Read API. The owner of each fact stays the single source of truth; the shared copy is derived and can always be rebuilt.

It is **reference data only** (ADR-009, `docs/adr/ADR-009-hybrid-database-architecture.md`). Not tickets, not money, not documents, not credentials.

```
 owner app (Frappe)              shared service                       apps
 outbox -> relay -> feed  --->   projector --\
                                              >-- nxerp_shared  --> Read API (:8210) --> Helpdesk, NXERP
 AIRA HRMS (not Frappe)   --->   aira adapter -/    (derived,          per-app token,
 its read-only HTTP API          (this work)         rebuildable)      field allow-list, audit
```

## 2. What existed before this work (FACT, from earlier phases of the same programme)

The database design, the contracts, the single writer (`shared_service/apply.py`), the projector for Frappe owners, the reconciler, the Read API, access rules and audit, the Helpdesk customer card, the command API for changing NXERP. Start with `docs/architecture-isolation/NXERP_Isolation_Blueprint.md`, `entity-catalogue.md`, `shared-layer-jobs.md`, and `docs/runbooks/shared-layer-recovery.md`.

## 3. What this work added

| Piece | Where | What it does |
| --- | --- | --- |
| AIRA adapter | `apps/nxerp_platform/nxerp/shared_service/aira_employees.py` | Reads AIRA's employee list (`GET /api/external/employees/`, header `X-API-Key`, paged, `include_inactive=true`) and applies it to the `employee_ref` entity through the one writer. |
| CLI | `python -m nxerp.shared_service aira-employees [--once]` (`shared_service/__main__.py`) | One read, or a loop every `SHARED_AIRA_INTERVAL_SECONDS` (default 900, minimum 300). |
| Contract | `nxerp/shared/contracts/employee_ref.json` | Now `status: active`, owner `aira_hrms` (was a planned `hrms`). Fields: display_name, department, designation, manager_employee_id (always empty: AIRA sends none), active. |
| Lint rule | `scripts/check_contracts.py` | `EXTERNAL_APPS = {"aira_hrms"}`: a contract may be owned by a linked product that is not installed here and is not Frappe. |
| Service unit and settings | `deploy/baremetal/systemd/nxerp-shared-aira.service`, `deploy/baremetal/shared.env.example` | For the server (not installed anywhere). The AIRA key lives in a root-owned file, never in the env file or the repo. |
| Helpdesk reader | `apps/helpdesk/helpdesk/integrations/shared/employees.py`, `read_client._fetch_list` | Task-form employee list reads the shared copy when switched on and fresh. |
| Endpoint change | `apps/helpdesk/helpdesk/api/task.py` `get_hrms_employees` | `shared_employees.get_employees() or <ask AIRA as before>`. |
| Dev tools | `scripts/dev_fake_aira.py`, `docs/runbooks/local-shared-layer-demo.md` | A fake AIRA with fake people, and the steps to see the whole chain on your machine. |
| Server steps (unused) | `docs/runbooks/shared-layer-go-live-hostinger.md` | What to do on the server once the team approves. |
| Tracking | `docs/architecture-isolation/external-sources.md`, `docs/PROGRESS.md` | The decision record and status table. |

Also in this branch: the database guidebook written during the investigation (`docs/database-guidebook/`: inventory, environment variables, production architecture, and a full HTML guidebook) and the corrected deployment plan for commit `b0c2b85` (`docs/runbooks/deploy-b0c2b85-hostinger.md`), plus the backup script mode fix.

## 4. How the AIRA adapter behaves (read the code with this beside you)

1. Read every page (page size 100, stop at `total_pages`, give up beyond 50 pages). Any failed page, missing `total_pages`, or unusable body means the whole read is dropped and **nothing changes**.
2. Map each record to the contract fields only. Everything else AIRA sends (email, phone, ...) is dropped before storage. Records with no id or no name are counted as rejected, not guessed.
3. Compare with the stored rows by payload hash. Write only the rows that changed, with the stamp `(run time UTC, run counter)` and the same version rule as every other source (a replay is a no-op; an older stamp never overwrites a newer one).
4. Anyone AIRA no longer lists becomes a tombstone (name, department, designation cleared). If they reappear they come back.
5. Safety stops: an empty list is refused; so is a list that would remove more than half of a table of 10 or more people (a broken upstream must not erase the table). Both count as an error metric.
6. A rejected key (HTTP 401/403) sets the `source_stopped` metric and the loop keeps retrying every interval, so a rotated key is picked up without a restart.
7. The cursor row `aira_hrms` in `sync_cursor` carries the run counter; metrics (`applied`, `errors`, `last_success`, `lag_seconds`, `source_stopped`) are in `sync_metric` and served by the Read API at `/v1/metrics`.

## 5. How Helpdesk uses the copy, and the rule that must not be broken

**DECISION: the shared copy is for display, never for access decisions.** It is refreshed every 15 minutes at best. If AIRA deactivates someone, the copy still says "active" until the next read, and if the sync stops it stays wrong indefinitely. So:

- The task form's employee dropdown may read the copy (`integrations/shared/employees.py`, switch `nxerp_shared_employees`, off by default).
- Who may sign in, who is approved, and the employee-to-user mapping (`api/employee_access.py`, `integrations/external/hrms.py`, `integrations/external/mapping.py`) keep asking AIRA directly. A test (`test_the_access_screens_still_ask_aira_directly`) fails if someone imports the shared reader there.
- The reader falls back to AIRA whenever the copy cannot be trusted: switch off, not configured, Read API down or denying, empty, or the AIRA sync has not reported success for 45 minutes (three default intervals). So enabling it can save calls but cannot lose the list.

## 6. Run it and test it

- See it working locally (fake AIRA, no real data): `docs/runbooks/local-shared-layer-demo.md`.
- Shared-service tests (need Docker for a throwaway MariaDB): start `mariadb:10.11` (and `11.8`) with a root password, then `SHARED_DB_HOST=127.0.0.1 SHARED_DB_PORT=<port> SHARED_DB_ROOT_PASSWORD=<pw> PYTHONPATH=apps/nxerp_platform python -m unittest discover -s apps/nxerp_platform/nxerp/shared_service/tests -t apps/nxerp_platform`. FACT (2026-12-30): 199 tests pass on MariaDB 10.11.20 and 11.8.10. The adapter's own tests are `shared_service/tests/test_aira_employees.py` (fake AIRA over local HTTP plus the real database).
- Lints: `python scripts/check_contracts.py`, `python scripts/check_architecture.py`, `python scripts/check_commits.py`.
- Helpdesk tests need a Frappe bench: `bench --site <site> run-tests --app helpdesk --module helpdesk.integrations.shared.test_shared_integration` (42 OK on the scratch bench) and `helpdesk.api.test_task_integrations` (70 OK). The scratch container `nxerp-scratch-backend-1` runs an older image: copy this branch's `apps/helpdesk/helpdesk` over it and run `bench --site nxerp-scratch.localhost migrate` first.
- FACT (end to end, local): fake AIRA (12 people) -> `aira-employees --once` (12 inserted) -> Read API with a Helpdesk token -> Helpdesk reader returned the 11 active people; after a department change and a deactivation in the fake AIRA and one more sync, it showed the change and 10 people.

## 7. What is done, what is not

| Item | State |
| --- | --- |
| Shared database, projector, Read API, reconciler (Frappe owners) | Built and tested locally in earlier phases. **Not live on the server.** |
| AIRA employees -> `employee_ref` | Built and tested locally. **Never run against the real AIRA through the adapter** (see 9). |
| Helpdesk task-form list from the copy | Built and tested locally in the bench; not viewed in a browser. |
| Anything on the Hostinger server | **Nothing.** No `nxerp_shared` database, units, or port 8210. The team has not approved it. The steps are written (`shared-layer-go-live-hostinger.md`). |
| Project Budgeting feed (`project_ref`) | **Blocked**: no API key, and the project-list endpoint and its fields are unknown (only the task feed `GET /tasks/` is known). Contract stays `planned`. |
| Attendance / presence | **Blocked**: AIRA has no such endpoint. A read-only probe on 2026-12-30 returned 404 for `/api/external/attendance/`, `/attendances/`, `/employees/attendance/`, `/leaves/`, `/leave/`, `/departments/` and the usual schema paths; only the employee list answers. |
| Employee documents | **Decided against.** See section 8. |
| NXERP feed switched on (`nxerp_shared_publish` / `nxerp_shared_read`) | Not switched on anywhere. |
| An older local issue | The local ERP feed answered 401 once and the cause was not found. |

## 8. Things deliberately not done (and why)

- **No employee documents in the shared layer.** They are the most sensitive data about a person and the layer holds rows, not files. The contract lint bans class S3 (finance, tax, payroll, credentials, health). If a real need appears: share only metadata (type, title, status, expiry) with an "open in AIRA" link, or fetch live on behalf of the signed-in person with AIRA checking permission, nothing stored, with an audit line. Get the owner's and legal's approval first (India's data-protection rules apply; this guide is not legal advice).
- **No attendance copy yet**, and when AIRA offers an endpoint: a minimal `employee_presence` contract (employee id, date, plain status; no times, no locations, no leave reason). For "is this person here right now" prefer a live call for one person; the copy is at best 10-15 minutes old.
- **Tasks are not shared reference data.** PBT tasks keep flowing through the existing sync into HD Task (`integrations/external/pbt_task_sync.py`, site setting `PBT_TASK_SYNC` as the *string* "1").
- **Apps never import each other** (CLAUDE.md, enforced by `scripts/check_architecture.py`). The adapter lives in the platform's shared service and talks HTTP to AIRA.

## 9. Gotchas learned the hard way

- AIRA allows 600 requests an hour; one read is one request per 100 employees. Do not set the interval under 300 seconds (the setting refuses it).
- AIRA repeats the last page when you ask for a page past `total_pages`, so stop at `total_pages`.
- A wrong AIRA key answers `401 {"message": "Invalid or inactive API key."}`. On 2026-12-30 the key pasted into a chat was rejected while the key on the server worked, so the real read was never exercised locally. Whoever continues: use a valid key from the AIRA team, keep it in a root-owned file on the server (`SHARED_AIRA_KEY_FILE`), never in git, an env file in the repo, a ticket or a chat. Treat any key that was pasted in chat as exposed and rotate it.
- Site settings read by Helpdesk code with `.strip()` must be strings in `site_config.json`; `bench set-config KEY 1` stores a number and the scheduled PBT sync then silently did nothing. (`nxerp_shared_employees` is read with `cint`, so a number is fine for it.)
- The database clock is UTC; Frappe stamps are in IST (+5:30). The shared layer stamps in UTC.
- The shared-layer tests need a real MariaDB; without one they skip, so "OK (skipped=N)" does not mean the database tests ran. Check the count.
- Production runs MariaDB 10.11; the repo's compose pin is 11.8. The suite passes on both (above).
- `bench execute` with some module paths fails with `NameError: name 'helpdesk' is not defined`; use `bench console` with piped code and a trailing blank line after blocks.

## 10. Where to improve next (suggestions, in the order I would do them)

1. Get approval, then follow `docs/runbooks/shared-layer-go-live-hostinger.md` (new AIRA key, database and accounts, one `aira-employees --once` run, then the unit). Verify the first real read before anything else.
2. Get the PBT key and the project-list endpoint; write `shared_service/pbt_projects.py` the way `aira_employees.py` is written; add `pbt` to `EXTERNAL_APPS`; flip `project_ref` to `active`; extend the tests the same way.
3. Ask the AIRA team for a read-only attendance endpoint and a change feed (a `modified_since` parameter would let us stop re-reading the whole list).
4. Show the freshness ("as of 10:05") in the task form, and switch other display-only AIRA lookups to the copy.
5. A browser check of the task form with the switch on (the local `hd` stack uses an older image; rebuild it from this branch first).
6. Alerts on the `aira_hrms.source_stopped` and `last_success` metrics (see `deploy/env/shared/alerts.example.yaml`).

## 11. Related documents

`external-sources.md` (decision and status table), `entity-catalogue.md`, `shared-layer-jobs.md`, `docs/runbooks/shared-layer-recovery.md`, `docs/runbooks/shared-layer-go-live-hostinger.md`, `docs/runbooks/local-shared-layer-demo.md`, `docs/database-guidebook/`, `docs/runbooks/deploy-b0c2b85-hostinger.md`, ADR-009.
