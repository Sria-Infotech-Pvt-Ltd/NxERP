# NXERP progress

Resume point for the next session. Update this file in every PR that changes phase status.

## Phase status

| Phase | Status |
| --- | --- |
| 1: Audit, research, ADRs, foundation | **Complete locally; not yet pushed** (see "Publishing") |
| 2: Platform access layer and server-side enforcement | **Complete locally; not pushed, no PR** (see "Phase 2") |
| 3: Unified login, launcher, routing | **Complete locally and browser-verified (55/55); not pushed, no PR** |
| 4: Helpdesk parity, CI/CD, release readiness, acceptance | **Built locally; nothing ran on GitHub; see `docs/acceptance/acceptance-report.md`** (9 BLOCKED-NEEDS-OWNER, most others PARTIAL) |

## Project Budgeting tasks in the Helpdesk task list (2026-12-21)

Owner requirement: tasks created in Project Budgeting appear in the Helpdesk task list; managers see all, an employee only
their own. DECISION (owner, 2026-12-21): one-way copy from PBT's `GET /tasks/` change feed every 5 minutes, read-only in
Helpdesk, employee matched through a new **AIRA Employee ID** on HD Agent, `needs_attention` → Blocked, comments and files
allowed, no overdue reminders, no deletion check. Off unless site setting `PBT_TASK_SYNC` = 1. Spec: `apps/helpdesk/docs/tasks.md`
("Project Budgeting task sync"). Changed: `pbt.py`, new `pbt_task_sync.py`, `mapping.py`, `hd_task.py` / `.json` (new fields),
`hd_agent.json`, `api/task.py`, `hooks.py`, `TaskPage.vue`, `TaskSideAttachments.vue`, `taskMeta.ts`, `test_utils.py`, new `api/test_pbt_task_sync.py`.
FACT (2026-12-21, isolated throwaway containers: image 0.0.1-228d56e3cc45 with the repo's apps/helpdesk mounted read-only,
own MariaDB 11.8 and Redis, temporary site; all removed afterwards): `test_pbt_task_sync` 21/21, `test_task` 98/98,
`test_task_integrations` 56/56 pass, none skipped. The first run found a real bug (an unmatched employee's task got the
`assigned_to` field's "current user" default, Administrator); fixed by deriving the assignee in `HDTask.set_default_assignee`.
Two `test_task` expectations were updated for the new Source column and quick filter.
FACT (2026-12-21, local preview on hd.example.test, owner-approved): backups first (scratchpad hd-step2-backup, -backup2); the
8 backend files copied into `nxerp-hd-backend-1` only and verified; frontend built in a throwaway container from the image;
`bench migrate` on hd only (11 HD Task fields + `aira_employee_id`, unique index on `pbt_task_id`); the new Scheduled Job Type
`pbt_task_sync.sync_tasks` set **stopped** (the scheduler and worker still run the image code); the 50 other jobs unchanged;
only the backend restarted. `PBT_TASK_SYNC` not set. Preview tasks kept for the owner: TASK-0001 "[Preview] Helpdesk task",
TASK-0002 "[Preview] Project Budgeting task" (made from a fake feed through `run_sync`, no network). Chrome: Source column and
filter, read-only notice, no status or cancel actions, edits refused (422/417 "This task comes from Project Budgeting"),
comment and attachment work on TASK-0002, TASK-0001 editable; no other console or network errors; no backend, worker or
scheduler errors; Error Log empty. NOT RUN: anything against the live PBT server. AT DEPLOYMENT: un-stop the job. The employee
"my tasks" endpoint the owner will send later is not used yet.

### Phase 3: security, AIRA matching, deleted tasks, rate limits (2026-12-22)

PBT's handoff document and answers (2026-12-22) are recorded as the contract in the spec. DECISION (owner, 2026-12-22):
tasks deleted in PBT become Cancelled ("Removed from Project Budgeting"), never deleted; unmatched and freelancer tasks are
kept for managers only; AIRA IDs are matched automatically by email, managers alone may correct them, and a manual
correction is never overwritten. The "employee tasks" endpoint (`/tasks/?assignee_code=`) is not needed: the central feed
plus Helpdesk permissions already give each employee their own tasks.
Implemented (repo only): `aira_mapping.py` (new, hourly match), `hrms.get_employee_directory`, `pbt.get_project_tasks_page`,
`pbt_task_sync.py` rewritten (stored `{since, page}` cursor for inclusive paging, daily check `reconcile_tasks`, reassignment,
hourly request budget, pauses on 401/429/5xx, task link `/task-management?taskId=`), `hd_agent.py` (`protect_aira_mapping`,
`reassign_pbt_tasks`) and `.json` (`aira_mapping_source`, `aira_mapped_on`), `hd_task.py` (`protect_pbt_task_deletion`) and
`.json` (`pbt_removed_on`, subject length 255), `api/task.py` (delete false and task link for synced tasks), `hooks.py`
(daily_long reconciliation, hourly AIRA match), `TaskPage.vue` / `taskMeta.ts` (link text, removed notice), `test_utils.py`
helpers, new `api/test_aira_employee_mapping.py`, more tests in `api/test_pbt_task_sync.py`; spec rewritten.
FACT (2026-12-22, isolated throwaway containers suffixed pbtp31222145801, same recipe as Step 1, all PBT/AIRA calls mocked):
`test_pbt_task_sync` 41/41, `test_aira_employee_mapping` 14/14, `test_task` 98/98, `test_task_integrations` 56/56,
`test_hd_agent` 22/22, `test_hd_saved_reply` 32/32, `test_hd_saved_reply_actions` 17/17, `tests.api.test_article` 11/11,
`tests.api.test_doc_fields` 10/10, `tests.test_core_comments` 22+6, `tests.test_manager_mentions` 3/3; none skipped.
`test_hd_ticket`: 102 pass, 35 errors, all `ModuleNotFoundError: No module named 'freezegun'` (the image has no freezegun;
not related to this change). The tests found a real bug: `frappe.db.set_default` clears the whole site cache, which wiped
the pause and the request counter on every page; the cursor is now written to `DefaultValue` without clearing caches.
NOT RUN: the frontend build (two small template/type changes), anything on the local hd preview (it still runs the
2026-12-21 code; TASK-0001 / TASK-0002 untouched), anything against the real PBT or AIRA servers.
AT DEPLOYMENT (in addition to the above): migrate (new HD Agent fields, `pbt_removed_on`, subject 255); the scheduler and
worker must run the new image; set `PBT_API_*`, `HRMS_API_*` (a key from the AIRA team) and only then `PBT_TASK_SYNC` = 1;
run the AIRA match once and review unmatched agents; to delete the preview task TASK-0002 after this code is deployed, the
deletion protection must be bypassed deliberately (`flags.from_pbt_sync`) by an administrator.

### Phase 3 review fixes (2026-12-22)

Implemented (repo only): `HDAgent.protect_active_flag` (only managers/Administrator activate or deactivate an existing
agent); one rolling-hour limiter for **every** PBT request (`pbt.request` → `pbt.reserve_request`, atomic Redis Lua,
retries counted through a new `before_attempt` hook in `client.get_json`; 1,100 total, 900 for scheduled jobs, so staff
project lookups are counted and keep ≥ 200); the old clock-hour counter removed; project-task rows that lack documented
fields (`pbt.TASK_FIELDS`) or a newer `updated_at` never overwrite a stored task. Worst case per rolling hour: jobs 900,
everything 1,100 (< 1,200). freezegun: a Frappe dev dependency (`~=1.5.5`); the repo's dev stack and CI already run
`bench setup requirements --dev`, only the ad-hoc image-based test recipe lacked it, so no repo change.
FACT (2026-12-22, throwaway containers suffixed pbtp3r1222153346 with freezegun 1.5.5, all PBT/AIRA calls mocked): full
`run-tests --app helpdesk` 834 tests: 792 pass, 0 failing on Helpdesk logic, 42 BLOCKED in `test_erpnext_integration`
(41) and `test_erpnext_hd_settings` (1): `Customer` DocType missing because the throwaway site has no ERPNext. Among the
passes: `test_hd_ticket` 137/137 (previously 35 blocked by freezegun), `test_pbt_task_sync` 47/47, `test_aira_employee_mapping`
16/16, `test_hd_agent` 22/22. Throwaway resources removed; Docker containers, volumes and networks identical to before;
staged changes byte-identical; local hd preview untouched (TASK-0001 / TASK-0002 present).

### Phase 4: local Helpdesk preview updated (2026-12-22)

FACT: the 12 Phase 3 runtime files were copied into `nxerp-hd-backend-1` and `nxerp-hd-queue-worker-1` (byte-identical
to the repo), the frontend was rebuilt in a throwaway container and copied into the backend, and `hd.example.test` was
migrated. Only the hd backend and queue worker were restarted; the scheduler was not changed. All three PBT/AIRA
Scheduled Job Types (`sync_tasks`, `reconcile_tasks`, `sync_aira_employee_ids`) are **stopped** and have never run.
No PBT/HRMS URL, key or `PBT_TASK_SYNC` is configured. Browser check (Playwright, system Chrome): PB task read-only
(edit, status, set_value, delete refused), local task editable, an agent cannot change their own active flag or
AIRA ID, a manager can, the AIRA fields show on the HD Agent form, and the "Open in Project Budgeting" link is absent
because no PB URL is set. TASK-0001/TASK-0002 kept (comments and attachment intact). Backups are in the session
scratchpad only (not durable). The scheduler container still has the image's code (it only enqueues by method name).

### AIRA contract update (2026-12-23, repo only)

AIRA confirmed its employee API (fictional sample; no real key or response yet). `hrms.get_employee_directory` now sends
`include_inactive=true`, reads `data.results` / `data.total_pages`, keeps only `employee_id`, `email`, `is_active` (one
row per id) and treats `"status": "error"` as a failure; field guesses removed. `aira_mapping.run_matching` refreshes
ids every run (AIRA ids can be corrected), clears a mapping only on evidence (agent or employee inactive, id now listed
for another email), keeps an id missing from the list for 2 runs and clears it on the 3rd (DefaultValue
`hd_aira_missing_runs`), releases moving ids before setting (swaps), and counts manual ids AIRA no longer backs as
`manual_review`. FACT (2026-12-23, throwaway containers airac1223122144, all calls mocked): `test_aira_employee_mapping`
25/25 (9 new), `test_task_integrations` 56/56, `test_pbt_task_sync` 47/47, `test_hd_agent` 22/22, `test_task` 98/98.
Local preview not updated (still the 2026-12-22 code). Open: PB's reply mentions a Helpdesk endpoint
`helpdesk.api.pbt_inbound.get_tasks` that does not exist (the agreed design is one-way, PB → Helpdesk).

### AIRA safeguards (2026-12-23, repo only)

`hrms.get_employees` (task-form Employee list) caches a complete, non-empty list in Redis for 300 s (read from Redis,
not Frappe's per-request copy); failed, page-capped or empty reads are never cached; the hourly match never uses the
cache. `aira_mapping.run_matching` changes nothing on a successful empty list (`empty_list`, logged by the hourly job).
Email changes in AIRA stay privacy-first (mapping cleared, manager review). `pbt.clean_description` comment corrected;
host-generated `__pycache__` removed. FACT (2026-12-23, throwaway containers airas1223125325, all calls mocked):
`test_aira_employee_mapping` 29/29, `test_task_integrations` 65/65, `test_pbt_task_sync` 47/47, `test_hd_agent` 22/22,
`test_task` 98/98. Full `run-tests --app helpdesk` 856 tests: 810 pass; 42 BLOCKED (ERPNext `Customer` DocType absent:
`test_erpnext_integration` 41, `test_erpnext_hd_settings` 1); 4 `test_hd_customer` errors were Frappe's user-creation
throttle (60 users/hour) on the reused throwaway site; with `throttle_user_limit` raised there, `test_hd_customer` 27/27.
Local preview not updated.

### AIRA review counts and connection check (2026-12-23, repo only)

B: `aira_mapping.run_matching` counts `unmatched_active` (active, not manually mapped agents left without an id; agents
kept for a missing run excluded); `report_review_counts` logs unmatched_active / ambiguous / conflicts / manual_review
as counts only, once per change (DefaultValue `hd_aira_review_counts`). No mapping or permission changes. C: new
`aira_connection_check.check_aira` (bench execute only, not whitelisted, not scheduled): one GET page_size=1, no retry,
no redirects, returns HTTP status, status word, paging numbers and field names only; nothing logged, cached or stored.
Not run against AIRA. Change A (email-change policy) deliberately not done: waiting for AIRA to confirm whether
employee_id is permanent (their two replies conflict). FACT (2026-12-23, throwaway containers airab1223154759, all
calls mocked): `test_aira_employee_mapping` 40/40 (11 new); full `run-tests --app helpdesk` 867 tests: 825 pass, 42
BLOCKED (ERPNext `Customer` DocType absent). Local preview not updated.

### Redirect refusal and preview update (2026-12-23)

`client.get_json` (every PBT and AIRA call) now sends `allow_redirects=False` and refuses any 3xx as "<service>
answered with an unexpected redirect" (status kept, Location not shown, no retry; 429 retry unchanged; PBT jobs back
off). NXDESK shared-data clients untouched. FACT (throwaway containers redir1223161323, all calls mocked):
`test_task_integrations` 69/69 (4 new redirect tests), `test_pbt_task_sync` 47/47, `test_aira_employee_mapping` 40/40;
full suite 871 tests: 829 pass, 42 BLOCKED (ERPNext absent; `throttle_user_limit` raised on that throwaway site only).
Local preview updated (backend + worker: `client.py`, `aira_mapping.py`, new `aira_connection_check.py`; restarted, no
migration): files identical to repo, backend healthy, logs clean, counts-only review log verified by a rolled-back dry
run with a fictional AIRA list, connection check present but not run, jobs stopped, TASK-0001/0002 intact.

### Employee notes, cleaner screens, automatic sync, AIRA Employees screen (2026-12-29, owner-approved)

- Employees may add and see comments and files on their own Project Budgeting tasks (Helpdesk-only notes; the task
  stays read-only; no emails, no file removal). Files go through `helpdesk.api.task.upload_note_file`.
- Screens: employees no longer see Create on Contacts/Customers, nor Knowledge Base selection/category actions
  (Share kept).
- Automatic sync ON (owner decision): site config `PBT_TASK_SYNC=1`; Scheduled Job Types `sync_tasks` (every 5 min)
  and `reconcile_tasks` (daily) un-stopped; `sync_aira_employee_ids` stays stopped. First automatic run 18:02, no
  errors.
- New Settings → AIRA Employees (Super Admin only): every active AIRA employee with Helpdesk account state and
  synced task count; one cached read-only AIRA call; nothing created.
- Tests: 28 employee tests; full suite 960, 918 pass, 42 need ERPNext. Throwaway HTTP 13/13 for the new parts.
  Preview: backup 20261229_175356, rolled-back checks 7/7, images `...:employee4-20261229`
  (rollback `...:employee3-20261229`).

### Employees work in the agent screens, limited to their own work (2026-12-29, owner-approved)

- Owner decision: same menu as admin (Dashboard, Tickets, Knowledge Base, Customers, Contacts, Tasks), but each
  employee sees only their own work. Settings hidden. Employees appear in the ticket "Assign to" list and can reply
  on tickets assigned to them.
- On approval (AIRA match or Super Admin) Helpdesk switches on an HD Agent record + Agent role; on rejection/removal it
  switches them off (never deleted). Employees approved earlier get this at their next login (no AIRA call).
- Server rules (new `helpdesk/employee_scope.py`): tickets only assigned to them (exact JSON match), no ticket
  creation; tasks = own Helpdesk tasks + own Project Budgeting tasks read-only (no comments/files/emails on those);
  no task creation and no AIRA/PB lookups; Knowledge Base, Contacts, Customers read-only; dashboard only their own.
- Tests: 26 employee tests; full suite 958, 916 pass, 42 need ERPNext (baseline). Throwaway HTTP check through the
  NXERP gate 38/38 + own dashboard. Preview: backup 20261229_170059, rolled-back checks 16/16, data unchanged,
  images `...:employee3-20261229` (rollback `...:employee2-20261229`). Jobs and sync still off.
- Not hidden in the screens yet (server refuses with an error): some edit buttons on contacts, customers and
  knowledge-base category menus.

### Employees see their own Project Budgeting tasks (2026-12-29, owner-approved)

- Employees use "Sign up" on the normal login page (owner decision: no separate page; Helpdesk overrides
  `frappe.core.doctype.user.user.sign_up`). Frappe emails a set-password link (the confirmation step).
- At first login Helpdesk reads AIRA once (read-only) and compares the email: one active match = approved
  automatically; otherwise the request waits for the Super Admin.
- Super Admin: Helpdesk Settings → Employee Requests. Approve by choosing the AIRA employee ID (from synced tasks, no
  AIRA call) or reject / remove access.
- Employees (role HD Employee, no desk access) see only their own synced tasks, read-only, at `/helpdesk/my-tasks`.
  No tickets, no agent pages, no comments or attachments (owner to decide later).
- New: doctype HD Employee Access, role HD Employee (patch `add_hd_employee_role`), `api/employee_access.py`,
  `integrations/external/employee_access.py`, `on_session_creation` hook, nxerp registry portal role, frontend pages.
- Tests: 16 new unit tests; full suite 948, 906 pass, 42 need ERPNext (baseline). Throwaway HTTP flow passed.
- Preview: backup 20261229_132306; migrate added only the role, the table and the patch record; tasks unchanged;
  rolled-back flow check 24/24 with a fake AIRA; images `...:employee-20261229` (rollback `...:superadmin-20261229`).
  Jobs and sync still off.
- Same day: `/employee-signup` removed; login-page sign-up tested (17 unit tests, HTTP in throwaway); preview images
  `...:employee2-20261229`. New Project Budgeting tasks arrive only when a sync runs (sync jobs are stopped).
- 2026-12-29 (owner-approved): one manual Project Budgeting sync on the preview: 1 request, 1 task created
  (TASK-0006, unassigned), 0 failed. Jobs and PBT_TASK_SYNC still off.
- Known: `/desk` returns 500 for any website user on this stack (pre-existing, also HD Customers).

### Project Budgeting tasks: Super Admin only (2026-12-29, owner decision)

DECISION (owner): only the Administrator user and System Managers reach synced Project Budgeting tasks; the Agent
Manager role alone never does. Desk Assign To and sharing are refused for synced tasks for everyone. Helpdesk's own
tasks keep their rules. Synced tasks stay unassigned and read-only.
FACT, code (Helpdesk, uncommitted): `hd_task.py` (`can_access_pbt_tasks`, `is_pbt_task`, HD Task list and document
rules, Comment and File list rules, `file_has_permission`, ToDo and DocShare guards); `hooks.py` (those hooks plus
`override_doctype_class` File); new `overrides/file.py` (Frappe's private-file download skips has_permission hooks
and lets an uploader through); tests: 7 new in `test_pbt_task_sync.py`, 4 updated to the new rule.
FACT, tests: throwaway full suite 932, 890 pass, 42 need ERPNext (same as before); real HTTP 98/98 per role.
FACT, preview: backup 20261229_105700; images `...:superadmin-20261229` (rollback `...:airanoop-20261228`);
temporary users in one rolled-back transaction 82/82; HTTP as Administrator and Guest 12/12; data identical to
the snapshot before rollout. No migrate, no AIRA or PB calls, jobs and sync still off.
FACT: on a site with `nxerp` installed, a System Manager also needs Helpdesk staff access ("NXERP Access:
Helpdesk", Agent or Agent Manager), by the platform app gate (ADR-003); the Helpdesk task pages need an agent record.

### Project Budgeting tasks managed by Helpdesk administrators only (2026-12-28, owner decision)

DECISION (owner): no HD Agent accounts or AIRA linking for employees; administrators manage every synced task.
Changed (repo, uncommitted): `hd_task.py` `set_default_assignee` leaves `assigned_to` empty for synced tasks;
`pbt_task_sync.expected_assignee` returns None; new idempotent patch `clear_pbt_task_assignees` (+ `patches.txt`);
tests updated in `test_pbt_task_sync.py` (5 + 1 new patch test) and `test_aira_employee_mapping.py` (7). PBT assignee
and AIRA Employee ID stay on each task (`pbt_assignee_*`, `hrms_employee_*`). Helpdesk's own tasks unchanged. AIRA
link code, fields and menu left in place (grant nothing now). DECISION (owner, option ii): the hourly AIRA job stays
registered in `hooks.py` (so migrate keeps its Scheduled Job Type record) but `aira_mapping.sync_aira_employee_ids`
does nothing; the former body is `run_hourly_job`, no longer scheduled. FACT: 330/330 affected tests incl. a new
test that the scheduled job makes no AIRA call with the sync on; on the preview (backup 20261228_173925, images
`...:airanoop-20261228`) backend and worker made 0 HTTP attempts with the sync forced on in memory; job records unchanged.
FACT (throwaway containers): affected modules 329/329; full suite 924: 882 pass, 42 BLOCKED (ERPNext absent).
FACT (local preview, after backup 20261228_171934): only the new patch ran (TASK-0003 unassigned, history kept);
temporary test agent link removed, agent inactive, user disabled, nothing deleted; backend/worker run images
`nxerp-hd-preview-{backend,worker}:adminonly-20261228` (override updated; p123 images kept for rollback); admin sees
all 5 tasks, synced tasks read-only with comments, files and PB links; jobs stopped, `PBT_TASK_SYNC` unset.

### AIRA identity linking, Phases 1-3 applied to the local preview (2026-12-24, owner-approved)

FACT (hd.example.test only): backups first (scratchpad `phase7-backup`: bench backup with files 20261224_134347, site
config, backend and worker copies of the 9 changed files); the 13 runtime files copied into `nxerp-hd-backend-1` and
`nxerp-hd-queue-worker-1` (sha256 equal to the repo; scheduler left on image code); `bench migrate` ran only
`helpdesk.patches.require_confirmed_aira_links` (0 agents had an AIRA id, so no data changed); only backend and worker
restarted. A rolled-back dry run with a fictional AIRA list (no outside calls) showed confirm, hourly pause on email
change, missing-twice pause, no change on AIRA errors, and task access following the link. Browser check on a temporary
fictional agent: suggestion headline, menu per state, Confirm needs a check first, Check in AIRA answers "HRMS
integration is not configured" without an outside request, Pause with reason, Remove link; fields read-only,
fingerprint field hidden (System Manager form data still carries it, as designed). The 3 jobs stay stopped; only
`PBT_WEB_URL` among PBT_/HRMS_ settings; TASK-0001/0002 with comments (1/2) and attachment (1) unchanged. Left in place:
Frappe's deletion records (Deleted Document, "Deleted" comments) for the temporary agent and 5 dry-run Error Logs, and the
temporary user's Contact "aira-preview-check Agent".

### AIRA identity linking, Phase 3: hourly link check and check limits (2026-12-24, repo only)

The hourly AIRA job (still gated by `PBT_TASK_SYNC`) now holds a file lock, reads AIRA's whole list once, checks every
Confirmed link (`aira_verification.py`), then suggests from the same read. A link is paused at once (id, fingerprint
and confirmation kept; tasks back to managers; fixed safe reason; timeline note) when the id moved to another record,
records conflict, the employee is inactive, or the email no longer matches the fingerprint or cannot be verified
(including after an encryption-key change). DECISION (owner): absent from the first complete read -> exactly one more
complete read; absent again -> paused; listed -> judged on that read; a failed, empty or incomplete read is never
evidence. Paused links return only through Confirm AIRA Link. Manager checks: 20 actions per manager per hour and a
site-wide 300 AIRA requests per hour, refused before or during the read, storing nothing. Logs counts only.
FACT (throwaway containers aira3p1224132424, all calls mocked): `test_aira_employee_mapping` 91/91 (26 new),
`test_hd_agent` 22/22, `test_pbt_task_sync` 47/47, `test_task_integrations` 70/70, `test_task` 98/98; full suite
923 tests: 881 pass, 42 BLOCKED (ERPNext absent). Local preview not updated (Docker Desktop was restarted by the owner on 2026-12-24; preview
containers came back on their earlier code, jobs still stopped).

### AIRA identity linking, Phase 2: manager confirmation and email fingerprint (2026-12-23, repo only)

HD Agent form (`hd_agent.js`): managers get an "AIRA Link" menu (Confirm AIRA Link / Confirm a different employee,
Pause with a reason, Remove link); agents see read-only fields and no menu. Confirming (`api/aira_link.py` ->
`integrations/external/aira_link.py`) reads the whole AIRA list and the detail record afresh, refuses unlisted,
inactive, email-less, duplicate-conflicting, shared-email (ambiguous), already-linked or changing records and any AIRA
failure, needs the manager's "same person" tick, then stores Confirmed, id, confirmed by/on and `aira_email_fingerprint`
= `v1:` HMAC-SHA256(normalised email, key derived from the site encryption key); the email is never stored, logged or
sent to the browser, and the fingerprint is permission level 1 (System Manager read only). Confirmed and the id can no
longer be set by hand; every link change adds a timeline note. `hrms.read_directory_rows` keeps duplicate rows. The
HD Agent form gets its own Availability section (fixes a Phase 1 layout slip). FACT (throwaway containers
aira2p1223180137, all calls mocked): `test_aira_employee_mapping` 65/65, `test_hd_agent` 22/22, `test_pbt_task_sync`
47/47, `test_task_integrations` 70/70, `test_task` 98/98; full suite 897 tests: 855 pass, 42 BLOCKED (ERPNext absent).
FACT: browser check on that throwaway site with a fictional in-container AIRA: the whole dialog flow works, no email in
any response, no outside requests, no page errors; an ordinary agent got 403 on all four actions and on a direct status
change and never received the fingerprint. Local preview not updated.

### AIRA identity linking, Phase 1: confirmed links only (2026-12-23, repo only)

DECISION (owner, after AIRA said employee_id is not permanent and email can change): an Agent Manager confirms every
AIRA link; only a Confirmed link of an active agent grants Project Budgeting employee tasks. HD Agent gains
`aira_link_status` (Not linked / Suggested / Confirmed / Paused), `aira_suggested_employee_id`, `aira_pause_reason`,
`aira_confirmed_by`, `aira_confirmed_on`, `aira_email_fingerprint` (empty until Phase 2), `aira_record_id` (empty until
AIRA provides it); `aira_employee_id` holds a confirmed id only. `mapping.map_aira_employee(s)_to_user(s)` requires
Confirmed + active + enabled user and drives PBT sync, reassignment, Helpdesk tasks with an HRMS employee and the
employee pickers; `map_emails_to_users` is removed (no email-only assignment anywhere). The hourly match only suggests
(Not linked agents only, never writes the id). Patch `require_confirmed_aira_links` turns every earlier id (Automatic or
Manual) into a suggestion and unassigns its synced tasks. FACT (throwaway containers aira1p1223171554, all calls
mocked): `test_aira_employee_mapping` 47/47, `test_hd_agent` 22/22, `test_pbt_task_sync` 47/47,
`test_task_integrations` 70/70, `test_task` 98/98; full suite 879 tests: 837 pass, 42 BLOCKED (ERPNext absent). FACT:
a site built with the pre-Phase-1 code (fictional agents and tasks), then `bench migrate` with the new code: both
earlier ids became Suggested, their tasks unassigned, comments and files kept, source/date kept, a Version recorded,
second patch run changed nothing. Local preview not updated; Phase 2 (confirm UI, fingerprint) waits for approval.

## Linked products: AIRA HRMS and Project Budgeting (2026-12-17)

Branch `hybrid/phase-8-cutover`. Owner decision: AIRA HRMS is no longer "Coming soon", and Project Budgeting gets a card. Both are **linked products** (`LINKED` in
`nxerp/public_catalog.py`, presented by `public_site.present_linked`). Their pages (`/products/aira-hrms`, `/products/project-budgeting`) have "Get started" and "Log in"
buttons that open the app's own site (`https://aira.nxsys.in/`, `https://project.nxsys.in/`). The page says sign-in happens there. NXDESK does not sign anyone in to them,
provision users or enforce access: they are not registry apps. `CLAUDE.md` exception updated. Solutions and Roadmap pages show them as "Linked".
Project Budgeting logo supplied by the owner (`public/images/project-budgeting-mark.png`, `project-budgeting-logo.png`); its tagline, summary and four features are taken from the
application's own screens (pipeline and quotes, milestone budgets against actual cost, vendors and freelancers with approvals, invoices, margin and reports) and need the owner's confirmation.
DECISION (owner, 2026-12-18): sign-in is per application today, so every "one sign-in" claim in the public copy was replaced (`branding.TAGLINE`, home, products, platform page,
footers, sign-up and welcome panels). The home product grid (`.nxp-grid--3`) keeps at most three cards per row and centres an incomplete last row.
NOT VERIFIED: the unit tests (`test_public_catalog`, `test_public_site`) and browser tests were updated but not run; the running Docker image does not contain this change until it is rebuilt.

DECISION (owner, 2026-12-21): the NXDESK public pages belong to the NXDESK (identity) site only. On an app site (`nxerp_site_role = "app"`) with site config
`nxerp_public_site_url` set, `public_site.send_to_public_site()` sends Home, Products, product pages and the catalogue pages to the same path on
that site (302). Without the setting nothing changes. `/`, `/login`, sign-up, get-started (a product's sign-up lives on its own site; id has none for a peer: sending them there gave a 404),
update-password, the launcher and the apps themselves stay on the app site. The "Sign in with NXDESK"
key is not used for the address because locally it still points at `id.example.test`. App sites also set `nxerp_keep_login_home = 1`, so a guest's `/` is the app's sign-in page.
FACT (2026-12-21, local isolated stack): the three `TestPublicPagesOnAppSites` tests passed in the hd container; curl and Chrome showed hd and erp public paths
redirecting to `id.localhost:8080` and the app paths unchanged. Production hd and erp need both site-config keys at deployment.

## Per-app login branding and India Compliance tile (2026-11-23)

Branch `hybrid/phase-8-cutover`. FACT (browser-checked on the local stack): the Helpdesk login (`hd.localhost:8180/login`) shows "Sria Helpdesk" (hero, tagline, features, card, copyright); the identity site shows "NXDESK"; the ERP site keeps its NXERP look.
`www/login.py` `login_brand()` picks the variant from the registry, so a new entry (HRMS, ...) gets its own login with no per-app code: NXERP keeps its artwork, every other product shows its registry display name, tagline, summary and features (no logo artwork exists for Sria Helpdesk, so its name is written as text).
`install.ensure_site_branding()` (after_install and after_migrate) sets Website Settings, System Settings and the registry-declared brand settings (`brand_settings`, HD Settings for Helpdesk) to the product name, only where the value is empty, stock or the old NXERP default.
"Sign in with ..." on app sites now says NXDESK (the identity site).
India Compliance: the registry entry for ERPNext declares `desk_apps=("india_compliance",)`; the launcher keeps that app's own tile for holders of the ERPNext grant. FACT: the apps screen on `erp.localhost:8180/desk` shows ERPNext and India Compliance.
Local-only note: the running erp container had no `sites/assets/india_compliance` link (image built before the app was added), so the tile icon was broken until the link was created by hand; an image built from `deploy/apps.json` links it at build time (ASSUMPTION, not rebuilt here).
Tests: `tests/test_login_brand.py` (6) plus add-app checklist, registry, routing, themed pages and public-site suites pass on the all-apps scratch site. Update: the owner supplied the Sria Helpdesk logo; it is `public/nxerp_login/images/sria-helpdesk-logo.png` (wide, login card, registry `wordmark`) and `sria-helpdesk-mark.png` (square, registry `logo`), browser-checked on `hd.localhost:8180/login`. Not done: the `splash_image` hook and email templates still carry NXERP defaults.

## Hybrid database programme, Phase 0: identity, ecosystem registry, worktrees (2026-11-18)

Branch `hybrid/phase-0-foundation` (from `feat/nxdesk-onboarding` at `8a4910610`). Not pushed, no PR. Documentation only: no application code, deployment configuration or production was touched.

**Done:** NXDESK shown as the umbrella in `README.md`, `docs/README.md`, `docs/architecture/overview.md`, `CONTRIBUTING.md` and the platform README (titles and intro lines only; technical identifiers unchanged);
planning registry for existing, planned and proposed applications in `docs/ecosystem/` (README plus `application-registry.md`); branch and worktree rules in `docs/governance/hybrid-programme-workflow.md`
(no `hybrid/track-*` branches, stacked phase branches, merge commits, one ADR-009 owner).

**Left alone on purpose (recommendations, not changes):** `hooks.py` `app_description`, `apps/nxerp_platform/pyproject.toml` description, the Frappe module name "NXERP Platform" (`modules.txt`, two DocType JSON files, one test),
the Dockerfile image label, the issue-template text, and historical documents (ADR text, audit, research, evidence), which ADR-008 says to read as "NXDESK platform". `README.md` still describes the old two-folder
workspace (`frapper sria/`), which ADR-007 superseded: a topology fix, separate from naming.

**Open for the owner:** scope and priority of Project Management, Budget Management and CRM, push access for the branch chain.

## Public site design pass (2026-11-13)

Same branch (`feat/nxdesk-onboarding`). Owner request: the entry page looked flat and needs more modules. Added: grouped header menus (Products, Platform, Solutions, Company; a menu panel on small screens), a richer footer,
a deeper home page (capability chips, products, solutions by team, how it works, closing band), seven information pages (`/platform`, `/security`, `/solutions`, `/roadmap`, `/company`, `/partners`, `/get-in-touch`) driven by
`nxerp/public_catalog.py`, and **AIRA HRMS** as an announced product ("Coming soon", logo supplied by the owner in `public/images/`; not installed, no sign-up). The structure of the reference site was used only as inspiration
(grouped nav); all copy and design are our own, since that site's content is licensed CC-BY-NC-SA. DECISION (owner instruction): an announced product may be shown if clearly labelled; CLAUDE.md records the rule.
Page copy makes no customer, award, certification or uptime claim (a test checks for such words).

## NXDESK plan, Phase 2: accounts, get-started, onboarding (2026-11-12 / 13)

Branch `feat/nxdesk-onboarding`, **branched from `feat/nxdesk-public-site` (Phase 1), because Phase 1 is not merged into `develop`**. Not pushed, no PR. Merge Phase 1 first, then this.

**Built:** `/signup`, `/get-started`, `/welcome/<key>` (wizard and pending view), the no-access "Request access" button; DocTypes `NXERP Access Request` and `NXERP Onboarding`;
`nxerp/onboarding.py` + `api/account.py`, `api/onboarding.py`, `api/access_request.py`; router honours `/welcome/<key>`; `install.sync_signup_setting` + patch `enable_signup_when_configured`;
runbook `docs/runbooks/onboarding.md`; routes, code map and UI contract updated.

**Facts found (Step 0):** Website Settings `disable_signup` was 1; Portal Settings `default_role` is **HD Customer**, which Frappe's `sign_up` adds to every signup (a Helpdesk portal role), so the wrapper removes it
unless the product's policy is `open_portal`; Frappe's `sign_up` returns "Already Registered" for a known email (the wrapper hides that), creates a Website User, and `mute_emails` = 1 on the dev site drops mail
(runbook section 4). Helpdesk `open_portal` needs a Contact and HD Customer record (Helpdesk internals), so **Helpdesk stays `request_access`**; `open_portal` is implemented generically (portal role only) and unit-tested with a patched registry.

**Decisions:** approving also gives the `Desk User` role (staff access ignores Website Users, and self-signed accounts are Website Users); product roles stay the administrator's call.
The login stylesheet is untouched: the new forms reuse its markup classes. Browser test `onboarding.test.mjs` was run against the dev site (not via `run.sh`).

**Verified by execution (FACT):** `onboarding.test.mjs` 7/7 (signup closed by default; Products to Get started to Create account to verification link read from a captured email to set password to `/welcome/helpdesk`
to wizard to request; exactly one Pending request and the gate still sends the user to `/nxerp/no-access`; the Request access button; an administrator approves through `decide`, deciding twice changes nothing, and the
user opens `/helpdesk`; 320px overflow, labels and Tab focus on every new page; screenshots at four widths in light and dark in `docs/evidence/ui/phase2/`). Python: `test_onboarding` 28, `test_onboarding_pages` 17, routing 31, scaffold, site assets,
registry and public site all OK; the full suite (259 tests) before the last two small test fixes showed the same 4 failures as the Phase 1 baseline plus one test of mine that was then fixed (a CSRF token only exists once a page issued one).
Login and no-access (without `?app`) are pixel-identical to baseline (`phase2/baseline` vs `phase2/after`). Rate limit: 12 calls to `sign_up` gave `403` x10 then `429` x2.
Not re-run after the final edits: the whole Python suite once more, the Phase 1 browser suite, `run.sh`. `submit` and `save_step` limits (10 and 60 per hour) are by decorator and were hit by accident, not tested on purpose.

## NXDESK plan, Phase 1: public site (2026-11-11 / 12)

Branch `feat/nxdesk-public-site` (off `develop`). Not pushed, no PR. Owner decisions D1 to D5 are in ADR-008 and `docs/design/ui-contract.md`.

**Built:** ADR-008 (NXDESK umbrella, NXERP / Sria Helpdesk display names; technical names unchanged); `nxerp/branding.py` (one place for names, logo paths, support link; typographic wordmark until logo files exist);
registry presentation fields and copy limits; public Home (`/` for guests), `/products`, `/products/<key>` (`nxerp/public_site.py`, `www/nxerp/home|products|product.*`, `templates/includes/nxdesk/`, `public/css/nxerp-site.css`);
`docs/design/ui-contract.md`; routes doc. Nothing creates an account or grants access.

**Decisions:** only a guest's `/` is re-pointed (hook `get_website_user_home_page`); signed-in users keep Frappe's answer so the router still decides. Kill-switch `nxerp_keep_login_home`. Registry gained `display_name` (not in the brief's field list) so the launcher keeps "ERPNext" / "Helpdesk" unchanged while public pages say "NXERP" / "Sria Helpdesk".

**Open (not done on purpose):** `/get-started` is a 404 until Phase 2 (the "Get started" buttons and the three steps point at it); the launcher tiles still say ERPNext / Helpdesk; the login still carries NXERP logo images and copy; the favicon is the existing NXERP one (placeholder); a signed-in non-holder sees "Get started" (request-access is Phase 2).

**Evidence:** `docs/evidence/ui/phase1/` (`baseline/`, `after/`, `screens/`, `contrast.json`, `baseline-tests.md`). Baseline tests had 4 pre-existing failures (see `baseline-tests.md`). After Phase 1: `bench run-tests --app nxerp` ran 210 + 17 tests with the same 4 failures and nothing new; `site.test.mjs` 10/10 on the dev site (not via `run.sh`); the other browser suites were not re-run. Launcher, no-access and login screenshots are pixel-identical to baseline (`after/` vs `baseline/`).
## Add Task form: Department and Designation removed (2026-11-05)

On `develop` (commit `98029e2`). The local `nxerp-develop` stack runs image `…-dirty.9` with this change (deployed
2026-11-05, see below). Changed: `apps/helpdesk/hd-frontend/src/pages/tasks/NewTaskDialog.vue`, `apps/helpdesk/docs/tasks.md`.

- Department and Designation removed from the form (the `HD Task` fields and existing records are unchanged; the form never
  sent them). Select Employee is disabled ("Select project first") until a project is chosen; changing the project clears
  the milestone and the employee. The employee list is still the full HRMS list; each option shows only the employee's
  name (the HRMS department/designation caption was removed; the id is appended only when two names are the same).
- DECISION (owner, 2026-11-05): no project/milestone-based employee filtering yet. FACT: no assignment data exists for it
  (HD Task Project has only `project_name`, HD Task Milestone only `milestone_name`/`project`, PBT has no team, HRMS shape unverified).
- Verified (FACT): `npm run build` of the Helpdesk frontend passes (exit 0, isolated throwaway container; only the usual
  chunk-size warning); prettier reports one pre-existing line only; `save()` and the backend are unchanged.
- Pending tests: task creation with an employee (needs reachable HRMS, PBT or a local HD Task Project; the develop site has
  0 projects/tasks/employees); `helpdesk.api.test_task*` on a throwaway site.
- Deployed `…-dirty.8` (Department/Designation removed) on 2026-11-05; no migration (all 109 schema files equal to dirty.5).
  Browser check found the Employee/Freelancer switch and Select Employee rendering nothing — present since `08a0a92`, also in
  dirty.5: the form used the pre-1.0 frappe-ui API (`TabButtons :buttons`, local `Autocomplete.vue` on Popover `#target`)
  while the installed frappe-ui is `1.0.0-rc.1` (`:options`, Popover `#trigger`). Fixed in `NewTaskDialog.vue`:
  `:options`, and frappe-ui's own `Combobox` (as in `TimezoneControl.vue`) with name-or-id search. `Autocomplete.vue` is now
  unused (left in place). Image `…-dirty.9` (`341eac484905`) built; its frontend passed 36/36 browser checks against the live
  site with dirty.9 assets substituted in the browser only and mocked lookup data (no DB writes, 0 tasks).
- **Deployed `…-dirty.9` on 2026-11-05 06:45 UTC** (backup `20261105T064347Z` first; only the 5 app containers recreated;
  MariaDB/Redis/nginx, volumes and `nxerp-taskdev` unchanged; no migration, schema equal to dirty.8). The same 36 browser
  checks pass on the deployed site without substitution. Rollback: `IMAGE=…-dirty.8`, `docker compose up -d`.
  Still untested: saving a task with an employee (needs reachable HRMS or real data).
- Incident (fixed): a check build wrote into the live backend container's `helpdesk/public/desk/` and
  `www/helpdesk/index.html` (the Vite config fixes its outDir); both were restored from the `dirty.5` image, checksums equal.
  Do not run `vite build` against the container's app tree to test; use a full copy or a rebuild.

## Local develop stack and Frappe 16 fixes (2026-11-04)

Committed and pushed to `develop` on 2026-11-05 (the seven commits after `35a74d0`). New stack `deploy/docker/compose/develop/` (project `nxerp-develop`, port 8012, site
`nxerp.localhost`, image from `deploy/docker/Dockerfile`). Verified by execution (FACT) in Chrome, by HTTP and in logs:

- Image build fixed: bench 5.31 rewrites `sites/apps.txt` in directory order; `install_apps.sh` restores apps.json order.
- Image defaults fixed: backend CMD is `application_with_statics()` (plain WSGI serves no `/assets`), HEALTHCHECK sends
  the site name, entrypoint refreshes the image's generated `sites/` files, sets `webserver_host`/`webserver_port`
  (socket auth callback) and drops the cached `assets_json` (stale map = 404 on every bundle after an image change).
- nginx template: upstreams re-resolved via Docker DNS; `/files/` served from the read-only sites volume (missing
  file 404, not Frappe's 500); dot-segment URIs refused (400). Helpdesk `socket.ts` uses the page origin, not port 9000.
- Login on Frappe 16.53.0: submit button lost `btn-primary btn-login` (restored by the page script), card shrank below
  its content on short viewports (`flex: none`), loading/error states follow `aria-busy` and the error banner,
  "Forgot password?" sits under the button; "Keep me signed in" removed.
- Tasks API: `get_tasks` / `get_task_counts` used string SQL in `fields` (Frappe 16 rejects it): version-aware `COUNT_NAME`.
- NOT verified: `staging-like/` was never started (config validated, `nginx -t` passed); Helpdesk/Tasks Python test suites
  were not run on this site; password reset email cannot be delivered (no outgoing Email Account); ERPNext setup wizard
  not completed (needs real company data from the owner); PBT/HRMS keys not configured.
## Retire the bare `/desk` gateway (2026-11-02)

Branch `feature/retire-bare-desk-gateway`. `/nxerp/apps` is the only gateway; ERPNext's tile now targets `/desk/home` and an exact
`GET /desk` is redirected to the user's router destination (ADR-004 amendment 1). `/desk/*` is untouched. Kill-switch:
`nxerp_keep_desk_root`. Not committed, no PR. Verified so far: Python suites against a fresh server (see the session report); the browser journeys did not run (e2e site fixture failed).

## Phase 4 (2026-10-28)

See `docs/acceptance/acceptance-report.md` (traceability matrix), `docs/parity/helpdesk-parity.md`, `docs/governance/owner-action-list.md`.
The Phase 3 "NOT verified" items below were run on 2026-10-28: pages, recovery, journeys and flows all pass now (55/55 browser tests across suites);
the full run found and fixed 5 real defects (login redirects bypassing the router, phone login clipped, missing alt/h1/skip link). Python: nxerp 211 OK, Helpdesk 577 OK.

## Phase 3 (2026-10-27): unified login, launcher, routing

Branch `phase-3/unified-experience` (off `phase-2/access-layer`) in `nxerp-platform`, plus Helpdesk branch
`feature/nxerp-platform-login` (login removed, title "Helpdesk", Apps menu). **No PR exists**: the GitHub account is read-only
on the repository (Phase 4 handles git). Nothing was pushed.

**Built:** `/login` in `nxerp` (kill-switch `nxerp_stock_login`), router `/nxerp/go`, launcher `/nxerp/apps`, friendly
`/nxerp/no-access`, tile overrides, "All applications" row for multi-app users, test-only third app, grant-migration dry run
(`apps/nxerp_platform/nxerp/migration.py`), runbook, routes doc, ADR-004 amendment, browser harness in `apps/nxerp_platform/browser-tests/`.

**Verified by execution (FACT):**

- `bench run-tests --app nxerp` on the dev site: **160 tests OK** (includes 19 routing tests with about 35 hostile redirect payloads,
  24 HTTP tests of login/router/launcher/kill-switch/third app, grant migration, the Phase 2 matrix). Helpdesk's own suite: **569 OK**.
  ruff, ruff format and bandit clean; `scripts/check_architecture.py` OK. (The 160-test run was before the final two commits' small
  test edits; the migration tests were rerun alone and pass.)
- Browser (Chromium, fresh site `nxerp-e2e.localhost`, real login form): first-run wizard flow 4/4; Case 3 3/3; journeys 20 of 21
  (Cases 1 and 2, customer, deep links, expired session, logout, wrong password, disabled user, five tampered `redirect-to`
  payloads); flows: two-factor (OTP via captured mail), lockout, sign-up disabled, social not configured, forgot-password
  non-disclosure, and the emailed reset link up to setting and using a new password all passed.

**NOT verified (be clear before relying on this):**

- `apps/nxerp_platform/browser-tests/pages.test.mjs` (screenshots at desktop and phone widths, accessibility checks) and `apps/nxerp_platform/browser-tests/recovery.test.mjs` (kill-switch,
  admin-password reset, break-glass admin) were **written but never run**. `docs/evidence/phase3/` has **no screenshots** from them, and
  no accessibility defects were looked for or fixed. The runbook commands are the real Frappe commands but are untested here.
- Journeys: the one failure (the "All applications" row on a fresh site) was fixed by syncing the navbar item on install
  and was **not re-run**. Flows: single-use reset link and the email-link login were fixed after failing and **not re-run**
  (the first failed on my assertion, the second on a rate limit that the fixtures now raise).
- The ERPNext smoke test is inside the 160; no separate run. CI (`.github/workflows/ci.yml`) has never run on GitHub.

**Findings worth knowing (FACT):** controllers of hyphenated pages must be named with underscores, so Phase 2's `no-access.py`
never ran (fixed); Frappe caches site config per worker for up to 60 s (kill-switch takes up to a minute); Frappe's wizard gives
its owner every role, so the owner reaches the launcher; outgoing mail from Frappe is titled "Login To Frappe" (branding of emails is
not done); `bench execute` hides a function's real exception, so fixtures run with `python -m`.

**Dev-site incident (fixed):** ERPNext reloaded in a loop (`/desk` to `setup-wizard` to `/apps` to `/desk`). Cause: an early version of my
e2e fixtures marked the dev site's setup as complete without resetting Frappe's `desktop:home_page` default, which stays `setup-wizard` until the
wizard really finishes. Fixed by setting it to `workspace` (what a finished wizard sets); ERPNext then opened with no redirects. The fixtures
no longer touch the dev site (the browser suite uses its own fresh site). Not a platform-code bug, but a fresh site's setup-wizard UI was
not driven end to end by the tests (they finish the wizard through its API).

**Open decisions for the owner:** a User Invitation `redirect_to_path` is not validated by the platform; "Keep me signed in" was cosmetic (removed 2026-11-04);
Helpdesk's menu still links to Frappe support/docs; the grant migration heuristic over-suggests (a "Website Manager" role also has
ERPNext DocPerms), so review its dry-run output before applying.

**To finish Phase 3:** run `apps/nxerp_platform/browser-tests/site.sh snapshot` once (done on the dev machine), then `apps/nxerp_platform/browser-tests/run.sh` (about 25 minutes), read
`docs/evidence/phase3/`, fix what the pages suite finds, and rerun the two items above.

## Phase 2 (2026-10-27): access layer

Branch `phase-2/access-layer` (off `phase-1/foundation`) in `nxerp-platform`. Nothing upstream was modified.

- `apps/nxerp_platform/nxerp/registry.py` (ERPNext, Helpdesk), `apps/nxerp_platform/nxerp/access.py` (`get_user_apps`, `can_access_app`, `can_use_portal`, `resolve_landing`),
  `apps/nxerp_platform/nxerp/enforcement.py` (auth hook gate, document and list hooks, response sanitiser), `apps/nxerp_platform/nxerp/guard.py` (grant and lockout
  guard), `apps/nxerp_platform/nxerp/api/access.py` (grant API), `apps/nxerp_platform/nxerp/audit.py` (denial log), `apps/nxerp_platform/nxerp/www/nxerp/no-access.*`.
- Tests: **115 passing** (`bench --site nxerp.localhost run-tests --app nxerp`); Helpdesk's own suite **566 passing, 0 failing**
  with the layer active; bandit and ruff clean.
- Docs: `docs/adr/ADR-003-amendment-1.md`, `docs/architecture/adding-an-app.md`, `docs/architecture/access-admin.md`,
  `docs/security/{shared-set,phase2-coverage,phase2-review,phase2-matrix}.md`.
- Bugs found by the tests and fixed: disabled accounts kept working on shared endpoints; customers received the assigned
  agent's email from Helpdesk's own ticket list; the last-administrator guard was blind on delete; DocType metadata leaked to
  every login.
- **Needs a decision (open):** with the layer on, existing users need the access roles (Helpdesk staff already have them
  through `Agent`/`Agent Manager`; ERPNext users need `NXERP Access: ERPNext`). Plan the grant migration before enabling it on a
  real site. Helpdesk's optional ERPNext integration no longer lets Helpdesk-only agents read ERPNext Customers (intended).
- **Phase 3 prerequisites:** launcher at `/nxerp/apps` and post-login router at `/nxerp/go` (ADR-004) using `resolve_landing`;
  login moved from the Helpdesk fork into `nxerp`; branding; setup-wizard-aware Administrator landing.

## Where the code lives (updated 2026-10-27)

One workspace folder, `frapper sria/`: `nxerp-platform/` (this repo, branch `phase-1/foundation`) and `helpdesk/` (Helpdesk fork, branch `feature/nxerp-palette`). `./deploy/bootstrap/up.sh` runs both together. The earlier clone under `dev/NxERP` (outside the workspace) is an obsolete duplicate and can be deleted.

## Colour palette (completed 2026-10-27)

- Source of truth: `helpdesk/desk/src/theme/tokens/*.json`; `yarn theme:build` generates every output and syncs `nxerp-platform/nxerp/public/css/`.
- Committed on `feature/nxerp-palette` (5 commits). A blanket `build/` and `lib/` ignore rule had excluded the whole generator from git; fixed.
- The platform serves the Desk palette (`app_include_css`), so ERPNext/Framework Desk is themed from the platform, not from one app.
- Verified: `theme:check` (generated fresh, 384 frappe-ui tokens covered per mode, 99 contrast checks), `theme:audit` (no hard-coded colours), 5 platform tests + 3 Helpdesk theme tests, and screenshots in light and dark of the login, Helpdesk home/tickets and ERPNext Desk.
- **Extended 2026-10-27 (second pass):** server-rendered output (emails, welcome ticket, dashboard chart, report defaults, app shell, PWA manifest) now uses palette values from a generated `helpdesk/theme_tokens.py`; the audit covers backend files and `desk/index.html`/`vite.config.js`; `check-tracked` fails when any palette file is untracked or git-ignored (wired into `theme:check`, CI and pre-commit); generated files are pinned to LF.
- **Coverage measured, not assumed:** `scripts/palette_scan.mjs` renders real pages in headless Chromium and flags any cool/violet colour that is not a status chip. Result on the dev site with seeded data: 0 leaks across all agent pages, all 15 Settings tabs and their New/Add forms, customer portal pages, login/forgot, and ERPNext Desk list/form/report pages. Remaining blue = NXERP/ERPNext logo marks (brand assets) and Frappe's own status pills.
- **Pushed to the company fork's `nxerp-stable` branch** (Frappe 15 line, frappe-ui beta.24): palette ported as 4 commits (see below).
- Remaining (Phase 2): move the token source out of the Helpdesk repo into the platform repo (the palette is platform-wide); recolour logo assets (brand decision); theme the portal/website pages when the login moves to the platform; Helpdesk Playwright theme spec not run.

## Phase 1: what exists (evidence in `docs/audit/bootstrap-evidence.md`)

- Audit: `docs/audit/helpdesk-audit.md` (enhancements (a)-(f): none clearly IMPLEMENTED; (a) ABSENT, (b) ABSENT, (c) PARTIAL, (d) PARTIAL, (e) ABSENT on create, (f) PARTIAL)
- Research: `docs/research/frappe-access-and-routing.md` + two parts, including the surface coverage table
- ADR-001 to ADR-006, all Accepted
- Platform app `nxerp` (scaffold only, 4 tests passing), `deploy/` pins + dev stack, `scripts/` checks, governance files, minimal CI
- One command (`./deploy/bootstrap/up.sh -d`) brought up frappe + payments + erpnext + telephony + helpdesk + nxerp on one site in 408 s from empty volumes

## Decisions made (see ADRs)

- DECISION ADR-001: polyrepo; repo root is the `nxerp` app; Helpdesk is a company fork; Frappe/ERPNext are pinned upstream tags
- DECISION ADR-002: Frappe 16.53.0, ERPNext 16.52.1, Python 3.14, Node 24, MariaDB 11.8, Redis 8.6; Helpdesk target = upstream v1.31.0 plus the company commits (clean cherry-pick verified); interim pin = fork commit 1c6981cc5
- DECISION ADR-003: hybrid (roles stay the data source of truth; one thin resolver plus an `auth_hooks` app gate in `nxerp`)
- DECISION ADR-004: `/login`, `/nxerp/go`, `/nxerp/apps`, `/nxerp/no-access`, `/helpdesk/home`, `/desk` (`/app` redirects)
- DECISION ADR-005: platform owns login/launcher/branding; apps never import each other; enforced by `scripts/check_architecture.py`
- DECISION ADR-006: Docker Compose dev stack

## Facts the next phase must respect (all verified on the dev site)

- `/desk` is open to every System User; ERPNext data is protected only by DocType roles
- Every login currently gets `home_page: "helpdesk"` (Helpdesk sets `Portal Settings.default_portal_home`)
- `/apps` is a redirect to `/desk` in Frappe 16; there is no `/apps` page
- Frappe has no app/module gate in the request path; module blocking is navigation-only
- DocType metadata endpoints answer any logged-in user

## Open items for the owner (blocking or needing a decision)

1. **Push access**: the GitHub account on this machine has READ on `Sria-Infotech-Pvt-Ltd/NxERP`. Grant write, or push from an account with access (steps below).
2. **Commit author**: local commits use the machine's global git identity (a personal name/email). Decide whether to amend before pushing (`git rebase -r --root --exec 'git commit --amend --reset-author --no-edit'` after setting `user.name`/`user.email` locally; local branch only).
3. **Helpdesk fork ownership**: it lives under `Sriainfotech`, the company org is `Sria-Infotech-Pvt-Ltd`.
4. **Palette branch** `feature/nxerp-palette` in `helpdesk/` is committed locally and not pushed; decide where it merges (the fork's `nxerp-stable` / `develop`) and push it with write access.
5. **PR #1** (`codex/nxerp-integration`, 1,163 files) is open on NxERP and untouched: close it or not.
6. **`/login` vs "v1/login"**: confirm `/login` (`/v1/login` is a 404 in Frappe 16).
7. **Licence** for `nxerp` (`hooks.py` says `Proprietary` as a placeholder) and **CODEOWNERS** team names (placeholders; teams must exist).
8. **Branch protection** on `main` and required reviews: repository admin must enable.
9. **Helpdesk app title "NXERP"** conflicts with "Helpdesk is never NXERP": confirm renaming to "Helpdesk" (Phase 2).
10. A separate local `NXERP/nxerp` app (never committed) contains another login override: decide whether it is input for Phase 2.

## Phase 2 prerequisites

1. Push `phase-1/foundation`, open the PR, get it reviewed, enable branch protection, create CODEOWNERS teams.
2. Rebase the Helpdesk customisations onto upstream `v1.31.0` in the company fork; re-pin `deploy/apps.json`; rebuild from scratch (`down -v`, `up.sh -d`) and re-run the suites.
3. Push and merge the palette branch in the company fork (committed locally; see "Colour palette").
4. (Done 2026-10-27) The amended bootstrap was re-run from empty volumes and passed.
5. Investigate the 7 `Throttled` Helpdesk test errors on a fresh site; decide whether Helpdesk tests run on a Helpdesk-only site in CI.
6. Spikes to prove before building: `auth_hooks` sees the right user for cookie, token and socket requests and can return 403 before dispatch; one landing target converges both redirect engines; Administrator first-run (setup wizard) is preserved.
7. Run the remaining unverified checks (realtime, private files/print, `before_request` ordering, 2FA on non-password routes) and extend `scripts/access_baseline.sh` into automated Phase 2 acceptance tests: one per row of the coverage table.
8. Decide the Helpdesk-to-ERPNext Customer bridge policy (mirrored User Permissions/DocShares).
9. Review `desk_access` of the Agent roles and the implicit-role default (`desk_access = 1`).
10. Build real CI/CD: GitHub-hosted run of `ci.yml`, a registry, staging, secrets management. None of that exists yet.

## Publishing

Not pushed. The branch is local at `<local clone>` (`phase-1/foundation`). See the final report for exact steps.

## Restructure (2026-10-28)

Repository reorganised into `apps/`, `deploy/`, `docs/`, `scripts/` (ADR-007). Follow-ups: split the flat platform modules into
`access/ login/ launcher/ branding/` packages once tests prove the hook paths (architecture rule 4); port Helpdesk's workflows to the
root `.github/`; run the new CI and the production image build on GitHub; decide the licence mix; the "Assignee follows Team" work lives
in a patch outside the repository.

## Hybrid database programme, Phase 1: decide, measure, harden (2026-11-18)

Branch `hybrid/phase-1-harden` (from `feat/nxdesk-onboarding` at `8a4910610`; the prompt names `feat/nxdesk-app-login`, which does not exist here: ASSUMPTION, same tip as the intended base). Work packages 1A, 1B, 1C committed; verified on the fake-data `nxerp-scratch` stack only. No production access: GATE G1 is still open.

**Verified (FACT, run on scratch, 2026-11-18):**
- `bash -n` and `shellcheck -x` pass on `scripts/isolation_audit.sh`, `deploy/scripts/backup.sh`, `deploy/scripts/restore.sh`; `docker compose ... config -q` exits 0; `scripts/check_architecture.py` OK.
- `scripts/isolation_audit.sh all` on scratch: one database-level grant, no global privilege, no GRANT OPTION, root password absent from backend/websocket/queue-worker/scheduler, one published service (proxy). **FAIL `grants-host-not-wildcard`**: the site login's host is `%` (finding, to record in `measurements.md` for the real site). 6 apps share the single login (the problem, measured).
- Check 1.1: plain backup = folder with dump, 2 file archives, `site_config_backup.json`, `MANIFEST`, `SHA256SUMS` (809 tables). Encrypted run = one `.tar.age` plus `.sha256`, no plain folder, last stdout line is the `.tar.age` path.
- Check 1.2: wrong key: `age: error: no identity matched any of the recipients`; `restore.sh` with the wrong key exits 1 before changing anything.
- Check 1.3: restore from `.tar.age` ran checksum, decrypt, safety backup, maintenance mode, `bench restore`: 44 s. First run exited 1 only because scratch had its scheduler disabled (health check FAIL scheduler); after `bench enable-scheduler` the health check passes.
- Check 1.5: `root-env` PASS for all four services; `docker inspect` shows `[no-new-privileges:true]`.

**Fixed while verifying:** `backup.sh` verified archives with `tar -tf "$f"`; GNU tar on Git Bash for Windows reads `C:` as a remote host and the backup aborted. Now `tar -tf - < "$f"` (portable). Existing behaviour elsewhere unchanged.

**Not done (needs the owner):** GATE G1 (assumptions A1 to A13 and `GO READ PROD`), runbook steps 1.3 to 1.10 against a real production copy, GATE G1a (key saved: the key generated for the drill was a throwaway, not the production key), GATE G1b (nightly cron), ADR-009 acceptance, `measurements.md` results.

**Owner decisions (2026-11-18):** assumptions A1 to A13 accepted as defaults (ADR-009 stays Proposed until the owner sets Accepted). **No production host exists yet** (owner: "NO PROD YET"): runbook steps 1.3 to 1.10 against a real production copy and the nightly cron line (G1b) are deferred until one exists; `GO READ PROD` / `GO INSTALL BACKUP JOB` were given but have nothing to act on. Real backup key pair generated outside git (public key `age1ttd9...`, private key on the owner's machine only); G1a (`KEY SAVED`) pending.

## Phase 1 update: production measured (2026-11-19)

Owner gave `GO READ PROD` for the live Hostinger host (read-only, counts and grants only, nothing copied off it, no install). **FACT:** production is bare-metal systemd with no Docker; NXERP and Helpdesk are two separate Frappe sites on separate benches with separate databases and `localhost`-only logins (not one shared site); MariaDB 10.11 not 11.8; at least 8 unrelated applications share the host; `tabCustomer` is absent from the Helpdesk database; NXERP site has 0 customers, Helpdesk has 53 tickets. Results are in `docs/architecture-isolation/measurements.md`; assumptions A1 and A2 corrected in ADR-009 and the blueprint (ADR-009 stays Proposed). **Not done:** nightly backup job (the Docker `backup.sh` does not fit; a bare-metal `mysqldump` plus `age` design is to be shown to the owner first), MariaDB root-level checks (`sudo` needs a password), Redis exposure, firewall rules, backups already on the host.

## Hybrid database programme, Phase 5: independent stacks (2026-11-19, in progress)

Branch `hybrid/phase-5-stacks` from `hybrid/phase-1-harden`, built in the Track A worktree. ASSUMPTION: Phase 4 (shared layer, PR #15) is not merged yet, so `SHARED_SYNC_NETWORK=nxerp-api` is documented, not tested here.

**5A done.** `deploy/docker/compose/isolated/db.compose.yaml` (project `nxerp-db`: `mariadb-standard`, `mariadb-restricted`, two internal networks 172.30.10.0/24 and 172.30.20.0/24, no published ports, no-new-privileges, root passwords required) and `db.env.example`. FACT: `docker compose config` passes; the two servers started `healthy` and `docker network inspect` shows `Internal=true` for both. **Finding:** the root `.gitignore` did not ignore `deploy/env/isolated/db.env` (its rules match `.env` and `.env.*` only); added explicit rules, `git check-ignore -v` now quotes them.

**5B done.** `stack.compose.yaml` (one template, three instances), `id/erp/hd/app.env.example`, `stacks.list.example`, `deploy/scripts/stack.sh`, `NXERP_PASSTHROUGH` in `lib.sh`. FACT: `config -q` passes for id, erp, hd; `shellcheck` clean on `stack.sh` and `edge-gen.sh`; a stack name not in `stacks.list` is refused; `down -v` is refused without `NXERP_ALLOW_DESTROY=1`.
**Defects found by running it, all fixed:** (1) `bench new-site --no-mariadb-socket` silently overrides `--mariadb-user-host-login-scope`: the first sites got logins for host `%`; the flag is removed and the logins are now `172.30.10.%` and `172.30.20.%` (verified in `mysql.user`). (2) the failure cleanup called `bench drop-site` with an option it does not have, so a failed create left a database and login behind; fixed. (3) `create-site` could start before Docker's DNS resolved `redis-queue` (a parallel run failed with "Name or service not known"); it now waits for the database and both Redis servers. A leftover half-created database and login from defect (2) remain on the rehearsal restricted tier (my cleanup command was blocked by the safety check; harmless rehearsal data).

**5C files done.** `edge.compose.yaml`, `edge/nginx.conf.template`, `edge/server.block.template`, `deploy/scripts/edge-gen.sh`, `edge.env.example`, isolation audit subcommands `cross-read`, `reach`, `published`, `hostnames`, `stacks`, the CI `docker compose config -q` step for the new files (plus `nginx -t` on the generated config), README and `deploy.md` sections. FACT: `edge-gen.sh` renders three server blocks and the networks override; `nginx -t` passes on the generated file; actionlint passes. **No workflow has ever run on GitHub**: the new CI step is syntax-checked only.

**Phase 5 rehearsal results (2026-11-19, Docker Desktop, fake data).** FACT: `stack.sh db up`, `create-site` and `up` for `id`, `hd`, `erp`; `list-apps`: id `frappe nxerp`, hd `frappe telephony helpdesk nxerp`, erp `frappe payments erpnext nxerp`; edge on `127.0.0.1:8180`; `isolation_audit.sh cross-read reach published hostnames stacks`: 65 PASS, 0 FAIL, 0 UNVERIFIED. Six-site proof with three throwaway stand-ins made from `app.env.example` and one `stacks.list` line each, no change to any compose file: 152 PASS, 0 FAIL, full 6 by 6 cross-read matrix, 39 long-running containers. Stand-ins then removed with the new `stack.sh <n> drop-site` and `down -v`; the three real stacks still pass. The old develop stack stayed up and healthy throughout.
**More defects found and fixed:** the failure cleanup dropped the database but not the subnet-scoped login (now dropped, verified: the count of logins did not grow after a deliberately failing create with a nonexistent app); new sites have the scheduler disabled so `health` failed (the template now runs `enable-scheduler`; this one line is config-checked only, not yet exercised by a fresh create); `down -v` leaves a stack's database on its tier, so `drop-site` was added. Leftover from the first buggy runs: two unused logins and one database on the rehearsal tiers (blocked deletion, harmless).
**NOT DONE:** steps 5.1 to 5.3 (DNS, firewall, host nginx and certbot), 5.7 and 5.8 with real names on the server, and the old-stack comparison on the server: all wait for GATE G5. Not verified: env file mode 600 on this Windows machine (NTFS shows `-rw-r--r--`; on the Linux server `chmod 600` applies); the CI step has never run on GitHub (no workflow has).


## Hybrid database programme, Phase 2A: contracts, registry, lint (2026-11-19)

Branch `hybrid/phase-2-contracts` (fast-forwarded to `hybrid/phase-1-harden` at `8309269ad`, then new commits). Not pushed yet. Files and tests only: no hooks, no database, no change to Helpdesk or ERPNext.

**Done:** `nxerp/shared/contract_schema.json`; seven contracts in `nxerp/shared/contracts/` (customer, contact, user_ref, org_unit, employee_ref, project_ref, ticket_summary); `nxerp/shared/registry.py` (no frappe import); `scripts/check_contracts.py` (rules C1 to C8, stdlib, reads the app registry with `ast`); `nxerp/tests/test_shared_contracts.py` (27 tests); CI step in `ci.yml`; `docs/architecture/shared-data-contracts.md`.

**FACT (run 2026-11-19):** `python -I scripts/check_contracts.py` prints PASS for 7 contracts; 27 unittest tests pass; `ruff check` clean; `check_architecture.py` OK. The lint rejects `tax_id`, a second contract for an entity with another owner, and class S3 (negative tests). **UNVERIFIED:** the CI step has not run on GitHub; the existing Frappe site test suites were not run (no site in this window).

**Decisions to confirm at GATE G2:** (1) `user_ref` owner is `identity`, status `planned` (no identity site exists; each app has its own User table), not an installed app; (2) `customer.display_name` is class S2 (an Individual's name), not S1; (3) `app_keys_granted` renamed `apps_granted` because the lint refuses the fragment "key"; (4) only installed apps are listed as consumers (planned consumers are added when those apps exist); (5) `ticket_summary.customer_id` needs a mapping HD Customer to ERPNext Customer, which is empty for customers with no ERPNext record, and `org_unit.disabled` has no source field (Company has none on the live site); both are marked `verify`.

## Hybrid database programme, Phase 2B: shared model, envelope, ADR-009 (2026-11-19)

Owner replied `APPROVE CATALOGUE` at GATE G2 (the seven contracts and the five judgement calls in the 2A entry stand). Files and tests only; no database server started, no account created, no Frappe code in `shared_service`.

**Done:** `nxerp/shared_service/schema/0001_shared_model.sql` (7 entity tables generated from the contracts plus `sync_cursor`, `sync_dead_letter`, `consumer_grant`, `read_audit`, `contract_registry`; utf8mb4; no foreign keys; no accounts or grants); `schema/generate_columns.py`; `nxerp/shared/envelope_schema.json` and `registry.event_problems`; tests `test_schema_matches_contracts.py` (14) and `test_envelope.py` (11); ADR-009 extended (corrected earlier rejection, triggers to reconsider, 11 unresolved items; status still Proposed); contracts guide extended.

**FACT (run 2026-11-19):** 27 + 14 + 11 unittest tests pass; `ruff check` clean on `shared`, `shared_service`, `scripts/check_contracts.py`; `check_contracts.py` PASS for 7; `check_architecture.py` OK; no `frappe` import under `shared` or `shared_service`. Check 2.2: a contract field with no column, a column with no contract field, a wrong type and a missing table are each named by the schema test. **UNVERIFIED:** the SQL has not been executed on MariaDB 11.8 (command for Phase 4: `mariadb --user=<migration account> < 0001_shared_model.sql` on an empty scratch server); CI has not run on GitHub; the existing Frappe site suites were not run.

**Design notes:** no credential column in `consumer_grant` (where the per-app credential hash lives is a Phase 4 decision); the SQL header documents the idempotent upsert guarded by `(source_modified, last_seq)`.

**Waiting:** GATE G2b (owner replies `ACCEPT ADR-009`).

## Hybrid database programme: ADR-009 accepted, integration branch (2026-11-19)

**GATE G2b answered:** owner replied `ACCEPT ADR-009`; ADR-009 status is Accepted (assumptions A1 to A13 accepted, A1 and A2 as corrected by measurement; open questions stay in its unresolved list). Phase 2 is complete apart from the UNVERIFIED items in the 2B entry (SQL not run on MariaDB 11.8, CI not run on GitHub, Frappe site suites not run).

**Branch route changed (owner decision):** Phases 0 and 1 reached `main` by pull request (#7, #9), because `feat/nxdesk-onboarding` was not on origin; PR #10 (Phase 2) merged into `hybrid/phase-1-harden`, not `main`. New long-lived branch `integration/hybrid-db` (from `hybrid/phase-1-harden`, with `main` merged in; contains Phases 0, 1, 2 and all of `main`; ancestry verified) is now the base of every later phase PR. `main` is promoted only deliberately. Details and the answer to "why is code in main" are in `docs/governance/hybrid-programme-workflow.md`.

## Phase 2 verification: the three UNVERIFIED items cleared (2026-11-19)

Branch `hybrid/phase-2-verification` (from `integration/hybrid-db`), before Phase 3.

**FACT, DDL on MariaDB 11.8.9** (`scripts/check_shared_ddl.sh`, throwaway container, random password never printed, container removed): `0001_shared_model.sql` runs twice (idempotent); 12 tables; utf8mb4; no foreign keys; real columns equal the contract for all 7 entities; upsert (older ignored, replay no-op, newer wins, tombstone sticks, late older cannot resurrect); cursor change rolls back with its transaction; dead letter refuses a duplicate `(source_app, event_id)`. Found and fixed: the SQL header used the MySQL 8 `AS new` upsert syntax (not MariaDB); and my first version of the check script could pass while comparing zero files (Windows path), now it fails unless it finds all 7 contracts.

**FACT, GitHub CI** (run 44479475504, dispatched on `integration/hybrid-db` at `b83eef2b6`): passed: `pins-and-architecture` (including the new contract step), `nxerp-tests`, `helpdesk-regression`, `erpnext-smoke`, `access-matrix`, `fresh-install-migrate`, `upgrade-from-previous-tag`, `e2e` flows, case3, pages, first-run, recovery, `docker-build`, `frontend`, `secret-scan`, `dependency-audit`, `codeql` x2. Failed: `lint` (bandit B404/B603 on my Phase 2 test `test_shared_contracts.py` importing `subprocess`: fixed in this branch, bandit 1.9.4 now reports 0), `license-check` (Unidecode, barcodenumber, pypdfium2 and regex outside `.github/license-policy`) and `e2e (journeys)` (two launcher-routing tests): **both already failed on `develop` on 2026-11-05, before any hybrid work**; `ci-gate` fails because it aggregates them. Those two are the team's to resolve (licence decision; routing tests).

**CI gap closed:** `ci.yml` ran only for PRs and pushes to `main` and `develop`, so PRs into `integration/hybrid-db` never ran CI and the bandit failure was not seen. It now also runs for `integration/**`.

**Still UNVERIFIED:** the CI run above was on the integration tip, not yet on this branch's fixes (the PR run will show it); the lint job and `ci-gate` stay red until the two older failures are fixed.

## Hybrid database programme, Phase 3A: spike (2026-11-19)

Branch `hybrid/phase-3-outbox` (from `integration/hybrid-db` at `5346b86c4`). Dev bench: the existing scratch stack (pinned Frappe 16.53.0, ERPNext 16.52.1) with the current `nxerp` code copied in and a fresh throwaway site `phase3.localhost`. Spike code lived only inside the scratch containers and was moved out afterwards; `hooks.py` there is restored to the repository version.

**Done:** `docs/architecture-isolation/spike-publication.md`: eight items (a) to (h) answered by running code, with evidence and confidence. **No contradiction** with the blueprint. **Recommendation: proceed with `on_change` capture** (plus `on_trash` and `after_rename`); the `before_commit` fallback is not needed.

**Five findings beyond the blueprint** (all in the document): GET requests never commit, so `ack` must be a POST; rename fires no `on_change` and delete fires `on_change` with `in_delete`; `frappe.db.set_value`, `frappe.db.delete`, `frappe.db.bulk_insert` fire nothing; the single worker is shared, so the relay must use bounded batches; a site's DB login created by `new-site` works only from the creating container unless `--mariadb-user-host-login-scope` is passed (the scheduler was refused until the host was widened).

**Measured save overhead for one extra INSERT in a handler:** about 0.6 ms (about 2%) per Customer save, within noise.

## Hybrid database programme, Phase 3B and 3C: outbox, capture, relay, feed (2026-11-19)

Branch `hybrid/phase-3-outbox` (from `integration/hybrid-db`). Everything is **off by default**: with `nxerp_shared_publish` unset every capture handler, the relay, prune and the feed return at their first line. No change to Helpdesk or ERPNext code; `nxerp` still imports no other app and declares no `required_apps`.

**Built:** DocType `NXERP Outbox Event` (UUID name, unique `seq`, indexes on `(status, creation)` and `(entity_type, entity_id)`); `shared/outbox.py` (insert in the caller's transaction, never commits or enqueues); `shared/digest.py` (the one projection, shared by capture and feed); `shared/capture.py` (`on_change`, `on_trash`, `after_rename`, registered in `hooks.py` from the active contracts); `shared/relay.py` (`GET_LOCK`, batches of 1000, one transaction per batch, daily prune); `shared/feed.py` (`head`, `pull`, `ack` POST-only, `digest`, `snapshot`, `snapshot_by_ids`); role `NXERP Shared Feed Reader` (install hook plus idempotent patch in `patches.txt`); two `scheduler_events`; docs `capture-notes.md`, `spike-publication.md`, `feed-api-v1.md`.

**FACT, run 2026-11-19 on the dev bench (Frappe 16.53.0, MariaDB 11.8, site `phase3.localhost`):**
- `test_outbox` 17 tests OK; `test_feed` 21 tests OK (a real second database connection for the concurrency tests: an older uncommitted row is sequenced after newer committed ones, commit order wins).
- Existing suite with the feature unset, module by module as CI does: 15 modules OK (`test_access_resolver`, `test_add_app_checklist`, `test_architecture`, `test_branding`, `test_enforcement_unit`, `test_feed`, `test_grant_migration`, `test_guard_and_admin`, `test_onboarding`, `test_outbox`, `test_registry`, `test_routing`, `test_scaffold`, `test_shared_contracts`, `test_site_assets`); `test_architecture` shows OK but skipped all 17 tests there (no `scripts/` in the bench image), and `test_shared_contracts` skipped 21 for the same reason: both run in full locally and in CI.
- **Seven modules fail on this throwaway site and fail identically on the unmodified baseline** (same counts, run side by side): `test_unified_experience` 23, `test_public_site` 17, `test_onboarding_pages` 17, `test_public_catalog` 5, and a `setUpClass` error each in `test_erpnext_smoke`, `test_customer_leaks`, `test_access_matrix`. Cause: HTTP tests get `404 localhost does not exist` (the site has no setup wizard and is not the default host). They ran green on CI's prepared stack. Not caused by this work.
- End to end over real HTTP: a Customer insert plus edit wrote 2 pending rows; the **real scheduler's relay sequenced them within 21 s**; a service user holding only the feed role pulled both as valid envelopes (contract fields only, tenant `ORG-001`, a planted tax id never appeared); `ack` as GET is refused (403) and persists nothing, as POST it acks 2, again acks 0, beyond the head is 422; no-role and no-token callers 403, wrong secret 401; bad arguments 422.
- **Measured save overhead (Customer save, 100 saves per round, 3 rounds each): 40.5 ms off, 42.8 ms on, +2.3 ms (5.7%).** The 3A spike measured +0.6 ms for a bare extra insert; the real capture also builds the contract payload and its hash.
- `ruff check` and `ruff format --check` clean on every file added or changed; `bandit` (CI arguments) 0 findings on the whole app; `check_contracts.py` PASS for 7; `check_architecture.py` OK.

**Found and fixed while testing:** (1) my Phase 2 test modules loaded `scripts/check_contracts.py` at import time, which breaks test discovery wherever `scripts/` is absent (a bench image); they now skip, like `test_architecture`; (2) one Phase 2 test read a repo-only path; (3) the relay did not see a row committed elsewhere while it inherited an open REPEATABLE READ snapshot: it now ends the inherited transaction first; (4) ERPNext's own `Customer.after_rename` runs `db_set`, so a rename can emit an extra upsert before the delete+upsert (documented, harmless).

**Not done / UNVERIFIED:** CI has not run on GitHub for this branch (the PR run will show it); `test_shared_contracts`, the schema test and the envelope test skip some tests in the bench (no `scripts/`, no `jsonschema`) and run in full locally and in CI; the nudge (a deduplicated after-commit enqueue from `write_event`) was not built: the per-minute cron meets the 60 s lag target and 3B forbids enqueueing in a handler; `digest` lists live documents only (`deleted` is always 0; deletions are found by comparing id lists in Phase 4); feed behaviour on the Helpdesk site and for `HD Ticket` and `Company` was not exercised end to end (unit-level only for the projection).

**Leftovers in the scratch containers (outside the repository):** `/tmp/spike_keys` and `/tmp/feed_keys` hold API keys of users that no longer exist (dead keys; deleting them was blocked by a safety check and left to the owner), and `/tmp/spike_archive/` holds the moved spike files; the scratch bench has a `nxerp_baseline_*` directory next to `nxerp`.

## Hybrid database programme, Phase 4A and 4B: shared stack, accounts, views, projector (2026-11-19)

Branch `hybrid/phase-4-shared-layer` (from `integration/hybrid-db` after Phase 3 merged). PR titles now follow `type(scope): summary` (PR #13's `lint` failed only on its title, `hybrid: ...`).

**4A done.** `deploy/docker/compose/shared/shared.compose.yaml` (own MariaDB on an internal network, projector, Read API, one-shot tools; no host port; the root password is held only by the database server and the one-shot `shared-root-tool`), `shared.dev.override.yaml`, `deploy/env/shared/*.example`, `deploy/scripts/shared.sh` (`init-env`, `prepare`, `up`, `down`, `migrate`, `create-accounts`, `views`, `grants`, `tokens`, `rebuild`, `reconcile`, `stop`, `start`, `status`, `test`). In `nxerp/shared_service/`: `sqlutil.py`, `db.py`, `migrate.py` (ledger with checksums), `accounts.py` + `schema/0002_accounts_and_views.sql.tmpl` (passwords are bound parameters), `grants.py`, `views.py` (generated `v_<app>_<entity>`), `schema/0003_read_api_support.sql` (consumer_credential, sync_metric, tenant and audit detail, `ctl_*` views), `__main__.py`; `nxerp/shared/payload.py` (the frappe-free hash shared with the owners).

**4B done.** `config.py`, `feedclient.py` (stdlib, connect 3 s, read 20 s, `FeedUnavailable` vs `FeedRejected`), `metrics.py`, `apply.py` (one statement shape for upsert, tombstone and repair), `projector.py`, `fakeowner.py` (an in-process stand-in for an owner's feed), `docs/runbooks/shared-layer-recovery.md`.

**FACT, run 2026-11-19 against MariaDB 11.8.9 on the real stack (`deploy/scripts/shared.sh test`):** `shared.sh prepare` brought up the database, accounts, 2 migrations, 5 grants and 5 views; the grant matrix is exact (projector: SELECT, INSERT, UPDATE, DELETE on entity and sync tables only; Read API account: SELECT on views and 3 `ctl_*` views, INSERT on `ctl_read_audit`, nothing on any base table; no database-wide privilege; `docker ps` shows no published host port). T10-style refusals pass (the Read API account cannot read or write a base table, update a view, or create a view). Projector: 28 tests pass (T16 duplicate delivery is a no-op, T14 no loss across an outage, out-of-order versions, delete then late older upsert stays deleted, resurrection by a newer upsert, rows and cursor atomic under a kill before commit, lost ack recovered, dead letter without payload values, sequence gap stops the source, backoff 1 2 4 ... 60, a rejected source retried only every 300 s, one failing source does not block another, transient database error, per-event fallback after 5 attempts). Unit tests (views golden output, SQL helpers, account rendering, config, feed client) pass without a database. `ruff` clean; `bandit` strict (no skips) 0 findings on the whole of `shared_service`.

**Decisions and findings:** (1) the migrate account cannot read other accounts' grants, so `apply_object_grants` makes them exact by revoking everything on the database and each object and re-granting the matrix (converges from any state); (2) validation failures are dead-lettered at once (retrying a deterministic failure is pointless); only data errors on apply are retried (5 attempts, one event alone); (3) the lag gauge comes from the owner's `oldest_pending_age_seconds`, not from `source_modified` (the owner's timestamps are in its site time zone, not UTC); (4) `consumer_grant.tenant_id` is a new column (0003): a constant-tenant contract's grant carries its tenant, enforced inside the view; (5) the Read API needs credential rows and an audit write, so it reads them through `ctl_*` views and inserts through `ctl_read_audit`, never touching a base table.

**Not yet:** 4C (reconcile, rebuild), 4D (Read API, tokens), the runbook steps against the owner site (feed keys, backfill, one-hour soak, `scripts/shared_audit.sh`), and CI for the new test folder (the database tests need `shared.sh test`; the unit tests run anywhere).

## Hybrid database programme, Phase 4C: reconciliation, backfill and rebuild (2026-11-19)

**Done.** `nxerp/shared_service/reconcile.py` (recent scan from a watermark kept in the owner's own timestamps, full compare by id and payload hash, categories missing, extra, stale, hash_mismatch, ahead; repair owner to shared by the owner-truth rule; `Schedule` and `run_schedule` for the hourly and nightly runs), `rebuild.py` (one path for first fill and disaster recovery: snapshot, tombstone what the owner no longer has, cursor to the recorded head, replay through the projector, full compare), `__main__.py` (`reconcile --recent|--full`, `reconcile-loop`, `rebuild --source|--all`), a `shared-reconciler` service in the compose project (a separate process from the projector), `docs/architecture-isolation/shared-layer-jobs.md`, and the recovery runbook extended with reconcile and rebuild.

**FACT, run 2026-11-19 on MariaDB 11.8.9 (`shared.sh test`, 129 tests, 3 skipped for the absence of jsonschema and `scripts/` in the image):** T17: a change made at the owner without an event and without a new stamp is found by the full compare as `hash_mismatch` and repaired, and the next run reports drift 0; a row the owner deleted without an event is `extra` and tombstoned; a document created without an event is `missing` and copied; a newer stamp without an event is `stale` and copied; the recent scan misses a same-stamp change on an old document (the full compare finds it); the recent scan never reports `extra`. An unreachable owner (HTTP 500, 503) and a rejecting owner (403) are skipped and reported, and their rows are never marked extra; an entity the feed does not serve is left alone; a repair that would write a field outside the contract is refused and reported; a hash function difference fails loudly (`HashFunctionMismatch`) and repairs nothing; reports contain ids and counts, never values. T18: the shared database was dropped and recreated empty, `rebuild` restored it, `drift_after` 0, cursor equal to the owner's head and live, a second full compare 0; a rebuild while the owner kept creating, changing and deleting converged (the events after `start_seq` were replayed); an interrupted rebuild leaves the source `rebuilding` (the projector does not touch it) and the same command finishes it; a gap-stopped source is recovered by a rebuild.

**Decisions:** a repair tombstones an `extra` row with its own version stamp under the owner-truth rule (no clock arithmetic across the owner's time zone); the recent window is kept as a watermark in the owner's own timestamps, because the owner's `modified` is in its site time zone, not UTC; the compare holds one entity type's ids in memory (fine for reference data of this size, stated in the module).

**Not yet:** 4D (Read API, tokens, grants audit), the runbook steps against the owner site, and `scripts/shared_audit.sh`.

## Hybrid database programme, Phase 4D: Read API, tokens, audit (2026-11-19)

**Done.** `credentials.py` (scrypt-hashed per-app tokens: issue, rotate with grace, revoke, list), `readapi.py` (GET-only WSGI: entity, list, health, metrics; fields and tenant enforced from the grant; tombstones hidden; `min_version` wait up to 2 s then 202; rate limit; one audit row per call, denied included, batched), migration `0004_audit_outcome_width.sql`, `docs/architecture/read-api-v1.md` (calls, errors, caching and degradation advice, TLS statement).

**FACT, run 2026-11-19 on MariaDB 11.8.9 (`shared.sh test`):** 157 tests OK (3 skipped), 28 of them the Read API (T9: 401 no/garbage/expired/revoked token, 403 other app's token and field outside the grant, 404 tombstone and other tenant look alike, 405 for POST/PUT/DELETE/PATCH, audit for every outcome; T10: view with extra columns never leaks them, min_version wait and 202, 429, 503 with no SQL or trace). ruff and bandit clean for `shared_service`.

**Found while testing:** audit `outcome` was VARCHAR(16) and truncated `denied_unauthorized`, so those audit rows failed and were retried forever; widened by migration 0004 and a data error now drops the batch with an error log instead of looping.

**Not yet:** runbook steps against the owner site (feed keys, backfill, soak, `scripts/shared_audit.sh`). 12 I001 ruff findings in `nxerp/www/*` exist with ruff 0.16.9 (not touched here; CI pins another ruff).

**Soak result (2026-11-19, 10 minutes, not the 1 hour asked; ~1 owner edit/s, 600 edits plus contact inserts and deletes on a throwaway site).** FACT: the projector cursor moved from 759 to 1379 and every event applied; dead letters 0, gap 0. A full reconcile right after the load found drift 4 (deleted contacts the relay had not yet published) and repaired it; a second full reconcile found drift 0. UNVERIFIED: p95 end-to-end lag. The watcher started too late and recorded only 9 markers, so no valid figure exists; the relay is a one-minute cron, so p95 may exceed 60 s. Re-run for an hour before relying on a lag number.

## Hybrid database programme, Phase 6A: federation spike (2026-11-19)

Branch `hybrid/phase-6-identity` from `hybrid/phase-5-stacks`. `docs/architecture-isolation/spike-federation.md` answers items (a) to (h) with a real run on the Phase 5 `id` and `hd` stacks (`scripts/spike_federation_flow.py`). **FACT:** single sign-on works with userinfo only: `hd logged user after callback = user@example.test`; unknown user: 403 with Sign ups Deny, auto-created Website User with the portal role `HD Customer` with Allow; disabled user: "Not Allowed / User is disabled"; with `disable_user_pass_login` the password POST answers 401 with no `sid` and SSO still works; the `sid` cookie has no Domain (host-only). **Findings that change the plan:** the OAuth Client secret is a clear-text Data field of 10 hex characters when auto-generated (we set our own); OAuth Client `allowed_roles` is a real gate (an empty list allows nobody; a user without the role is refused at the identity site with `400 Invalid client_id`), so the identity site can enforce the grant; nothing reads the `roles` claim. Phase 5 follow-up in this branch: the edge now aliases every stack host name on each stack network. **DECISION (6A): GO.**

## Hybrid database programme, Phase 6B: app registry, safe routing, login button (2026-11-19, in progress)

`nxerp_site_role` (identity | app | unset), DocType `NXERP Peer`, `registry.active_entries()/allowed_origins()/normalise_origin()`, `routing.safe_target` accepts an absolute URL only for the exact origin of an enabled peer, launcher/landing use `origin + route` (`access.app_url`), `/login` on an app site shows one "Sign in with NXERP" button. **FACT:** `bench --site id.example.test run-tests --app nxerp --module nxerp.tests.test_identity_site`: 16 tests OK (registry with peers, strict origin normalisation, 28 cross-origin payloads refused, the 35 original hostile payloads refused with peers registered, FIVE apps (two real, three test-only dummies) for the gate, tiles, landing, router and origins; unset or unknown role changes nothing). `scripts/check_architecture.py` OK. **Deviation:** the new tests live in a new module `test_identity_site.py` (they need the same fixtures in three places) instead of being appended to `test_registry.py`, `test_routing.py` and `test_unified_experience.py`. **Finding:** Frappe turns a user without any desk-access role into a Website User, so a user holding only `NXERP Access: ...` roles is not a System User; tests add a plain desk role.

## Hybrid database programme, Phase 6C: grant provisioning (2026-11-19, in progress)

New package `nxerp/federation/` (`client.py`, `outbox.py`, `reconcile.py`, `api.py`), DocType `NXERP Provisioning Outbox`, patch `create_federation_roles` (role `NXERP Provisioner`, listed in `patches.txt`), `doc_events["User"]["on_update"]` and `scheduler_events` (all, daily) in `hooks.py` with `test_scaffold.py` updated deliberately to pin them, `guard.py` lets a verified provisioner change only the access role of this site's apps (flag set by server code only), `set_app_access` and `install.ensure_access_roles` understand the identity site (an identity site holds every app's access role). **FACT:** `bench --site id.example.test run-tests --app nxerp --module nxerp.tests.test_federation`: 25 tests OK (provision/deprovision idempotent by key and by state; Administrator, Guest and System Manager refused; a caller without the role refused including Guest; the API is off unless the role is `app`; rolled back grant change leaves no row; backoff 30 s doubling to 1 h then Failed after 8 attempts; `last_error` and the logs hold no token or secret even when the underlying error text does; delivery decides from the identity state at send time; reconcile repairs missing and extra users toward the identity site and a second run reports 0 differences; an unreachable peer is counted, not guessed; with no site role nothing is queued, sent or reconciled). ruff and bandit clean for `federation/`; `check_architecture.py` OK. **Deviation:** `nxerp/shared/outbox.py` is not in this branch (Phase 3 lives on another line), so the outbox is written here on the same pattern instead of reusing it.

## Hybrid database programme, Phase 6D: setup helpers, decision amendment, lockout safety (2026-11-19, in progress)

`nxerp/federation/setup.py` (`configure_identity_site`, `configure_app_site`): idempotent, secrets only from environment variables (NXERP_SSO_SECRET_<APP>, NXERP_SSO_CLIENT_SECRET), never in a result or a log, never touch System Settings. `docs/adr/ADR-003-amendment-2.md` (grants are roles on the identity site, business roles stay per app, no password leaves the identity site, local login disabled only after single sign-on is proved, customers' logins live on the identity site: ASSUMPTION A4), `docs/runbooks/login-recovery.md` section 6 (per-app break-glass, with a table of which commands were tested and which not), `docs/architecture/adding-an-app.md` (stack-template steps; the prompt cites blueprint section 2.12, whose "how a new app is added" content is section 2.8: ASSUMPTION), `docs/architecture-isolation/phase-6-user-actions.md` (the nine human steps). **FACT:** `bench --site id.example.test run-tests --app nxerp --module nxerp.tests.test_federation`: 30 tests OK (the 25 of 6C plus: the identity setup creates one gated client per peer and a second run changes nothing, the app setup creates the Social Login Key with Sign ups Deny and a second run changes nothing, no secret in a result, a log or the output, a short or missing secret is refused naming only the variable, the helpers never write System Settings).

## Phase 6: staging rehearsal and checks (2026-11-20)

**FACT, `python scripts/rehearse_federation.py` on the Phase 5 stacks (`id` identity, `hd` and `erp` app sites, fake data; sites in developer_mode so http origins are accepted): 31 PASS, 0 FAIL.** Steps 6.3 to 6.9 and tests T7 and T8: service users with exactly `NXERP Provisioner`; two peers (stored secret is not the secret); one gated OAuth client per peer made by the helper, a second run changes nothing; Social Login Keys with Sign ups Deny, second run changes nothing; `hd /login` shows "Sign in with NXERP"; a grant on `id` queues one row, is delivered, and `hd` has the user enabled with the access role and **no password**, `erp` has nothing; one sign-in at `id` lands on `hd` with no second password; the identity site refuses the sign-in to `erp` (no grant); with local login off a direct password POST on `hd` is refused with no `sid` and single sign-on still works (T7); the recovery lines make local login answer again; revoking on `id` disables the user on `hd` and removes the role, never deletes (T8); drift in both directions is repaired by the reconcile and a second run reports `0 differences`.
**FACT, unit tests on the clean scratch site (`phase3.localhost`, ERPNext + Helpdesk + nxerp, `nxerp_site_role` unset), Check 6.1:** `test_federation` 31, `test_identity_site` 16, `test_scaffold` 5, `test_registry` 14, `test_routing` 31 (35 hostile payloads still refused), `test_guard_and_admin` 14, `test_access_resolver` 18, `test_add_app_checklist` 31, `test_enforcement_unit` 39, `test_grant_migration` 2, `test_onboarding` 28, `test_branding` 3, `test_site_assets` 6: all OK.
**Existing modules that fail in this bench both before and after Phase 6 (so not caused by it):** `test_onboarding_pages` (17), `test_public_site` (17), `test_public_catalog` (5), `test_unified_experience` (23, HTTP), `test_access_matrix`, `test_customer_leaks`, `test_erpnext_smoke` (setup errors): they need HTTP access to the site (`NXERP_TEST_BASE`) that this container run does not provide; the same counts appear on the code of the 6A commit. `bench run-tests --app nxerp` as a whole cannot start here because two Phase 2 modules load `scripts/check_contracts.py` at import (fixed on another branch). **UNVERIFIED:** those modules against a stack with HTTP access.
**Defects found by running it and fixed:** (1) MariaDB 11.8's snapshot isolation rejected a stale outbox update when a worker and the scheduler overlapped (`QueryDeadlockError`): each row now gets a fresh snapshot and a conflict leaves the row Pending; (2) a Disable for a user the identity site does not know (found by the reconcile on a peer) failed with "user no longer exists": it is now delivered as Disable; (3) the OAuth Client secret is a 10-character clear-text field (setup supplies its own); (4) users holding only access roles are Website Users (a business role from the app's administrator is still needed).
**NOT DONE, waiting for a person:** GATE G6a (a browser sign-in), GATE G6b (disabling local login on any real site, which this phase never does). Production untouched: the rehearsal used only the local staging stacks.

**Found at GATE G6a (a real browser, 2026-11-20): the first sign-in looped back to the app's login page.** Cause: when a person is not yet signed in at the identity site, Frappe sends them to the identity `/login` carrying the single sign-on continuation (its own `authorize` endpoint) as an ABSOLUTE URL of that site; the NXERP router refuses unknown destinations and absolute URLs, so the continuation was dropped, the person landed on the app's login page, and clicking the button again repeated it. The scripted rehearsal had missed it because its identity session already existed. Fix in `routing.py`: on an identity site only, that one endpoint is honoured (a same-site path stays, and an absolute URL is accepted only when its host is this site's own, with no user-info, and returned as a plain path); nothing else changes. Tests: `test_identity_site` 18 OK (hostile variants: another host, user-info, another endpoint, suffix host, `javascript:`; refused off the identity site), `test_routing` 31 OK. FACT: the scripted first-time sequence (anonymous authorize, identity login, router, authorize, app callback, app router) now ends with the user logged in at `hd`.
**Rehearsal note:** the edge sends `Host: $host` (no port), so redirects Frappe builds from the request host omit `:8080`; only the local rehearsal uses a non-default port. Production uses https on 443.

**Second finding at GATE G6a (2026-11-20): the "Sign in with NXERP" button pointed at the app site itself.** Frappe joins the Social Login Key's Base URL onto its three relative URLs only when "Custom Base URL" (`custom_base_url`) is ticked; otherwise the link stays relative and goes to the app. The spike and the first scripts had built the authorize link themselves, so they never saw it. Fix: `federation/setup.py` sets `custom_base_url` = 1 (a unit test pins it), the spike and the user-actions document now say so, and `scripts/rehearse_federation.py` now asserts the button's link is an absolute URL on the identity origin. **FACT:** rehearsal 32 PASS, 0 FAIL; and a real Chrome (Playwright driving `chrome.exe`, name mapping on, fake user) went hd `/login` -> click -> identity login -> fill -> `hd.example.test:8080/helpdesk/home` (every navigation logged: 302 to the identity site, 301 to its login, router keeps the continuation, 302 back to the app callback, 301 router, 200 Helpdesk). Still waiting for the person's own browser (GATE G6a).

**GATE G6a passed (2026-11-20):** the owner signed in with a real browser (fake user, staging stacks) and reached Helpdesk with no second password prompt ("SSO OK"). Break-glass proof for GATE G6b: see below.
**Break-glass proof (FACT, 2026-11-20, staging stacks):** the local `Administrator` signs in with the stack's own password on `hd`, `erp` and `id` (local login still on), and the recovery lines (`frappe.db.set_single_value("System Settings", "disable_user_pass_login", 0)` then `frappe.clear_cache()`) made local login answer again after it had been off, in the rehearsal. UNVERIFIED: the same lines typed in an interactive `bench console` (needs a terminal).

**GATE G6b passed (2026-11-20): "GO DISABLE LOCAL LOGIN" for the STAGING app sites `hd` and `erp` only (throwaway stacks on the owner's machine, fake data).** Done with `frappe.db.set_single_value("System Settings", "disable_user_pass_login", 1)` and `frappe.clear_cache()`. FACT afterwards: `/login` on both sites shows no password form and the "Sign in with NXERP" button; a password POST with the real break-glass Administrator password answers 401 and issues no `sid` (T7); single sign-on in a real Chrome (fake user) still lands on `hd.example.test:8080/helpdesk/home`. Local login stays OFF on these two staging sites; to turn it back on: `deploy/scripts/stack.sh <hd|erp> bench console`, then `frappe.db.set_single_value("System Settings", "disable_user_pass_login", 0)`, `frappe.db.commit()`, `frappe.clear_cache()` (the same lines were proved non-interactively in the rehearsal; the interactive console is UNVERIFIED). NOT done and not in scope: any production site, the identity site's own local login (kept on), and the server install.

## Hybrid database programme, Phase 7A: the owner-side command API (2026-11-20)

Branch `hybrid/phase-7-reads-writes` (from `hybrid/phase-4-shared-layer`, with `hybrid/phase-6-identity` merged: conflicts in `.gitignore`, `docs/PROGRESS.md` (kept both) and `hooks.py` (one `scheduler_events` with the relay, the federation jobs and the new prune), `test_scaffold.py` pins the combined hook set). **Done:** `contract_schema.json` and `check_contracts.py` (rule C9: every command lists `callers`: distinct registered or planned apps, never the owner); contracts `customer` (command `request_change`: `customer_group`, `territory`) and `contact` (`update_contact`: `full_name`, `email`, `phone`) with `callers: ["helpdesk"]` and `contract_version` 2; `registry.command_for`; DocType `NXERP Command Log`; patch `create_command_role` (role `NXERP Command Caller`, in `patches.txt`); `nxerp/shared/command.py` (`apply`: role, caller-to-app mapping from site config `nxerp_command_callers`, rate limit 600/min, writable fields only, idempotency row first, acting user applied with `frappe.set_user`, `needs_role`, `expected_version`, `doc.save()` without ignore_permissions, savepoint rollback of document and log row, structured error envelope) and the daily prune (cron 03:30); `docs/architecture/command-api-v1.md`.
**FACT, scratch site `phase3.localhost` (ERPNext + Helpdesk + nxerp):** `bench --site phase3.localhost run-tests --app nxerp --module nxerp.tests.test_commands`: 17 tests OK, including T19: a valid command changes the customer (modified by the acting user) and exactly ONE outbox row follows; the same key again changes nothing and returns the first result; a field outside `writable_fields` is 422 and stores nothing; a caller without the role, unmapped, or not listed is 403; an acting user without permission is 403 and nothing is stored; a stale `expected_version` is 409; a failing validation rolls back the document and the log row; an entity or command without a contract is 404; invalid acting users (missing, disabled, Administrator, Guest, without the role) 403; key reuse 409; rate limit 429; an unexpected failure is 503 with no trace, stores nothing, and a retry with the same key succeeds; contact email, phone and name change the primary rows; the prune removes only rows older than 24 hours; the log holds no field value and the code never uses ignore_permissions. Neighbours after the version bump: `test_outbox` 17 OK (one assertion now reads the version from the contract), `test_feed` 21, `test_scaffold` 5, `test_federation` 31, `test_identity_site` 18, `test_registry` 14, `test_shared_contracts` 30 (host, no database). `scripts/check_contracts.py` PASS for 7 contracts; `scripts/check_architecture.py` OK.
**UNVERIFIED:** the shared-service tests (they need the shared stack); the HTTP path of `apply` with a real API key (done in 7B/7C on staging).


## Hybrid database programme, Phase 7B: Helpdesk on the shared layer and the command API (2026-11-20)

`apps/helpdesk/helpdesk/integrations/shared/`: `settings.py` (site config `nxerp_shared_read`, unset = today), `read_client.py` (Read API: 2 s connect, 3 s read, one retry on 429 or a timeout, 60 s cache in Helpdesk's Redis, the last good row kept 24 h and shown flagged when the Read API is down, `synced_at` and a `stale` flag over 5 minutes, never raises), `command_client.py` (POST `nxerp.shared.command.apply`, one `Idempotency-Key` per user action reused by every retry, acting user id, `expected_version`, keys and secret from the environment or site config, a retry once after a timeout or 5xx), `api.py` (`get_customer_card`, `update_customer`, `update_contact`, `get_status`). `should_sync()` is false when the setting is on, which silences every mirror hook, the customer sync and the HD Customer hooks (all go through that one function); creating a customer from Helpdesk is refused with "Ask NXERP". `HD Customer.erpnext_customer` is renamed `customer_ref_id` (patch `rename_erpnext_customer_to_customer_ref_id`, pre-model-sync, idempotent) and `customer_name_cache` is added; the old integration code and tests only had that field name changed. Frontend: `TicketCustomerCard.vue` in the agent ticket view (banner "Customer details may be out of date"), settings screen shows the shared-read status and never reads `window.apps` when the setting is on.
**FACT, scratch site `phase3.localhost` (ERPNext + payments + Helpdesk + nxerp), `bench --site phase3.localhost run-tests --app helpdesk --module <module>`:** `helpdesk.integrations.shared.test_shared_integration` 30 OK (T20/T21: card fields from a stub Read API; timeout shows the cached name and the banner; nothing cached still answers with the remembered name; ticket-side save works with the Read API down; setting off: nothing is sent and updates refuse; a command is sent as the agent and a retry reuses the same key; a refusal shows NXERP's code; only contract fields can be asked for; no HD Customer insert or delete touches an ERPNext Customer (every document call is watched); the package names no ERPNext DocType and no SQL; the rename patch is idempotent and keeps values); **T20 with the setting off, the existing suites after the field rename:** `test_hd_customer` 27 OK, `test_erpnext_integration` 45 OK. **Environment note:** these two suites could not start until `payments` was installed on the scratch site (ERPNext's test fixtures need `Payment Gateway`); installed there, scratch only.
**UNVERIFIED:** the Vue components (no `node_modules` and no lint script in `hd-frontend`; `yarn build` was not run).
**Links to Customer still in Helpdesk DocTypes:** none found in `hd-frontend` types or DocType JSON other than the renamed reference field (`customer_ref_id` is a plain Data field, not a Link). 94 undecidable DocType names are listed by the check (see 7C).

## Hybrid database programme, Phase 7C: the boundary check, consumer contract tests, decision records (2026-11-20)

`scripts/check_architecture.py` rule R5: in every app under `apps/` other than the platform, a `get_doc` / `get_all` / `get_list` / `get_cached_doc` / `get_last_doc` / `new_doc` / `delete_doc` / `db.get_value` / `get_values` / `exists` / `count` / `set_value` / `delete` / `qb.from_` / `qb.DocType` / `db.sql` call whose DocType is a literal in the foreign set (the `source_doctype` of every contract owned by another app, minus Frappe core, plus Customer, Sales Invoice, GL Entry, Employee, Company) fails the run with `file:line`; a non-literal DocType name is a WARN with `file:line` (94 today, a person reviews them) and does not fail; `LEGACY_ALLOW` lists ten exact file paths (the old ERPNext integration, `hd_customer.py` and its test, one old patch) that Phase 8 work package 8D removes. `shared_service/tests/test_consumer_contracts.py`: for every `consumers` entry the Read API returns exactly the granted fields and refuses every other contract field and every field outside the contract; a non-consumer is refused; for every command a valid request passes the input rules and an out-of-contract field is 422. `scripts/shared_audit.sh t19 | t20 | t21 | t22 | phase7`. ADR-003 amendment 2 (Phase 7 addendum: the Customer bridge exception ends), `docs/architecture/overview.md` and `adding-an-app.md` (contract steps). Correction: `docs/architecture-isolation/shared-layer-jobs.md` said the database tests reuse the stack's database; they use a throwaway `shared_t_<random>` database each.
**FACT:** `python -m unittest apps/nxerp_platform/nxerp/tests/test_architecture.py` 25 OK (8 new R5 tests: every call form fails with file:line, raw SQL, contract owners add to the fixed list, own and core DocTypes pass, a variable warns, the allow-list exempts only the exact path, the CLI exits 1 and names the line); `python scripts/check_architecture.py` OK with 94 WARN; `deploy/scripts/shared.sh test -p "test_consumer_contracts*"`: 9 OK on real MariaDB. `bash -n` and `shellcheck` clean on `scripts/shared_audit.sh`.
**UNVERIFIED so far:** T19 to T22 on the staging stacks (next).


## Phase 7: staging run (steps 7.1 to 7.4) and checks (2026-11-20)

**Environment (staging = the Phase 5 stacks, FAKE data):** `erp` (NXERP: customers "NXT Fixture Customer A and B" with a primary contact each, the acting agent, the command caller `helpdesk-commands@example.test` with role `NXERP Command Caller`, the feed reader; site config `nxerp_shared_publish` 1 and `nxerp_command_callers`), the shared layer on the `nxerp-api` network (source `erpnext`, backfilled by `shared.sh rebuild --all`, Read API token for Helpdesk), `hd` (site config `nxerp_shared_read` 1, the Read API and command settings, a fake HD Customer linked to the NXERP customer, a fake agent, a fake ticket). Keys and the token are in git-ignored files under `deploy/env/shared/secrets/` (names only here: `feed-erp.key`, `helpdesk-commands.key`, `read-helpdesk.token`); on staging Helpdesk reads its settings from site config (production uses the environment). The front end was rebuilt inside the `hd` container (`yarn build`, 34 to 72 s: it compiles). `scripts/phase7_staging_fixtures.py` and `phase7_check_as_agent.py` create and exercise the fixtures.

**FACT, Check 7.1 (a change from Helpdesk lands in NXERP, and only there):** as the fake agent, `update_customer` set the customer's territory; NXERP's Customer shows the new territory with `modified_by` = the agent (not the service user); Helpdesk's `HD Customer` holds only `customer_ref_id` and a cached name; the Read API returned the new value after about 2.5 minutes in the first measurement (one-minute relay cron, projector poll, plus a 60 s client cache in my polling), so eventual consistency is "a minute or two".
**FACT, Check 7.2 (replay):** the same Idempotency-Key with different values returned the first answer unchanged; the territory stayed as first set; one `NXERP Command Log` row.
**FACT, Check 7.3 / T21 (shared layer stopped):** `scripts/shared_audit.sh t21`: the card shows the banner and a ticket still saves; the Read API was started again. **FACT, Check 7.4 (NXERP stopped):** the change is refused with "NXERP did not apply the change (unavailable): NXERP is unavailable; nothing was changed. Try again later"; the customer is unchanged after NXERP restarts; the ticket edit saved; the card still answered from the cache.
**FACT, `scripts/shared_audit.sh phase7`:** T19 PASS (first call applied, repeat returns the first result, exactly one outbox row, one log row); T20 PASS (33 then 35 Helpdesk shared-read tests on the `hd` site, which needed `allow_tests` set on that staging site); T21 PASS; T22 PASS (from the Helpdesk backend the restricted database server and `shared-db` cannot be reached; Helpdesk's own login gets error 1142 on ERPNext's database for both SELECT and DELETE; the standard database server is reachable by design because the identity site shares it, the account grants decide).
**FACT, real-browser dry run of the 6-line checklist (headless Chrome driven by Playwright, fake agent, `uat.mjs`):** sign in; the customer card shows on the ticket; the phone is changed through "Edit contact" and shows on the card at once and is in NXERP's own Contact; with the shared layer stopped the card shows "Customer details may be out of date" and the ticket still saves; after starting it again the banner is gone.

**Defects found by running it, all fixed:** (1) `stale` was judged by each row's `synced_at`, which only moves when the row changes, so an untouched customer showed "out of date" forever; it now means the SHARED LAYER is behind (projector lag over 5 minutes or no projector success for 5 minutes, from `/v1/metrics`); DECISION, deviates from the prompt's "older than 5 minutes" wording, and `row_age_seconds` is still returned; (2) the update gate required write permission on `HD Customer`, wrong for a change that goes to NXERP: it now requires a Helpdesk agent who can read the customer; (3) the command client sent no site name when calling NXERP's backend directly (`NXDESK_NXERP_SITE`, optional header); (4) the Vue card injected the customer-portal's ticket symbol instead of the agent view's and crashed the ticket page (found by the browser run); (5) `crypto.randomUUID` does not exist on a plain-http page: the action key is made with `getRandomValues`; (6) `test_outbox`, `test_projector` hard-coded contract version 1 (now read from the contract) and `test_feed` assumed Python's sort order equals the database collation (now the database's order); (7) the shared layer's containers had stayed on the old sync network after I changed the setting: they must be recreated (`shared.sh down` then `up`).
**Not implemented, by scope:** checklist line 5 "open the NXERP customer and see the open-ticket count (if enabled)": the `ticket_summary` display on the NXERP side is not built in Phase 7 (it says "if enabled"); the contact list for a customer (the Read API has no filter by customer).
**UNVERIFIED:** `vue-tsc` type checking (the build is Vite, which does not type-check); the Vue components in a browser other than headless Chrome; behaviour with https on the public edge.
**State left on the staging stacks:** local login is ON again on the `hd` staging site (it had been switched off in Phase 6 for the staging sign-in proof) so the fake agent can sign in directly for the checklist; the fake agent's password is in a scratch file outside the repository.

## GATE G7 resolution (2026-11-20)

DECISION (owner): G7 human UAT waived; the automated real-browser run is accepted instead. Not a human UAT pass. Re-run on 2026-11-20: 8 of 8 lines PASS (sign in, card shown with the NXERP name, phone change shown and stored in NXERP, banner with the shared layer stopped, ticket still saves, banner gone after restart). Sign-out was not scripted. Checklist line 5 (open-ticket count on the NXERP customer) is not implemented.

## Phase 8 start

ASSUMPTION: branch `hybrid/phase-8-cutover` is created from `hybrid/phase-7-reads-writes`, which already contains `hybrid/phase-6-identity` (merged in Phase 7), so the tree equals "phase 6 plus phase 7 merged". The draft PR base is `hybrid/phase-7-reads-writes`.
DECISION (owner): finish all Phase 8 work packages and rehearsals first, then do the production operations through the gates. The owner will supply production inputs (GO READ PROD, domain/DNS, TLS, mailbox, off-host backup and age key, sign-offs) when asked.

## Phase 8A: migration tools (2026-11-20)

FACT: `apps/nxerp_platform/nxerp/cutover.py` (identity_export/import, prune_helpdesk_site, reconcile, reserve_naming_series_offset, delta_export/import, feed_head), `tests/test_cutover.py`, `docs/architecture-isolation/rehearsal-dev.md`. `shared/feed.py` gained an unguarded `feed_head()` (a pure refactor: `head()` calls it after the reader check).
EVIDENCE: `bench --site phase3.localhost run-tests --app nxerp --module nxerp.tests.test_cutover` Ran 19 OK; `test_feed` Ran 21 OK; `ruff check apps/nxerp_platform` All checks passed; `python scripts/check_architecture.py` OK (94 WARN as before).
DECISION: the source encryption key comes from `NXERP_CUTOVER_SOURCE_ENCRYPTION_KEY`, never the file; prune keeps rows with no reference and also prunes Address (see rehearsal-dev.md).
UNVERIFIED: `uninstall-app` and prune on a restored real copy (rehearsal 1); whether pruning leaves orphan files (measured there).

## Phase 8B: cutover command line, interim ERP override, old-link redirect (2026-11-20)

FACT: `deploy/scripts/cutover.sh` (status, preflight, freeze, unfreeze, backup-source, clone-hd, build-id, reconcile, delta-export, delta-import, finalize-erp, move-erp); `deploy/docker/compose/isolated/legacy-erp.override.yaml` (the old backend joins `nxerp-api` as `erp-backend`; the old compose file is not edited); `edge/legacy.block.template` rendered by `edge-gen.sh` when `NXERP_LEGACY_HOST` and `NXERP_LEGACY_SITE` are set (301 for `/helpdesk` and `/helpdesk/<path>` to the Helpdesk host with path and query kept, everything else to `erp-backend:8000`, the app-to-app endpoints refused); `stack.sh restore`; `.gitignore` for `deploy/env/cutover/`; `reserve_naming_series_offset` gained `gap`.
DECISION: the redirect block is its own template, not a block inside `nginx.conf.template`, because a template cannot be conditional; `edge-gen.sh` already renders per-host blocks, so the optional block follows that mechanism. The old `NXERP_LEGACY_STACK` mode is unchanged.
DECISION: `freeze` also sets `nxerp_cutover_allowed` on the source (the tools refuse without it) and `unfreeze` removes it, so no one edits production config by hand. Order in `freeze`: maintenance mode on, incoming Email Accounts disabled, then the outgoing queue is flushed by hand (the scheduler does not run in maintenance mode) until empty or the timeout.
DECISION: incoming Email Accounts are switched with a direct database update (saving the document tests the mail server connection), names kept in `deploy/env/cutover/email_accounts.txt`. `unfreeze --restore-email` puts them back; without the flag it leaves them off, so the old site and the new Helpdesk never poll one mailbox together.
DECISION: `clone-hd` exports identity from the Helpdesk clone, not from the source, so the source needs no extra command; `build-id` pipes the encryption key between the containers (never a file or a command line).
EVIDENCE: `bash -n` and `shellcheck -x -S warning` clean on `cutover.sh`, `edge-gen.sh`, `stack.sh`; `nginx -t` successful on a generated edge file with the legacy block (nginx 1.27 image); dry runs of freeze, unfreeze, backup-source, clone-hd, delta-export, finalize-erp (missing path refused) and an unknown subcommand; a real `freeze --yes` and `unfreeze --yes --restore-email` on the scratch site: three incoming Email Accounts disabled then enabled again, maintenance mode on then off, T0 printed, finance counts recorded; `test_cutover` 20 OK.
DEFECTS found by running it: (1) `docker` inside a `while read` loop swallowed the rest of the list (stdin now from /dev/null); (2) `bench execute` prints nothing for a zero or an empty list (blank now means 0); (3) a space inside a JSON argument is mangled on its way through a Windows `docker.exe` (spaces are sent as `\u0020`, which Python reads back as a space); (4) Python on Windows ends lines with CR, which broke an account name (stripped).
HEALTHCHECK: `healthcheck.sh` needs no change. `stack.sh` already sets `NXERP_EXPECT_APPS` per stack from its env file (`hd`: frappe telephony helpdesk nxerp; `erp`: frappe payments erpnext nxerp; `id`: frappe nxerp), which is exactly the check each new site needs; the restored `hd` site holds all of them until `clone-hd` uninstalls erpnext and payments.
UNVERIFIED: `clone-hd`, `build-id`, `reconcile`, `delta-*`, `move-erp` and `finalize-erp` with `--yes` need the isolated stacks and a restored copy (rehearsals, step 8.2). The `legacy-erp.override.yaml` was not started: it needs the `nxerp-api` network and the old stack running with the isolated stacks (step 8.1).
NOTE: while the old backend carries the alias `erp-backend` on `nxerp-api`, the new `erp` stack must not start on that network with the same alias. Stop the old stack's backend first (step 8.9).

## Phase 8C: runbooks, workflow input, documentation (2026-11-20)

FACT: `docs/runbooks/isolation-cutover.md` (steps 8.1 to 8.13, roles, pass/stop/undo, who decides), `docs/runbooks/isolation-rollback.md` (rollback table, decision point D, RP0, RP1, RP2, RP-final, RP-erp, the sentence that reverting code does not reverse database changes), `docs/architecture-isolation/phase-8-user-actions.md` (the ten human steps with commands) with `rehearsal-1.md`, `rehearsal-2.md`, `decision-point.md` (empty tables). `overview.md` (the "one site, one login, one identity" title and rule 1 replaced, plus a topology section), `adding-an-app.md` (moving an existing app), `ADR-009` (migration and rollback decisions; the status is unchanged: it was already accepted by the owner on 2026-11-19, so nothing was changed there).
FACT: `deploy-staging.yml` and `deploy-production.yml` have an input `stack` (default, id, erp, hd, db, edge). Default is today's command (`./scripts/deploy.sh --tag <version>`); id, erp, hd run `./deploy/scripts/stack.sh <stack> deploy --tag <version>`, db and edge run `stack.sh <stack> up`; smoke runs for default only; a production rollback of an isolated stack is refused with a pointer to the rollback runbook. `stack.sh` gained a `deploy` action (it calls `deploy.sh` with the stack's env file, project and tier password).
ASSUMPTION: for the isolated stacks `DEPLOY_PATH` holds a checkout of the repository on the host, because `stack.sh` needs `deploy/env/isolated`; the single-site layout (`./scripts/deploy.sh`) is unchanged.
EVIDENCE: both workflow files parse as YAML with the new input and pass `yamllint` (relaxed, no line-length rule); `bash -n` and `shellcheck -S warning` clean on `stack.sh`; `python scripts/check_architecture.py` OK. No markdown lint is configured in this repository.
NOT RUN: no workflow has run on GitHub, with or without the `stack` input: there is no staging or production host, registry package, GitHub Environment or secret. The new runbooks have been followed only on the scratch bench and in dry runs.

## Phase 8E: shared-layer cutover, monitoring and alerts (2026-11-21)

FACT: `shared.sh repoint`, `rebuild-and-verify`, `cutover-order`; `shared_service/repoint.py` (`check_sources`, `rebuild_and_verify`) with the `check-sources` and `verify` commands; text metrics (`metrics.render_text`) on `/v1/metrics?format=text` or `Accept: text/plain` (JSON stays the default because Helpdesk's client reads it: DECISION, a replacement would break the card's staleness check); the projector now also records the owner's `outbox_pending` and `rebuild.py` records `rebuilt_at` (two gauge writes, no change of capture, feed, projector or Read API behaviour); `deploy/env/shared/alerts.example.yaml`; runbook sections in `shared-layer-recovery.md` (the cutover runbook already carries steps 8.11 to 8.13).
EVIDENCE: `bash -n` and `shellcheck -S warning` clean on `shared.sh`; `ruff check apps/nxerp_platform` clean; `shared.sh test` (real MariaDB, throwaway database) Ran 178, only the two alert-file tests errored because the rules file is outside the test container, they now skip there; on the host `TestAlertRules`, `TestTextMetrics`, `TestCheckSources` 9 OK (the file parses with PyYAML, holds the five rules, thresholds 300 and 900, metric names match the exporter); on the staging shared stack: `repoint` with an unreachable owner refused it, named the source (`FeedUnavailable`) and touched nothing; `repoint` with a valid file stopped the projector and replaced the sources; `rebuild-and-verify` printed `drift 0, ok true`; the projector was started again.
TESTS (8E list): re-point refuses an unreachable owner (`test_an_unreachable_owner_is_refused_and_named`); rebuild-and-verify fails when a drift is injected (`test_an_injected_drift_fails_the_verification`); the endpoint exposes every metric (`test_metrics_in_text_form_name_every_metric...` in test_readapi, `TestTextMetrics`); the alert rules parse (`TestAlertRules`).
UNVERIFIED: the alert rules were not loaded into a monitoring system (none exists here); the 10-minute stop test (step 8.13) was not run; `repoint` against real production owners.
NOTE: the staging projector had shown `unhealthy` for an owner outage earlier (it retried `FeedUnavailable`); after the re-point it started normally.


## Phase 8 rehearsals on the staging stacks (2026-11-21): two clean consecutive runs on a FAKE-DATA source

FACT: with the scratch site as the (neutralised) source and the staging `hd` and `id` stacks as targets, `freeze`, `backup-source`, `clone-hd`, `build-id`, `reconcile`, two new tickets on `hd`, `delta-export`, `delta-import`, `unfreeze` ran twice in a row: both exit 0 on every step, `reconcile` `RESULT: PASS`, replay with 0 conflicts. Freeze window 223 s and 186 s. Details, step times and the 11 defects found in the attempts before the clean runs: `docs/architecture-isolation/rehearsal-1.md` and `rehearsal-2.md`.
FACT (U10 settled): `bench uninstall-app erpnext` then `payments` works on a restored copy; `prune_helpdesk_site` then removed Comment, Version, Dynamic Link, Address, Contact and File rows that hung off ERP documents. Uninstalling queues hundreds of jobs (see defect 6).
FACT (U9): the 45 users, 68 roles and their Has Role rows and password hashes moved to the identity site by `build-id` (counts only in the output); the scratch source holds no 2FA secrets, so the 2FA re-encryption path is covered by unit tests only (UNVERIFIED on a real 2FA secret).
CHANGES made by the rehearsals: `cutover.sh` (pre-flight accepts 503, no `docker cp`, queue handling, stdin for loops), `healthcheck.sh` (`/login` is retried; EXPECT_APPS still needs no change), `cutover.py` (`site_time`, tags and hidden columns in the delta), 22 tests in `test_cutover`.
NOT DONE / UNVERIFIED: a rehearsal on a restored copy of the REAL production backup (waits for `GO READ PROD`); the before and after numbers (checks 8.1, 8.2); T1 to T8 re-run against the rehearsal stacks; single sign-on and 2FA of a seeded user through `id`; `legacy-erp.override.yaml` was validated with `docker compose config` and its effect reproduced with `docker network connect --alias erp-backend` (the scratch stack's own compose file was no longer in its original folder, so the override was not started with `up`).
STATE LEFT: the staging `hd` site now holds the clone of the scratch data (the Phase 7 staging fixtures were overwritten); `nxerp_cutover_allowed` is 1 on the staging `hd` and `id` sites; the staging `erp` backend and the shared projector run again; the scratch backend is detached from `nxerp-api`.

## Signup is open to anyone (2026-11-21)

DECISION (owner): self-signup has no gate for now. The operator switch `nxerp_enable_signup` is removed; Frappe's own Website Settings `disable_signup` is the only thing that can close it, and it is opened once on install and once on existing sites (patch `open_signup_for_everyone`, listed in `patches.txt`), never on every migrate. The reason the page said "Signup is not available" was the old default: the site config key was unset, so it stayed closed on purpose.
FACT: `api/account.py` (`signup_available`), `install.py` (`open_signup`, called from `after_install`, no longer from `after_migrate`), two patches, `e2e_fixtures.enable_signup`, 3 rewritten unit tests and 2 rewritten page tests, the browser test wording, `docs/runbooks/onboarding.md`, `docs/architecture/routes.md`, and the new `docs/features/signup-gate.md` (what the gate was, risks while open, a ready plan to bring it back).
EVIDENCE: `test_onboarding` 29 OK on the scratch bench; on the staging edge `curl -H "Host: erp.example.test" /signup?app=erpnext` showed "Signup is not available" before and the form (`nx-signup-form`) after the new code and `open_signup`.
UNVERIFIED: `test_onboarding_pages` (18 tests, they log in over HTTP and the scratch backend answers 404 in this bench, the same environment problem as in Phase 6) and the Playwright browser test were not run; an actual sign-up with email delivery was not tried (needs outgoing email).

## Production read-only look and the hosting plan (2026-11-21)

FACT (owner replied `GO READ PROD`): read-only survey of the Hostinger server and one `bench backup --with-files` per site (two backup sets left in each site's `private/backups`, the only thing written). Production is already two separate Frappe sites on two benches with versions equal to our pins; NXERP holds no real data, Helpdesk holds all of it (2.1 MB database, 16 MB files). `sudo` on the server needs a password. A copy of the NXERP backup is on the laptop (git-ignored, checksums match); the Helpdesk copy stalled at 522 KB and was not completed (the owner asked to stop and rethink).
DECISION (owner): host on the Hostinger server, not test against the live database. Plan: `docs/runbooks/hostinger-bare-metal-hosting.md` (blue/green copy of Helpdesk beside the live one, identity bench, shared layer as systemd units, backups first). The ERP move and the Helpdesk clone steps of Phase 8 are not needed in production.
NOT DONE: no change to the server, no unit files written yet, no rehearsal on the real Helpdesk data.

## Finding: the identity site's public Products page is empty (2026-11-21)

FACT: on `id` (`nxerp_site_role = identity`) the public `/products` page shows only the announced AIRA HRMS ("Coming soon"). Cause: `registry.public_entries()` and `public_entry()` use `installed_entries()`, and the identity site has no app installed; the enabled NXERP Peers (`erpnext`, `helpdesk`, both enabled on the staging `id`) feed only `active_entries()`, which the signed-in launcher uses. The public pages of `hd` and `erp` list their own app (Sria Helpdesk, NXERP) as designed.
JUDGMENT: for a front door on the identity site (people sign up and sign in once) the public pages should list the peers' apps and link to them. A partial change to `public_entries()` alone is not safe: `get_started.py`, `signup.py`, `welcome.py`, `no_access.py`, `api/account.py`, `api/access_request.py` and `onboarding.py` all resolve the app with `public_entry` or `get_entry` (installed apps), so the sign-up and request-access flow would break on a product tile.
OPEN WORK ITEM (not started): make the public site and the onboarding flow peer-aware on an identity site (list peers, send "Get started" and "Sign up" to the right place, create the access request on the identity site and let the existing federation provisioning deliver the grant), with tests. Needs the owner's decision on where accounts are created (identity site vs app site).

RESOLVED (display part, 2026-11-21): `registry.catalogue_entries()` lists installed apps, and on an identity site the enabled peers' apps with their origin; `public_site.products()` uses it and `present()` prefixes every link with the app's origin, so each tile on the identity site's home and Products pages leads to that app's own site (where sign-up and sign-in work). `public_entries()`, `public_entry()` and `get_entry()` are unchanged, so sign-up and access requests still resolve apps strictly. EVIDENCE: staging `id` `/products` and `/` now list NXERP, Sria Helpdesk and AIRA HRMS (links to `hd.example.test` and `erp.example.test`); 3 new unit tests pass on the scratch bench. UNVERIFIED: the 17 older tests in `test_public_site` that fetch pages over HTTP fail in this bench with a 404 (the same environment problem as before); the owner's question where accounts are created is still open, so a sign-up started from the identity site's tile happens on the app's own site.

## The standard Frappe pages of the sign-in flow now use the NXDESK look (2026-11-21)

FACT: nxerp's own `www` folder overrides four stock pages, using the same split layout as `/signup` and the platform hero: `/update-password` (set or change a password; calls Frappe's own `update_password` and `test_password_strength`; asks for the old password only without an emailed key; strength meter, show/hide, mismatch check), `/message` (every Frappe message: not permitted, expired links, verified), `/404` and `/error`. They keep Frappe's content (titles, messages, status codes, buttons) and only change the page around it. New: `www/update-password.html` + `update_password.py`, `www/message.*`, `www/404.*`, `www/error.*`, `templates/includes/nxdesk/state_page.html`, `public_site.platform_hero()`.
EVIDENCE: `test_themed_system_pages` 4 OK on the scratch bench; on the local bench (`localhost:8002`) and the staging `hd`, `id`, `erp` sites the pages answer with the new markup (200, and 404 for an unknown page); real-browser screenshots of all three; the form checks pass (a mismatch shows "Passwords do not match" and keeps Confirm disabled; a matching strong password enables it and shows the strength).
NOT DONE: a full set-password round trip with a real emailed key (needs outgoing mail to Gmail); the stock `/me` (My Account), `/update-profile`, `/third_party_apps`, `/qrcode` (2FA set-up) pages and the HTML of the emails themselves (welcome, reset password) still have the default Frappe look.

## Server deploy guide for the owner (2026-11-21)

FACT (read-only look, GO READ PROD): production code is the repository as of 2026-11-05 (commit 997ac7936); none of the sign-up, onboarding, shared-layer, command-API or themed-page work is on it. The server's own `/srv/apps/deploy-nxerp-apps.sh <sha>` updates both benches (and builds the Helpdesk SPA) but does not migrate; production Helpdesk already has `mute_emails` 0, `host_name https://helpdesk.nxsys.in` and a default outgoing Gmail account. Guide: `docs/runbooks/hostinger-deploy-steps.md` (backup, maintenance mode, deploy commit 230bb61016d8350b4ecb4e932b691131377c1a8d, migrate both sites, restart, checks, two rollbacks). NOT RUN: nothing on the server was changed by this step; the owner runs it.

## Domain plan (2026-11-22)

FACT (public DNS lookup, nothing changed): DNS for `nxsys.in` is at GoDaddy; `helpdesk.nxsys.in`, `nxerp.nxsys.in` and `aira.nxsys.in` already point to the server (200.234.40.52); `erp.nxsys.in` points to another server; `nxdesk.nxsys.in` and `id.nxsys.in` have no record. The server also runs an unrelated older service named `nxdesk-web`. Plan and the one record to add (`A nxdesk -> server`): `docs/runbooks/domains-and-dns.md`.

## Local Docker guide and launcher (2026-11-23)

FACT: `http://127.0.0.1:8180` answers 404 by design (the edge picks the site from the host name; with `Host: hd|id|erp.example.test` it answers 200). Added `scripts/open-nxdesk-local.ps1` and `.cmd` (open Chrome with `*.example.test` mapped to the edge) and `docs/runbooks/local-docker-setup.md` (fresh-clone guide: prerequisites, image build, env files, start order, launcher, 404 explanation, day-to-day, troubleshooting). EVIDENCE: the launcher ran and opened the front page; the stacks were checked with curl. NOT RE-RUN today: a full fresh-clone build and `create-site` from zero (steps follow `deploy/docker/compose/isolated/README.md`); the `*.localhost` option in the guide.

## India Compliance integrated into NXERP (2026-11-23)

DECISION (owner): India Compliance is part of NXERP. It is added as a pinned upstream app, not copied into this repository (project rule: upstream apps are never vendored; pins live in `deploy/apps.json`, ADR-002). `v16.11.1` @ `68982391ab0e487ba418c1f58359b193680136ec` (`frappe >=16,<17`, needs ERPNext, GPL-3.0).
FACT: `deploy/apps.json` (after `erpnext`), ADR-002 row and decision 6, `erp.env.example` (`NXERP_STACK_APPS` and `NXERP_EXPECT_APPS`), `registry.py` (`owns` for the ERPNext entry), `docs/runbooks/india-compliance.md`, handover note. `deploy/check_pins.py` OK (6 apps).
EVIDENCE: on the staging NXERP site (copy of the real NXERP database): `get-app` at the pinned commit, `install-app` exit 0 in 20 s, `migrate` and `bench build --app india_compliance` exit 0; GST Settings, the `gstin` field on Customer and four modules exist; our pages unchanged; no overlapping hook overrides (checked). On the all-apps scratch site with India Compliance installed: registry 14, routing 31, guard 14, themed pages 4, commands 17, outbox 17, feed 21, onboarding 29, federation 31, identity 18, cutover 22, Helpdesk customer 27, shared integration 33: all OK. On the NXERP-only staging site 10 older suites show failures because Helpdesk is not installed there (they assume both apps on one site): that is not an India Compliance effect (the same suites are green on the all-apps site).
NOT DONE: install on the live NXERP site (steps in the runbook); CI and `browser-tests/site.sh` still install the old app set on their one combined test site and were not changed; GST filing, e-invoice and e-way bill calls; the look of its Desk screens (unmodified upstream: the NXDESK theme covers the public and sign-in pages only).

## Plain-browser local stack, dev sign-up bypass, and a login bug (2026-11-23)

FACT: the edge now also answers to `<prefix>.localhost` (`server.block.template`, `edge-gen.sh`), so `http://id|hd|erp.localhost:8180/` open in a normal browser; the staging sites got `host_name http://<site>.localhost:8180` and the identity site's two peers point at those addresses; the running edge was recreated from this folder. `scripts/dev-signup-link.sh` (+ `dev_signup_link.py`) prints the set-password link instead of the email, and refuses outside local test sites. `deploy/env/isolated/LOGINS.txt` (git-ignored) lists the test logins.
BUG FOUND AND FIXED by signing in as a customer-level user in a real browser: `routing.on_session_creation` set Frappe's home-page flag to `/nxerp/go`; Frappe puts its own `/` in front for a Website User, so the login answer was `//nxerp/go` and the browser went to `http://nxerp/go` (an error page) for every new customer. The flag now has no leading slash for a Website User (System Users unchanged); new test `test_the_login_answer_for_a_website_user_has_no_double_slash`, `test_routing` 32 OK. After the fix the onboarding account lands on `/nxerp/no-access` (the "request access" page).
EVIDENCE: headless Chrome with no host mapping: front page, tile links, Helpdesk product page, onboarding sign-in, `/welcome/helpdesk` and the NXERP Administrator sign-in all pass. Administrator logins on id, hd and erp were checked against the running sites.
NOT DONE: real Gmail delivery; single sign-on through the identity site on this staging set (the app-side Social Login Key was erased by the real-data copy).

## Public site content and header depth (2026-11-26)

FACT (ran locally, 14 tests in `nxerp.tests.test_public_catalog` pass; browser check of the form on a local identity site): every information page now carries content beyond its intro (numbered flows, questions, tables, products, offices); Get in touch has contact cards, five offices (from Sria Infotech's own contact page) and a working form posting to `nxerp.api.enquiry.submit` (rate limited, honeypot, stored as `NXERP Enquiry`, optional email to site config `nxerp_enquiry_email`); the header has icon menus and a scroll shadow; product pages resolve on an identity site. ASSUMPTION: which mailbox takes enquiries (sales@ on the company page, hr@ beside each office). Needs `bench migrate` (new DocType) and a front-end build on the server.

## AIRA HRMS and Project Budgeting feeding the shared layer (2026-12-30)

DECISION (owner): the shared database layer also carries reference data from the linked products. This is new scope (ADR-009 assumed Frappe owners only); the tracking record is `docs/architecture-isolation/external-sources.md`.
FACT (built and run locally): `shared_service/aira_employees.py` reads AIRA's employee list and applies it to `employee_ref` through the one writer (`apply.apply_row`); contract `employee_ref` is now `active` with the new external owner key `aira_hrms` (lint: `EXTERNAL_APPS`); CLI `python -m nxerp.shared_service aira-employees [--once]`; unit `deploy/baremetal/systemd/nxerp-shared-aira.service`; env example; runbook `docs/runbooks/shared-layer-go-live-hostinger.md`.
EVIDENCE: 21 new tests (fake AIRA server, real MariaDB: insert, replay is a no-op, change, tombstone and return, inactive, failed read, empty read, mass-delete refusal, rejected key, helpdesk view shows no email); the whole shared-service suite, 199 tests, passes on MariaDB 10.11.20 and 11.8.10; `check_contracts.py` and `check_architecture.py` pass; governance tests updated (planned -> active for `employee_ref`).
NOT DONE: nothing is live on the server (the shared database, accounts and units are not created there; steps in the runbook need `sudo` and the MariaDB root password); the live AIRA read was not run through the adapter; Helpdesk does not read `employee_ref` yet; the frappe-side test modules `nxerp.tests.*` other than `test_shared_contracts` were not run (needs a bench).
BLOCKED: Project Budgeting (`project_ref`): no API key and the project-list endpoint is unknown. Tasks are not reference data and stay on the existing sync.

## Helpdesk reads AIRA employees from the shared layer (2026-12-30)

FACT (built, same PR as the AIRA feed): `helpdesk/integrations/shared/employees.py` reads `employee_ref` from the Read API for the task form's employee list (`api/task.py get_hrms_employees`). Switch: site config `nxerp_shared_employees` (off by default). It is used only when the AIRA sync reported success in the last 45 minutes; if off, not configured, down, denied, empty or stale it answers None and the endpoint asks AIRA exactly as before. Display only: the access screens and the AIRA identity mapping still ask AIRA directly (test `test_the_access_screens_still_ask_aira_directly`). New: `read_client._fetch_list`, `scripts/dev_fake_aira.py`, `docs/runbooks/local-shared-layer-demo.md`.
EVIDENCE: 7 new tests (the shared-integration module: 42 OK in the scratch Frappe bench) and `helpdesk.api.test_task_integrations` 70 OK after migrating that throwaway bench site. End to end on this machine: fake AIRA (12 people) -> `aira-employees --once` (12 inserted) -> Read API with a Helpdesk token -> `employees.get_employees()` in the bench returned the 11 active people; after changing a department and deactivating one person in the fake AIRA, one more sync reported 2 updated and Helpdesk then showed the new department and 10 people.
NOT DONE / FOUND: the AIRA key that was pasted into the chat is rejected by AIRA ("Invalid or inactive API key", HTTP 401), while the key already on the server works; so the real AIRA has not been read through the adapter on this machine. No attendance endpoint exists in AIRA's external API (404 on every guessed path); attendance needs the AIRA team first. The Helpdesk screen was not run in a browser (the running local `hd` stack uses an older image).

## Documentation for the next developer (2026-12-30)

FACT: all of the above is on branch `feat/shared-layer-external-sources` (PR #23 into `hybrid/phase-8-cutover`), not merged and not deployed: the team has not approved a server rollout. The full explanation (idea, what was built, what was not and why, how to run and test, gotchas, next steps) is `docs/architecture-isolation/shared-layer-developer-guide.md`; the database investigation (`docs/database-guidebook/`) and the corrected deployment plan for `b0c2b85` (`docs/runbooks/deploy-b0c2b85-hostinger.md`) were added to the same branch.
