# External sources: AIRA HRMS and Project Budgeting feeding the shared layer

Status: **work item opened 2026-12-30** (owner request). Code: branch `feat/shared-layer-external-sources`, PR #23 into `hybrid/phase-8-cutover`; not merged, not deployed (the team has not approved a server rollout). Developer guide: [shared-layer-developer-guide.md](shared-layer-developer-guide.md). This is new scope: it was not in the ADR-009 plan, which assumed every owner is a Frappe app with an outbox. This page is the tracking record; change the table below when the state changes.

## Decision

DECISION (owner, 2026-12-30): the shared database layer also holds reference data that comes from the linked products, AIRA HRMS and Project Budgeting (PBT). Those products are separate applications (not Frappe, not in this repository), so they have no outbox or feed. A small adapter inside the shared service reads their read-only HTTP APIs and writes through the same single writer (`shared_service/apply.py`: version rule, tombstones, cursor in the same transaction).

Rules that do not change:
- The shared layer stays **reference data only** (ADR-009). Tickets' task rows and anything transactional stay with their owner. PBT tasks are NOT shared reference data; the existing PBT to Helpdesk Task sync (`pbt_task_sync.py`) stays as it is.
- Only allow-listed contract fields are stored. Whatever else the product sends is dropped before it is written.
- The shared copy is for display and lookups. **Access decisions (who may sign in, who may approve) must ask the owning product directly**, never this copy, so a stale copy cannot grant access.
- Keys live outside the repository (a root-owned file on the server). They are never committed, logged or put in a document.
- Apps still never import each other. The adapter is in the platform's shared service and talks HTTP.

## Where each source stands

| Source | Entity | Owner key | State | Notes |
|---|---|---|---|---|
| AIRA HRMS | `employee_ref` (id, name, department, designation, active; manager empty) | `aira_hrms` (new, "external linked product") | **Built and tested** (adapter, contract active, CLI `aira-employees`, unit `nxerp-shared-aira`). **Not live on the server** (needs the shared layer set up first, see `docs/runbooks/shared-layer-go-live-hostinger.md`). | AIRA sends no manager field. The list endpoint has a rate limit of 600 requests an hour; one read is one request per 100 employees. |
| Project Budgeting (PBT) | `project_ref` (id, name, status, owner) | would be `pbt` (not added yet) | **Blocked**: no API key yet, and the project-list endpoint and its field names are not known (only the task change feed `GET /tasks/` is known). | Contract stays `planned`. When the owner supplies a key and the endpoint shape: add `pbt` to `EXTERNAL_APPS` in `scripts/check_contracts.py`, write `shared_service/pbt_projects.py` the way `aira_employees.py` is written, flip the contract to `active`. |
| Royal HRMS (future in-house HR) | `employee_ref` | `hrms` (still a planned owner) | Not started. | If it ever replaces AIRA, the owner key of the contract changes and the adapter is retired. |

## How the AIRA adapter behaves (so it can be reviewed)

- Reads `GET /api/external/employees/?page=N&page_size=100&include_inactive=true` with header `X-API-Key`. Stops at `total_pages`. A page that fails, a missing `total_pages` or more than 50 pages means the whole read is dropped and nothing changes.
- Changed rows (compared by payload hash) are upserted with the stamp `(run time UTC, run counter)`. People AIRA no longer lists become tombstones (their name, department and designation are removed). A person who comes back is restored.
- Safety stops: an empty list, or a list that would remove more than half of a table of 10 or more people, is refused and counted as an error.
- A wrong or revoked key (HTTP 401/403) stops the source and sets the metric `source_stopped`; the service keeps retrying every interval (at least 300 s, default 900 s) so a rotated key is picked up without a restart.
- Tested: 21 tests of the adapter (fake AIRA server plus a real MariaDB) and the whole shared-service suite (199 tests) on MariaDB 10.11.20 (the server's line) and 11.8.10.

## Things that must not be forgotten

- The AIRA key was pasted into a chat on 2026-12-30. Treat it as exposed and rotate it once the server file is in place.
- Helpdesk's task-form employee list (`api/task.py get_hrms_employees`) can now read `employee_ref` from the Read API through `helpdesk/integrations/shared/employees.py`. Off unless the site config key `nxerp_shared_employees` is set; it answers from the copy only when the AIRA sync reported success in the last 45 minutes, and otherwise (off, down, denied, empty, stale) asks AIRA exactly as before. Display only: `employee_access.py` and the AIRA identity mapping never use it (a test asserts that).
- Attendance: no endpoint was found. A read-only probe of `aira.nxsys.in` on 2026-12-30 got 404 for `/api/external/attendance/`, `/attendances/`, `/employees/attendance/`, `/leaves/`, `/leave/`, `/departments/` and the usual schema/docs paths; only the employee list answers. Attendance (and anything like it) needs the AIRA team to add a read-only endpoint first. It would be a new contract `employee_presence` (employee id, date, plain status, no times and no leave reason).
- The Frappe capture hooks never fire for `aira_hrms` (it is never an installed app) and Frappe feeds answer 422 for it, which the rebuild and reconcile already skip.
