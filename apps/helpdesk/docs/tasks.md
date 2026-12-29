# Task Management

Standalone internal work items for agents. Tasks share authentication, users, permissions, attachments, comments and
version history with the rest of Helpdesk, but have **no relationship to Tickets or Customers**: no link field, no
shared notifications, no hooks on ticket events.

## DocTypes

| DocType                  | Notes                                                                           |
| ------------------------ | ------------------------------------------------------------------------------- |
| `HD Task`                | Autoname `TASK-.####`, title field `subject`, track changes on.                 |
| `HD Task Project`        | Autoname from `project_name`. Optional grouping for tasks.                      |
| `HD Task Checklist Item` | Child table (`istable`): `item` (required), `done` (default 0).                 |
| `HD Task Milestone`      | Autoname `MS-####`. `milestone_name` and `project` (both required).             |
| `HD Task Designation`    | Autoname from `designation_name`. Master for the task form's Designation.   |
| `HD Task Freelancer`     | Autoname from `freelancer_name`; optional `email`. Master for freelancer assignees. |

`HD Task` fields: `subject` (required), `description`, `status` (default Planned), `priority` (default Medium),
`assigned_to` (defaults to the creator), `reviewer`, `project`, `milestone`, `assignee_type` (Employee or Freelancer,
default Employee), `department` (an HD Team), `designation`, `freelancer`, `start_date`, `due_date`, `progress` (read-only,
server-calculated), `checklist`, `blocked_reason`, `completed_on` / `completed_by` (read-only).

External references (all optional `Data` fields, no new DocTypes; legacy fields above are unchanged):
`pbt_project_id` (the reference), `pbt_project_name`, `pbt_project_status` (raw PBT status, e.g. `uat`);
`hrms_employee_id` (the reference), `hrms_employee_name`, `hrms_department`, `hrms_designation`. The id is what the
client sends; the other five are written by the server from the external API on insert or when the id changes, so a
client cannot choose them. See "External integrations (PBT and HRMS)".

## Workflow

Statuses: Planned, In Progress, In Review, Completed, Blocked, Cancelled. A new task may be created in any status (default
Planned); the transition table below applies to changes after creation. A task created as Blocked needs a Blocked Reason, and one
created as Completed gets `completed_on` / `completed_by` and 100% progress like any other completion.

| From        | To                        |
| ----------- | ------------------------- |
| Planned     | In Progress               |
| In Progress | In Review, Blocked        |
| Blocked     | In Progress               |
| In Review   | Completed, In Progress    |
| any         | Cancelled                 |

Every other move is rejected. All rules live in `HDTask.validate`, so they apply to the UI, the whitelisted APIs,
bulk operations and any other save (`frappe.client.*`, desk form, scripts).

- **Blocked** requires `blocked_reason`; the field is cleared on any other status.
- **In Review → In Progress** (return) requires a comment, stored as a core Comment and sent to the assignee.
- **In Review → Completed / In Progress** is limited to the task's reviewer or an Agent Manager / System Manager.
  The assignee can never approve their own task.
- **Completion** sets `completed_on` / `completed_by` from the server clock and session user and forces progress to
  100. Client-sent values are discarded. Reopening clears them.
- **Progress** = done checklist items / total, rounded half-up; 0 with no checklist.
- **Assignee type**: a Freelancer task requires `freelancer` and clears `assigned_to`, `department` and `designation`
  (and is not defaulted to the creator); an Employee task clears `freelancer`.
- **Milestone** must belong to the task's project.
- `due_date` may not precede `start_date`; `assigned_to` and `reviewer` must be enabled users.

## Permissions

| Role           | Access                                                                    |
| -------------- | ------------------------------------------------------------------------- |
| Agent          | Create, read and write tasks they own, are assigned to or review. No delete. |
| Agent Manager  | Full access to every task, including delete.                              |
| System Manager | Full access to every task, including delete.                              |

Enforced by DocType permissions plus `permission_query` (list filtering) and `has_permission` (document check) in
`hd_task.py`, registered in `hooks.py`. The API never trusts a user id from the client; the actor is always
`frappe.session.user`.

## API (`helpdesk.api.task`)

All endpoints require an Agent, Agent Manager or System Manager. Read endpoints accept GET and POST; write endpoints are POST-only.

| Endpoint                | Purpose                                                                                 |
| ----------------------- | --------------------------------------------------------------------------------------- |
| `get_tasks`             | Paginated list. `view`: my, all, overdue, due_this_week, unassigned. `filters`: status, priority, assigned_to, project, search. `page_size` is capped at 100. |
| `get_task_form_options` | Choices for the New task form: milestones of `project`, departments (HD Teams), designations, freelancers, and active agents (narrowed to the `department` team's members). |
| `get_pbt_projects`      | PBT projects (every page) as a read-only proxy. Optional `search`, `status`, `client_id`. |
| `get_hrms_employees`    | HRMS employees, each with `user`: the active agent with a Confirmed AIRA link to the id, else null. |
| `get_hrms_employee`     | One HRMS employee by id (same shape, 404-style error when unknown).                     |
| `get_task_counts`       | Counts for each view plus open tasks.                                                   |
| `get_task`              | One task with checklist, attachments, comments and activity. Also `allowed_statuses` (the statuses this user may move it to now, computed by the same helpers as `HDTask.validate`) and `today` (the site's date). |
| `update_task_fields`    | Save sidebar edits: only `priority`, `reviewer`, `project`, `pbt_project_id`, `milestone`, `start_date`, `due_date` (anything else is refused). Write access required; saved with `doc.save()`, so `HDTask.validate` checks every rule. Returns the whole task, or `{access_lost: true}` when the edit took away the caller's own access. |
| `update_status`         | Move a task through the workflow; `reason` is the blocked reason or return comment.     |
| `update_checklist`      | Replace the checklist; progress is recalculated server-side.                            |
| `add_comment`           | Add a comment (mentions are restricted to users who can access the task).               |
| `reply_via_email`       | Email a reply about the task (write access). Validates To/Cc/Bcc, throws "No outgoing email account is configured" before writing anything, stores a `Communication` linked to the task (`Sent`) and queues the email. `get_task` also returns `emails` (those Communications) and `reply_recipients` (assignee and reviewer emails). |
| `get_mentionable_users` | Users who may be mentioned on a task.                                                   |
| `bulk_assign`           | Assign many tasks. Each task is processed in its own savepoint; failures are reported per task. |
| `bulk_update_status`    | Same, for status changes.                                                               |

## Notifications

In-app only, through Frappe's `Notification Log` (not the Ticket `HD Notification`), best effort and never failing the
task operation. Nobody is notified of their own action.

- Assigned (on create and on reassignment) to the assignee.
- Returned from review, with the reviewer's comment, to the assignee.
- Overdue, to the assignee.

### Scheduler

`helpdesk.helpdesk.doctype.hd_task.hd_task.notify_overdue_tasks` runs daily (`scheduler_events["daily"]`). It finds
open tasks past their due date and sends one overdue notification per task per due date (the subject carries the due
date, so a moved due date can notify again).

## Frontend

The Tasks list uses the same generic list as Tickets (`ListViewBuilder` with `useView("HD Task")`), so it has the
Refresh / Filter / Sort / Columns controls, the 20 / 50 / 100 page-size footer and saved, private and public views.
The quick-filter inputs sit left of the Refresh / Filter / Sort / Columns buttons, as on Tickets: **ID**, **Subject**
(both "like" matches) and **Assigned To** (a dropdown of enabled users with the Agent role). They combine with the default
views, the Filter button and paging. A quick filter on Assigned To replaces the assignee condition of the My and Unassigned
views (same behaviour as every quick filter on the Tickets list). Everything else is filtered through the Filter button.

- Routes: `/helpdesk/tasks` (list) and `/helpdesk/tasks/:taskId` (detail page, `TaskPage.vue` reusing `TaskDetail.vue`).
  Sidebar entry **Tasks** directly after Contacts (`layoutSettings.ts`).
- Opening a task: clicking a row opens `TaskDetail` in a side panel next to the list (`?task=<name>` on the URL, so Back,
  refresh and shared links keep it open). Below `lg` the panel covers the list. The row link is replaced through the
  `onRowClick` option of `ListViewBuilder`, which also stops a cell click from applying a filter. The open row's subject
  is bold. Status changes in the panel reload the list. `/helpdesk/tasks/:taskId` still works as a full page.
- No default filter: the Tasks list always starts unfiltered. `skipDefaultViewFilters` ignores filters saved on the user's
  default `HD View` and stops saving new ones there, because a one-off Status filter would otherwise become the landing
  state. Sort and columns are still saved.
- Columns: `default_list_data` widths are proportional (`minmax(0, Nfr)`) so the list fits its width with no horizontal
  scrollbar.
- Header: breadcrumb `Tasks / List` with the view dropdown, and a **Create** button that opens `NewTaskDialog` (titled New task; its button is **Assigned**). Field order: Task Title (required), Project, Milestone
  (follows the project), an Employee/Freelancer switch, then for Employee Select Employee (disabled with "Select project
  first" until a project is chosen; changing the project clears it and the milestone), or for Freelancer a Select Freelancer dropdown,
  then Status (all six, default Planned; Blocked shows a required Blocked reason), Start Date and End Date (stored as
  `due_date`; may not precede the start). **Assigned** validates Task Title and the assignee (Select Employee, or Select Freelancer when that switch is active), with inline errors
  that clear on edit, then saves the form into the module-level draft (`taskDraft.ts`), closes the dialog and goes to
  `/helpdesk/tasks/new`. Nothing is created there. The task is created only by **Submit** on that page. There is no Allocated Hours field.
  **New task page** (`TaskNew.vue`): breadcrumb `Tasks / New task`; a read-only summary of the draft (project, milestone,
  assignee and type, status, due date) with **Edit** (or **Assign** when nobody is chosen), which reopens the dialog prefilled
  from the draft and, on **Assigned**, updates the draft without navigating; a **Subject** input (placeholder "A short
  description", max 140) prefilled from the title; and the ticket composer (`TicketTextEditor`) bound to the draft
  description. Attach, image and video are hidden (`hide-uploads`), because uploads would attach to a task that does not
  exist yet. **Submit** requires a Subject, then calls `create_task` with the draft and a per-draft `request_id` (a retry
  returns the task already created); on success it clears the draft, toasts "Task created" and replaces the route with
  `/helpdesk/tasks/:taskId`; on error it shows the server message and keeps the draft. Opening `/helpdesk/tasks/new` with no
  draft (or after a reload) starts an empty draft and shows "Not assigned"; the server still decides what is valid, and an
  Employee task with no employee defaults to the creator as before.
  **Project** lists PBT projects (value `pbt:<project_id>`) followed by existing local `HD Task Project`s marked
  "(local)" (value `local:<name>`); **Milestone** is only enabled for a local project, because milestones exist only for
  those. **Select Employee** comes from HRMS and lists every HRMS employee: there is no project or milestone team data
  yet (not in HD Task Project, HD Task Milestone or the PBT contract), so the list is not narrowed by project. The form has no
  Department or Designation field; the `department` / `designation` fields stay on `HD Task` for existing records. The form never sends `assigned_to` for an
  HRMS employee. See "External integrations (PBT and HRMS)". Freelancers still come from `HD Task Freelancer`.
- Default views (frontend only, no saved records): All tasks, My tasks, Overdue, Due this week, Unassigned. Each puts its
  filters on the URL (`?tview=...&filters=[...]`), see `viewFilters` in `taskMeta.ts`. `@me` is resolved server-side.
- Select banner: **Assign** and **Status** (`TaskBulkDialog.vue`, calling `bulk_assign` / `bulk_update_status`), plus the
  list's standard Delete for managers.
- Files: `desk/src/pages/tasks/`: `Tasks.vue`, `TaskPage.vue`, `TaskDetail.vue`, `NewTaskDialog.vue`,
  `TaskBulkDialog.vue`, `TaskReasonDialog.vue`, `TaskUser.vue`, `taskMeta.ts`.
- `useView` returns to the list the user is on after creating or deleting a view (it used to assume Tickets).

### List configuration

- Default columns come from `HDTask.default_list_data` (ID, Subject, Status, Priority, Assigned To, Due Date, Project);
  the generic list does not read `in_list_view`. Users change columns with the Columns button.
- Quick filters come from `in_standard_filter` on `subject` and `assigned_to` in `hd_task.json`, plus ID (`api/doc.py`,
  marked `# HD Task module`). `assigned_to` is a Link to User, which would offer everyone, so `get_quick_filters` turns it into
  a Select whose choices come from `HDTask.assignee_filter_options` (enabled System Users holding the Agent role; nobody
  who cannot list tasks gets any). Filtering is the generic `get_list_data` -> `frappe.get_list`, so the `HD Task`
  `permission_query` still applies: a filter can only narrow what the agent may already see.
- **Assigned To column**: a Freelancer task has no `assigned_to` user, so `get_list_data` also loads `assignee_type` and
  `freelancer`, and `HDTask.add_freelancer_names` adds `freelancer_name` to each row (`get_tasks` does the same). The cell shows
  the freelancer's name with a small "Freelancer" hint, as the task sidebar does.
- `get_task_counts` is kept in the API but the list page no longer calls it.

## External integrations (PBT and HRMS)

Status: **code prepared, not verified against the live servers** (both timed out from the backend container and the
Windows host on 2026-10-30). Everything is tested with mocked responses only.

- Code: `helpdesk/integrations/external/` with `client.py` (shared HTTP helper that takes the variable names per
  service, so PBT and HRMS never share a key), `pbt.py`, `hrms.py` and `mapping.py` (confirmed AIRA link to User). Proxies are in
  `helpdesk/api/task.py`; the checks on save are in `HDTask.validate_pbt_project` / `validate_hrms_employee`.
- Configuration, read from the environment first, then `site_config.json`: `PBT_API_BASE_URL`, `PBT_API_KEY`,
  `HRMS_API_BASE_URL`, `HRMS_API_KEY`. Keys are only sent as the `X-API-Key` header, never to the browser, and never
  appear in error messages. They are **not yet set** in the Docker stack.
- Redirects are never followed (`allow_redirects=False` in `client.get_json`, which every PBT and AIRA call uses):
  `requests` would resend the `X-API-Key` header to the new address. A 3xx answer becomes "<service> answered with an
  unexpected redirect" (`ExternalAPIError`, status kept, Location not shown) and is not retried; the PBT jobs back off
  as for any other error. The NXDESK shared-data clients (`integrations/shared/`) are separate and unchanged.
- Requests use a 3 s connect / 10 s read timeout and normal TLS verification. HTTP 429 is retried once when the wait
  (`retry_after_seconds`, else `Retry-After`) is 5 s or less; 400 / 401 / 403 / 429 / other errors become short,
  translated messages.
- **PBT**: `GET /api/v1/projects/` in the documented envelope; all pages are fetched (capped at 50). There is no detail
  endpoint, so a project is verified with the `project_id` filter and an exact id match. Projects are never copied into
  `HD Task Project`. Milestone, budget, invoice and contact data are not in the API and are not stored.
- **HRMS (AIRA)**: contract confirmed by the AIRA team on 2026-12-23 from a fictional sample; no real response seen yet.
  `GET /api/external/employees/`, `X-API-Key`, `page` from 1 and `page_size` up to 100 (Helpdesk asks for 100), sorted
  by `employee_id`, body `{"status", "message", "data": {"count", "page", "page_size", "total_pages", "results"}}`.
  Paging stops at `total_pages` (a later page repeats the last page). Inactive employees are listed only with
  `include_inactive=true`. Detail `GET /api/external/employees/{employee_id}/` returns the record in `data`, inactive
  ones included; an unknown id is HTTP 404, a bad or revoked key 401, more than 600 requests an hour per key 429. A body
  with `"status": "error"` is treated as a failure. `hrms.py` reads only `employee_id`, `full_name`, `email`,
  `is_active` (and `department` / `designation` for the task form); AIRA's other fields (phone, manager, dates, ...)
  are dropped. The list API has no search or filter, so Department / Designation filtering is done on the fetched list.
- **Employee list cache**: `hrms.get_employees` (the task form's Employee list, `get_hrms_employees`) keeps a complete,
  non-empty list in Redis (`hd_aira_employees`, site-scoped) for `EMPLOYEES_CACHE_SECONDS` = 300, so reopening the list
  costs no AIRA request. A failed read, a read that stopped at the 50-page cap, or an empty list is returned (or raised)
  but never cached. The cache is read from Redis directly, not Frappe's per-request copy. The hourly match
  (`get_employee_directory`) never uses it. With N employees the list costs at most 12 × ⌈N/100⌉ requests an hour, the
  match ⌈N/100⌉ more, against AIRA's 600 per key.
- **Validation on save**: `pbt_project_id` / `hrms_employee_id` are looked up only when new or changed, so editing an
  existing task never depends on the external servers. An unknown id, or an unreachable server, rejects the save. A task
  may not have both `project` and `pbt_project_id`; the existing milestone rule still applies, so a PBT task cannot
  carry a milestone yet.
- **Employee to user**: `assigned_to` is set only to the enabled user of the active HD Agent with a **Confirmed** AIRA
  link to the HRMS employee id (`mapping.map_aira_employee_to_user`; since Phase 1 of the AIRA link security,
  2026-12-23). An email never links an employee to a user, an id is never treated as a user id and no user is created. An unmapped employee leaves `assigned_to` empty (the creator is not
  substituted), so the task is not in anyone's My tasks, nobody is notified, and only the creator and managers can open
  it. Assigning the task to a Help Desk user directly later clears the HRMS employee. Freelancer tasks clear it too.
- The generic list gained two default columns, **PBT Project** and **Employee** (`default_list_data`), so tasks that use
  the external references are not blank in Project / Assigned To.

## Project Budgeting task sync

Status: **code and tests written; 55 sync/matching tests and the existing task suites pass on a disposable test site
with every PBT and AIRA call mocked (2026-12-22). Not connected to the real PBT or AIRA servers; not enabled anywhere.**
Owner decisions: one-way copy, read-only in Helpdesk, `needs_attention` → Blocked, comments and files allowed, no overdue
reminders (2026-12-21); deleted tasks are Cancelled (never deleted), unmatched and freelancer tasks are kept for managers
only, AIRA IDs are matched by email and may be corrected by managers only (2026-12-22; replaced on 2026-12-23 by
manager-confirmed links, see below). PBT's answers of 2026-12-22 are
the contract below.

- Code: `helpdesk/integrations/external/pbt_task_sync.py` (feed, daily check, reassignment, request budget, pauses),
  `aira_mapping.py` (AIRA match), `pbt.get_tasks_page` / `pbt.get_project_tasks_page` / `pbt.normalize_task`,
  `hrms.get_employee_directory`, `mapping.map_aira_employee_to_user`; rules in `HDTask` (`protect_pbt_task`,
  `protect_pbt_task_deletion`, `set_source`, `set_default_assignee`) and `HDAgent` (`protect_aira_mapping`,
  `reassign_pbt_tasks`). Tests: `helpdesk/api/test_pbt_task_sync.py`, `helpdesk/api/test_aira_employee_mapping.py`;
  helpers (`FakePBTServer`, `pbt_feed`, `aira_directory`, `reset_pbt_sync_state`, ...) in `helpdesk/test_utils.py`.
- Settings (environment first, then `site_config.json`): `PBT_TASK_SYNC` = 1 switches every job below on (off by
  default); `PBT_API_BASE_URL` (`https://project.nxsys.in`) / `PBT_API_KEY`; `HRMS_API_BASE_URL`
  (`https://aira.nxsys.in`) / `HRMS_API_KEY` — a key issued to Helpdesk by the AIRA team, never PBT's own AIRA key;
  optional `PBT_WEB_URL` (defaults to `PBT_API_BASE_URL`) for the task link.
- Jobs (`hooks.py`), all sharing one file lock: `sync_tasks` every 5 minutes (cron), `reconcile_tasks` daily
  (`daily_long`, long queue), `aira_mapping.sync_aira_employee_ids` hourly at :15 (cron).

### PBT contract (confirmed by the Budgeting team, 2026-12-22)

`GET` only, `X-API-Key`, JSON, `page_size` ≤ 100, 1,200 requests an hour per client IP for the Helpdesk endpoints.
`/api/v1/tasks/`: `updated_since` inclusive (`>=`), ordered by `updated_at` then `task_id`. `/api/v1/projects/{id}/tasks/`:
every status unless `?status=`, ordered by milestone order, end date, `task_id`; a deleted task disappears; a deleted
project answers 404 "Project not found.". `description` is plain text with line breaks, never null ("" when empty), no
length limit; `title` plain text, at most 255 characters. Renaming a project or milestone does **not** change the tasks'
`updated_at` on production yet (planned for PBT's next release). Task page: `/task-management?taskId={task_id}`.

Checked against the handoff document with fake responses: its task sample is read field by field (integer `task_id`,
`project_id`, `milestone_id` become text; hours arrive as strings); untracked hours (`null`) are stored as 0 (Frappe keeps
an empty Float as 0); `""` descriptions stay empty. The document does not list the fields of
`/projects/{id}/tasks/`, so a row from it is used to create or overwrite a task only when it has every field of the task
feed (`pbt.TASK_FIELDS`, flag `complete`) and, for a stored task, a newer `updated_at`; otherwise it only proves the task
exists (deletion check) and refreshes the milestone name. Its paging (`page`, `page_size` ≤ 100, `total_pages`, `count`)
is assumed to match the documented envelope.

### Change feed and cursor

`GET /api/v1/tasks/?updated_since=<since>&page=<page>&page_size=100`. The cursor `{since, page}` is stored in
`DefaultValue` (`hd_pbt_task_cursor`) after every page, so a run that stops (request limit, error, worker timeout)
continues where it was; with no cursor it starts from the newest stored `pbt_updated_at` (whole seconds, so it re-reads
rather than skips), and with no task at all it loads everything.

- After a page with mixed timestamps: `since` = newest `updated_at`, page 1.
- A page whose tasks all share one timestamp T: the feed is ordered, so every task of the result is at or after T and
  page n+1 from T equals page n+1 of the current query; the cursor becomes `{T, n+1}`. This is how more than 100 tasks
  with one timestamp are read without moving the time past them (tested with 250). On the last page the same page is read
  again next time, so a task later added at T is not missed.
- A task returned again (the inclusive boundary) is skipped by its id: in the run by `(task_id, updated_at)`, across runs
  because a stored `pbt_updated_at` that is not older means "unchanged" and nothing is saved.
- Limitation: PBT paginates by page number, not by a keyset. If a task inside a run of identical timestamps is changed
  while those pages are read, the tasks behind it shift one place forward and one can be passed over. The daily check
  repairs it (below), so the worst case is a delay of up to a day, not a lost task.
- Writing the cursor deliberately avoids `frappe.db.set_default`, which clears the whole site cache on every call.

### Fields, assignee and visibility

- `title` → `subject` (255 characters; the field is 255 long), `description` escaped with newlines as `<br>`, `status`
  planned → Planned, in_progress → In Progress, completed → Completed, needs_attention → Blocked with the reason "Needs
  attention in Project Budgeting" (raw value in `pbt_task_status`); `project_id` / `project_name` → `pbt_project_*`;
  `pbt_milestone_id` / `pbt_milestone_name`; `start_date` / `end_date` → `start_date` / `due_date`;
  `pbt_allocated_hours` / `pbt_consumed_hours` (0 unless time-tracked); `pbt_updated_at` (UTC); `source` = "Project
  Budgeting"; `pbt_removed_on` when the daily check cancelled it.
- Assignee: an employee's `resource_code` is the AIRA employee ID. `HDTask.set_default_assignee` sets `assigned_to` to the
  user of the **active** HD Agent with a **Confirmed** AIRA link to that id, if the user is enabled; otherwise nobody. A freelancer
  (`assignee_type` Freelancer, no `freelancer` record) and an unassigned task get no user.
- Visibility: the existing `permission_query` / `has_permission` (managers see all; an agent sees tasks they own, are
  assigned or review). Synced tasks are created by the scheduler (owner Administrator) and have no reviewer, so an
  employee sees exactly the tasks assigned to them, and unmatched, freelancer and unassigned tasks only managers see.

### AIRA link on HD Agent (manager-confirmed)

Phase 1 of the AIRA identity-linking security (2026-12-23). AIRA confirmed that an employee id is not permanent (an
AIRA administrator can correct it and an old id can be reused for someone else later), that an email change keeps the
id, and that an email can be personal and can change. So neither an id alone nor an email alone may link a person:
an Agent Manager confirms every link, and only a Confirmed link of an active agent grants Project Budgeting tasks.

- Fields: `aira_link_status` (Not linked / Suggested / Confirmed / Paused, default Not linked),
  `aira_employee_id` (unique; only a manager-confirmed id, filled only while Confirmed or Paused),
  `aira_suggested_employee_id` (a candidate, grants nothing), `aira_pause_reason`, `aira_confirmed_by`,
  `aira_confirmed_on`, `aira_email_fingerprint` (hidden, permission level 1 so only System Managers can read it; see
  "Confirming a link"), `aira_record_id` (AIRA's permanent record id, empty until AIRA's API provides it), and the history fields `aira_mapping_source` / `aira_mapped_on` (how and when the id last changed;
  read-only, grant nothing).
- Access: `mapping.map_aira_employees_to_users` / `map_aira_employee_to_user` return a user only for an HD Agent with
  `aira_link_status` Confirmed, `is_active` 1 and an enabled user. Synced PBT tasks (`set_default_assignee`,
  `pbt_task_sync.expected_assignee` / `reassign_tasks`), Helpdesk tasks given an HRMS employee
  (`HDTask.validate_hrms_employee`) and the `user` of `get_hrms_employees` / `get_hrms_employee` all go through it.
  Not linked, Suggested and Paused agents, and inactive agents, receive no employee task; their tasks become unassigned
  (managers only), never deleted, with comments and files kept. Managers and Administrators see every task as before.
- Confirming a link (Phase 2, 2026-12-23; `integrations/external/aira_link.py`, endpoints in `api/aira_link.py`, form
  script `hd_agent.js`): on the HD Agent form an Agent Manager or System Manager sees an "AIRA Link" menu (ordinary
  agents see the fields read-only and no menu). "Confirm AIRA Link" opens a dialog prefilled with the suggestion,
  shown as a candidate only. "Check in AIRA" (`check_aira_candidate`) reads AIRA afresh and shows the employee's name,
  department and designation and whether AIRA's email is the agent's Help Desk email (yes/no; the email itself is never
  sent to the browser). The manager must tick "I have checked that this AIRA employee is the same person as this agent"
  before "Confirm link" (`confirm_aira_link`, `verified=1` required by the server too). The server then checks again:
  - the whole AIRA list is read (`hrms.read_directory_rows`, include_inactive, every page or nothing); the id must be
    listed, not with two different sets of details, active, with a usable email; no other active employee may have the
    same email (ambiguous); the id must not be linked to another agent; AIRA's detail record must give the same email;
  - any failure (AIRA error, redirect, missing page, empty list, any of the above) refuses the confirmation with a
    reason that never names the email, and stores nothing.
  On success it saves Confirmed, the id, `aira_confirmed_by` (the manager), `aira_confirmed_on` and the fingerprint,
  clears the suggestion and pause reason, and the agent's synced tasks follow. A personal AIRA email that differs from
  the Help Desk email can be confirmed; the dialog warns about it. "Confirm a different employee" replaces a confirmed
  id the same way; "Pause" asks for a reason (`pause_aira_link`); "Remove link" unlinks (`remove_aira_link`). Every
  endpoint is POST, manager-only, and checks again inside `aira_link` and on save.
- Email fingerprint: `aira_link.email_fingerprint` = `v1:` + HMAC-SHA256 of the email normalised by
  `normalize_email` (Unicode NFKC, trimmed, lower case; exactly one `@` with text on both sides, no inner spaces, else
  no fingerprint), keyed with HMAC-SHA256(site `encryption_key`, "helpdesk:aira-email-fingerprint:v1"). One-way, and
  without the site key a list of guessed emails cannot be hashed and compared. `fingerprint_matches` compares in
  constant time. Taken only at confirmation, from the email AIRA's list and detail record agree on. Never logged,
  returned or shown. DECISION: if a site's encryption key changes, every fingerprint stops matching; Phase 3 must then
  treat a mismatch as "needs review", which only removes access, never grants it.
- Rules on save (`HDAgent.protect_aira_mapping`):
  - Any change of an AIRA field by someone who is not an Agent Manager, System Manager or Administrator is refused
    (`PermissionError`, through the desk, `frappe.client` or any API).
  - Confirmed, `aira_employee_id`, the fingerprint and the confirmation details are accepted only from
    `aira_link.confirm` (flag `from_aira_confirmation`), and only when the user is a manager, the status is Confirmed
    with an id, the fingerprint has the `v1:` form, `aira_confirmed_by` is the current user, and no other AIRA field
    changed. Choosing Confirmed or typing an id by hand is refused ("Use Confirm AIRA Link").
  - By hand a manager may only pause a confirmed link (the id stays, access stops), step back to Suggested (only
    when a suggestion exists) or choose Not linked; the latter two clear the id, fingerprint and confirmation. A paused
    link grants nothing until it is confirmed again through the dialog, which takes a fresh fingerprint.
  - Nobody types in the suggestion, `aira_record_id`, `aira_mapping_source` or `aira_mapped_on`.
  - History: every link change adds a timeline note on the agent (confirmed for id X (was Y), paused with the reason,
    suggested, removed (was id X)), never naming an email or the fingerprint, and the change is in the version
    history (`track_changes`).
- Hourly link check (Phase 3, 2026-12-24; `aira_verification.py`): the hourly job `aira_mapping.sync_aira_employee_ids`
  (still only when `PBT_TASK_SYNC` is on) holds a file lock (`helpdesk_aira_hourly`; a run that finds it taken does
  nothing), reads AIRA's whole list once (`hrms.read_directory_rows`, include_inactive, every page or nothing), checks
  every Confirmed link against it (active agent or not, so a reactivated agent is never let back in on stale data),
  then runs the suggestion match below on the same read. A link stays Confirmed only while AIRA lists, under the
  confirmed id, one active record whose email matches the stored fingerprint and no other active employee has that
  email. Otherwise it is paused at once, with a fixed reason (no id, email or name in it):
  - `id_changed`: the confirmed email is now listed under another id (corrected id, possibly reused);
  - `conflict`: the id is listed twice with different details, or another active employee has the same email;
  - `inactive`: the id is listed as inactive;
  - `email_changed`: the id's email no longer matches the fingerprint, or the fingerprint cannot be checked (none
    stored, or taken under another site encryption key);
  - `missing`: the id is absent from two complete reads. Absent from the first complete, non-empty read (and the
    person not listed under another id) → exactly one more complete read; listed there → judged on that read (kept if
    it matches, paused for the change otherwise); absent again → paused. An error, redirect, 429, missing page or
    empty list in the second read is no evidence: those links stay as they are until the next hour, and one
    counts-only "AIRA link check: second read failed" Error Log is written. A failed, incomplete or empty first read
    changes nothing at all (no second read, no suggestions).
  Pausing (`pause_link`, flag `from_aira_verification`, which may only turn Confirmed into Paused with a reason)
  keeps the id, fingerprint and confirmation, adds the timeline note, and the agent's synced tasks become unassigned
  (managers only) with comments and files kept. It skips a link a manager changed since the read. Nothing in the
  check confirms, relinks or changes an id or fingerprint; a paused link comes back only through Confirm AIRA Link.
  "AIRA link check: links paused" Error Log: counts per reason only. AIRA requests per hour: one full read, plus one
  more only when a confirmed id was missing (each read is one request per 100 employees).
- Limits on managers' checks (`aira_link`): each manager may run 20 Check in AIRA / Confirm actions per clock hour
  (`USER_ACTION_LIMIT`, refused before AIRA is asked), and all managers' checks together may send 300 AIRA requests
  per clock hour (`MANUAL_REQUEST_LIMIT`, counted before every request, half of AIRA's 600 per key, the rest left
  for the hourly job). A check that hits a limit is refused and stores nothing; the verification itself is
  unchanged (still a fresh complete read and the detail record).
- Hourly match (`aira_mapping.run_matching`, in the same hourly job, on the same read): reads AIRA's employee list
  completely with `include_inactive=true` (`hrms.get_employee_directory` keeps only `employee_id`, `email`,
  `is_active`; any page error, an error body or more than 50 pages → nothing changes) and only **suggests**: an active
  agent whose status is Not linked gets `aira_suggested_employee_id` and status Suggested when exactly one active AIRA
  employee has the user's email, ignoring case. It never writes `aira_employee_id` or any confirmation (the controller
  refuses that even with its flag), and never changes a Suggested, Confirmed or Paused link. An email shared by two
  active employees suggests nobody (ambiguous); an id already held by another agent is never suggested (conflict).
  The earlier missing-run counting and id swapping are gone with automatic linking.
- Empty list: an AIRA success with no usable employee changes nothing and returns `empty_list`; the hourly job logs
  "AIRA employee matching skipped: empty employee list".
- Review log (`report_review_counts`): `awaiting_confirmation` (Suggested agents), `confirmed_review` (Confirmed
  links whose id AIRA no longer lists as active with the user's email), `ambiguous`, `conflicts` and
  `unmatched_active` (active agents with no link and no AIRA employee for their email) are logged as one "AIRA
  employee matching: agents need review" Error Log, counts only, never emails, names or ids; the same counts once
  (DefaultValue `hd_aira_review_counts`), any change logs again. Counting changes no link. Pausing a link on such a
  change is Phase 3.
- Connection check (`aira_connection_check.check_aira`, run by hand with
  `bench --site <site> execute helpdesk.integrations.external.aira_connection_check.check_aira`): with
  `HRMS_API_BASE_URL` and `HRMS_API_KEY` set, sends exactly one `GET /api/external/employees/?page=1&page_size=1` (no
  retry, redirects not followed so the key never goes elsewhere) and returns only the HTTP status, AIRA's status word,
  the paging numbers and the field names. No value from the answer is returned, logged, cached or stored; network
  errors show only their type. Without both settings it sends nothing. Not whitelisted and not scheduled. Not yet run
  against AIRA (2026-12-23).
- Reassignment: when an agent's id, link status or active flag changes, `HDAgent.reassign_pbt_tasks` enqueues
  `pbt_task_sync.reassign_tasks` (after commit) for the old and new ids and the agent's user. Each synced task is saved
  again only if its expected assignee differs. Helpdesk tasks are never touched, including a Helpdesk task given an
  HRMS employee earlier: its assignee was chosen when it was assigned (Phase 4 decides whether that follows the link).
- Upgrade (patch `require_confirmed_aira_links`, post-model-sync, idempotent): every agent with an `aira_employee_id`
  but no Confirmed or Paused status (that is, every id set before, automatically or by hand) becomes Suggested with the
  old id as `aira_suggested_employee_id`, its `aira_employee_id` is cleared, and its synced tasks are re-checked
  (so they become unassigned). `aira_mapping_source` and `aira_mapped_on` are kept as history and the save is in the
  version history; no confirmation and no fingerprint is filled in, so a manager must confirm each one. Agents without
  an id end up Not linked. The old DefaultValue `hd_aira_missing_runs` is deleted. Confirmed and Paused links are never
  touched, so running it again changes nothing.

### Daily check for deleted tasks and renames

`reconcile_tasks` reads the complete project list (`GET /api/v1/projects/`), then for each project that still has open
synced tasks reads every page of `GET /api/v1/projects/{id}/tasks/` (all statuses).

- A synced task missing from that list is set to **Cancelled**, `pbt_removed_on` is set and the comment "Removed from
  Project Budgeting" is added; its comments, emails and files stay. Completed tasks that are still listed are untouched.
- A list is trusted only if every page was read, `count` was the same on every page and equals the rows received, and no
  task appeared twice (a task moving between pages while they are read is caught this way). Otherwise the project is
  skipped. An API error stops the run (and pauses the jobs); a request limit stops it. Neither cancels anything.
- A project is treated as deleted only if its task list answers 404 **and** it is missing from the complete project list;
  then all its synced tasks are cancelled. A 404 for a project still listed is skipped.
- The same pass upserts listed tasks that are missing here or newer in PBT (repairing anything the feed passed over) and
  takes the project name from the project list and the milestone name from the task rows, so renames arrive within a
  day. After PBT's next release renames also change `updated_at`, so the feed brings them within five minutes and this
  pass finds nothing to rename.
- Projects are checked in id order from where the last run stopped (`hd_pbt_reconcile_after`), so a request limit never
  starves the last projects. A cancelled task that PBT lists again (newer `updated_at`) is restored by the feed.

### Request budget, pauses and errors

- Hourly limit, for **every** PBT request from this site: `pbt.request` is the only path to PBT (feed, daily check, the
  task form's project list and the per-save project lookup), and it calls `pbt.reserve_request` before each HTTP attempt,
  retries included. That records the request in a Redis sorted set covering a **rolling** hour and refuses it beyond
  `HOURLY_LIMIT` = 1,100 (`JOB_HOURLY_LIMIT` = 900 while a scheduled job runs, via `pbt.as_scheduled_job`). Check and
  record are one Lua script, so concurrent workers and web requests cannot pass the limit together. A refused request is
  never sent: the job stops quietly (no pause, no log); a staff lookup gets "PBT request limit for this hour reached, try
  again in a few minutes".
- Per-run caps: 50 requests per feed run, 300 per daily check.
- Worst case in any 60 minutes: feed 12 runs × 50 = 600 (runs never overlap: one file lock for all PBT jobs; a run that
  finds the lock taken sends nothing) + daily check 300 = 900 = `JOB_HOURLY_LIMIT`, so the jobs fit exactly. Staff get at
  least 1,100 − 900 = 200 and at most 1,100 when the jobs are idle. Total ≤ 1,100 < PBT's 1,200 in every rolling hour,
  and therefore in every clock hour too. Normal running: one request per feed run (12 an hour). AIRA requests are another
  server and are not counted here: AIRA allows 600 an hour per key; the hourly match uses one request per 100
  employees (at most 50), and staff task-form lookups a few more.
- Assumptions: this Helpdesk site is the only caller of PBT's Helpdesk endpoints from its IP (PBT counts per IP; other
  systems use other endpoints with separate limits, as PBT confirmed); the Redis cache is not flushed (a flush forgets the
  last hour's requests, so for that hour the guarantee is not kept).
- 401/403: jobs paused for an hour, one Error Log entry, no retry in between. 429: one retry in the same request when PBT
  asks for at most 5 seconds; otherwise paused for `data.retry_after_seconds` (1 minute to 1 hour, 10 minutes if absent).
  400, 5xx, timeouts and no answer: paused 5, 10, 20, 40 minutes, then hourly, reset by the next success. Pause and
  failure count live in Redis; `bench --site <site> execute helpdesk.integrations.external.pbt_task_sync.resume` clears a
  pause (for example after replacing a key). The cursor never moves on an error.
- Logs carry the safe message and the HTTP status only: never the URL, the key or PBT's response body. One task that
  fails is rolled back to a savepoint, logged ("PBT task sync: task N skipped") and skipped; the daily check retries it.

### Read-only and protection

- `HDTask.protect_pbt_task` refuses any save of a task that has, or had, a `pbt_task_id` unless the sync sets
  `flags.from_pbt_sync`: the task APIs, bulk assign, bulk status, `frappe.client`, data import and the desk form cannot
  change it, and nobody can create or convert a PBT task. `HDTask.protect_pbt_task_deletion` refuses deleting one (it
  would only come back at PBT's next change; a deleted PBT task is cancelled by the daily check instead).
- `get_task` answers `permissions.write` and `permissions.delete` false, `permissions.attach` true, `allowed_statuses`
  empty and `source_url` = the task's page in PBT. The task page shows "This task comes from Project Budgeting and can
  only be changed there." with an "Open in Project Budgeting" link, or "This task was deleted in Project Budgeting, so it
  was cancelled here." Comments go through `add_comment` (read access); files need write access on the record.
- Skipped for synced tasks: the per-save PBT project and HRMS employee lookups, the date order check, the status
  transition table, the creator as default assignee, every notification and the daily overdue reminder.

## Migration note

The new external-reference fields need `bench migrate` (adds seven nullable `varchar` columns and two indexes to
`tabHD Task`; no data is rewritten).


The Project Budgeting sync adds nullable columns only: on `tabHD Task` the PBT fields (unique index on `pbt_task_id`,
index on `pbt_updated_at`), `pbt_removed_on` and a longer `subject` (varchar 140 → 255); on `tabHD Agent`
`aira_employee_id` (unique), `aira_mapping_source` and `aira_mapped_on`, and since 2026-12-23 `aira_link_status` (default
Not linked), `aira_suggested_employee_id`, `aira_pause_reason`, `aira_confirmed_by`, `aira_confirmed_on`,
`aira_email_fingerprint` and `aira_record_id`, with the patch `require_confirmed_aira_links` that turns earlier ids into
suggestions (see above). Rolling back the code leaves these columns
harmless, but synced tasks would then become editable: cancel or delete them (`source = "Project Budgeting"`) first, or
restore the database backup taken before migrating.

The status `Open` was renamed `Planned`; patch `rename_task_open_status_to_planned` updates existing tasks so they stay
saveable.

## Running the tests

Tests need a throwaway site, never the live one:

```bash
bench --site <test-site> run-tests --module helpdesk.api.test_task
```

The bench needs Frappe's dev dependencies (`bench setup requirements --dev`, as `deploy/bootstrap/bootstrap.sh` and CI
do): Frappe's `freeze_time` imports `freezegun` (`[tool.bench.dev-dependencies]` in Frappe's `pyproject.toml`), which
the production image does not contain. In a container from the production image, `env/bin/pip install "freezegun~=1.5.5"`
is enough.

The module also asserts ticket independence: no `ticket`, `customer` or `reference_ticket` field exists, a task
lifecycle leaves tickets unchanged, and creating a ticket creates no tasks.

## Build and deploy

The local frontend cannot resolve `@framework/ui` outside a bench, so build in Docker:

```bash
docker/nxerp/build-local-image.sh <image-tag>   # base image + working-tree changes, frontend rebuilt
```

Then point `IMAGE` in `docker/nxerp/.env` at the tag, `docker compose -p nxerp-helpdesk --env-file .env up -d`, and run
`bench --site <site> migrate` (only needed when the DocTypes are not yet on the site) followed by `clear-cache`.

### Reply and Comment on the task page

Under the Activity area a bar with two toggle buttons, **Reply** and **Comment**, opens their composer; clicking the active one collapses
it (see "Composer bar" below for the open, close and draft rules). **Comment** is unchanged (`add_comment`, @mentions from `get_mentionable_users`). **Reply** (`TaskReplyComposer.vue`)
shows removable "To" chips prefilled from `reply_recipients` (the assignee's user email or the freelancer's email, plus the
reviewer's), Cc / Bcc toggles, the same toolbar as the task comment composer, **Discard** (clears the text and puts the
recipients back) and **Send (Ctrl+Enter)**. It calls `reply_via_email`; on any error, including a site with no outgoing
Email Account, the message is shown and the text stays in the editor. Sent replies show in the Activity timeline and on the
Emails tab. Reply is disabled for users without write access to the task. Attachments are hidden in this composer: a file
would have to be linked to the task and to the email at send time, which is not built yet. The composer reuses
`EmailMultiSelect` and the editor config from the ticket page unchanged; no ticket file is involved.

### Frontend build check

`npm run build` in `hd-frontend` cannot run on a host checkout: `package.json` links `@framework/ui` to `../../frappe/ui`,
which exists only inside a bench (error: `Cannot find package '@framework/ui'`). Do not symlink or copy `frappe/ui` to work
around it. The official check runs the same step `bench build` runs for this app (`cd hd-frontend && yarn build`), in a
throwaway container from the image, so the running backend and the site volumes are untouched (a build against the live
container writes into its `public/desk/`):

```
cd deploy/docker/compose/nxerp-develop
docker compose run --rm --no-deps -T backend bash -c 'cd apps/helpdesk/hd-frontend && yarn build'
```

It must end with `✓ built in …` and exit 0. It checks the image's current contents, so rebuild the image first
(`deploy/docker/build.sh`) to check working-tree changes; the image build itself also runs this step.

### Empty To on Reply

Send stays enabled while the body has text. With no recipient in To, **Send** and Ctrl+Enter show "Add at least one recipient in
To" inline, send nothing and keep the text; the message clears once a recipient is added. The server enforces the same rule
(`reply_via_email` throws "Add at least one recipient in To").

### Local email testing (Mailpit)

**Dev only. Never use Mailpit on staging or production.** The local develop stack (`deploy/docker/compose/nxerp-develop`) has a
`mailpit` service (`axllent/mailpit`, pinned version) that accepts SMTP on `mailpit:1025` inside the Compose network (not
published) and stores the messages instead of delivering them. Its web UI is `http://localhost:8025` (bound to `127.0.0.1`);
the JSON API is `http://localhost:8025/api/v1/messages`.

To make Reply send locally on a site:

1. Start it: `docker compose up -d mailpit`.
2. Create an outgoing **Email Account** in Desk (or through the API) with Email Address `noreply@nxerp.localhost`, Enable Outgoing
   and Default Outgoing on, SMTP Server `mailpit`, port `1025`, TLS and SSL off, SMTP authentication off (`no_smtp_authentication`),
   Enable Incoming off. Saving runs a live connection test.
3. The scheduler must be enabled for the site (`bench --site <site> scheduler status`; `enable-scheduler` if disabled) and the
   `scheduler` and queue worker services running. After enabling the scheduler, restart the `scheduler` service
   (`docker compose restart scheduler`): a scheduler started while the site was disabled kept skipping it.

A reply is stored as a `Communication`, queued as an Email Queue row, and flushed by the scheduler within about a minute
(status Not Sent, then Sent). Verified on the dev stack: a reply on a task appeared in Mailpit and on the task's Emails tab data,
and a password-reset email for a test user landed there too. This Email Account exists only in that site's database; staging and
production configure their own real outgoing account.

### Task page sidebar (ticket-style)

`TaskSidebar.vue` follows the ticket detail sidebar's format (layout, spacing, type, hover and collapse); the field set is
unchanged. No ticket file is edited: the shared `Section` and `FieldLabel` components and `TicketPriority` are imported as
they are, and everything else lives under `src/pages/tasks/`.

- **Header**: avatar and full name of the creator, `#TASK-xxxx · created <date>` (click copies the id), then two timing rows.
  **Start date**: Not set, Starts in Nd, Starts today, Started <date>. **Due date**: Not set, Due in Nd, Due today (warning
  colour), Overdue by Nd (danger colour); a Completed or Cancelled task shows its plain date. The info icon shows the exact
  date. Clicking a value opens a date picker. "Today" is the server's (`get_task.today`, the site's time zone), not the browser's.
- **Overview** (collapsible): Status, Assignee, Reviewer, Priority, Project, Milestone, each an inline dropdown with a hover
  chevron and a "Set <field>..." placeholder.
  - Status offers only `allowed_statuses`. Blocked and "return from review" open the existing reason dialog on the page, which
    calls `update_status`. The assignee cannot approve their own task (also hidden from managers who are the assignee).
  - Assignee shows avatar, name and a small Employee / Freelancer hint; its dropdown groups Employee (HRMS) and Freelancer
    and saves through `assign_task`. HRMS is asked only when the list opens; if it is down the server's message ("HRMS is
    unavailable") shows inline and freelancers can still be chosen.
  - Reviewer lists the active Agents (`get_task_form_options.employees`). Project lists PBT projects (`pbt:<id>`) and local
    projects, the same sources as the New task dialog. Milestone lists the milestones of the task's local project; a project
    change always empties the milestone in the same save.
  - Priority, Reviewer, Project, Milestone and the dates save through `update_task_fields`.
- **Checklist** (collapsible): `<done> of <total> · <percent>%`, a thin progress bar, checkboxes and an inline add field
  (`update_checklist`; the percentage is the server's).
- **Attachments** (collapsible): a "+" button uploads to the task as before; each file is a chip with a remove button, which
  deletes the File record through Frappe's standard delete after a confirmation (allowed only with write access to the task).
- The collapsed or open state of the three sections is remembered in this browser (`taskSidebarSections`).

The UI only hides options. `HDTask.validate` and the endpoints decide: a stale page, a direct API call or a hand-edited request
gets the same refusal. `test_allowed_statuses_match_what_the_server_accepts` tries every status change for the assignee,
reviewer and a manager and checks that a status is offered exactly when the server accepts it.

### Composer bar (Reply / Comment)

Laid out like the Ticket page's bar (`CommunicationArea`), but task-side only (`TaskActivityComposer.vue`).

- **Closed on load**: opening a task never opens a composer, even when a saved draft exists. Only the bar shows: **Reply** and
  **Comment** on the left with the ticket's icons, and **Cancel** (x icon) at the right end while a composer is open.
- **Reply** / **Comment** open their composer; clicking the open one again closes it. Each composer is created the first time it
  is opened and then only hidden, so switching between them keeps the unsent text and the Reply recipients.
- **Cancel** and **Esc** hide the composer and **keep** the text (the per-task draft in this browser, `taskReply:<task>` and
  `taskActivityComment:<task>`). **Discard** keeps its meaning: it clears the text (and puts the Reply recipients back) and leaves
  the composer open.
- A button shows a small dot while its composer holds an unsent draft, even before it has been opened.
- A successful Send or Comment clears that draft and closes the composer. A failed one keeps the text and shows the error inline
  ("Add at least one recipient in To", "No outgoing email account is configured", ...).

### Gmail-style timestamps (agent ticket page and task page)

Agent ticket and task pages use Gmail-style timestamps (`src/utils/gmailDate.ts`, drawn by `src/components/GmailDate.vue`);
the customer portal keeps relative times ("3 days ago"). Every time on the **Activity**, **Emails** and **Comments** tabs of the
task page and of the agent ticket page uses it, for example
`Wed, Nov 11, 6:30 AM (1 day ago)`. The year is added when it is not the current one: `Mon, Nov 11, 2024, 6:30 AM (2 years ago)`.
Everything else keeps its own format: ticket list columns, the SLA rows, notifications, the Analytics tab and the customer portal.

**How the agent ticket page gets it.** Its email, log and history rows are drawn by the framework's
`ActivityTimeline/TimeAgo.vue` (upstream Frappe code, not edited here), so `hd-frontend/vite.config.js` has a small resolver
(`agentTimelineDates`) that points imports of that one file, made from inside `components/ActivityTimeline/`, at
`components/ticket-agent/timeline/TimelineTimeAgo.vue`, which wraps `GmailDate`. Comment cards (`TimelineCommentRow.vue`)
use the same wrapper directly. Only the agent timeline imports the framework timeline; the portal's conversation
(`TicketConversation` / `TicketCommunication`) does not, so its output is unchanged. The wrapper truncates the longer text with
its tooltip instead of pushing the reply and more icons out of the row.

- **Relative part**: just now (under a minute, and any timestamp slightly ahead of the browser's clock), N minute(s), N hour(s),
  N day(s) (up to 29), N month(s) (at least 1, up to 11), N year(s) ago; singular for 1.
- **Hover**: the full date and time with the zone and offset, e.g. `Wednesday, November 11, 2026, 1:30:12 AM · America/New_York (UTC-05:00)`.
- **Time zone**: server timestamps are naive strings in the system time zone (`window.timezone.system`). They are shown in the logged-in
  user's Frappe time zone (`window.timezone.user`), falling back to the system zone, never the browser's (the browser zone is only a
  last resort when the app has no zone information at all). "Now", the current-year test and the relative part use the same zone.
- **Refresh**: the relative part updates once a minute without a reload, from one shared timer that runs only while a date is on screen.

The frontend has no test runner, so the cases are documented here. They were run on 2026-11-12 by bundling `src/utils/gmailDate.ts` with
esbuild inside the image and stubbing only `@/translation` and the dayjs plugin setup (23 cases, all passed):

| Case | Stored (system zone) | Zones (system → user) | Now | Result |
| --- | --- | --- | --- | --- |
| same year | 2026-11-11 06:30 | UTC → UTC | 2026-11-12 06:30 | `Wed, Nov 11, 6:30 AM (1 day ago)` |
| other year | 2024-11-11 06:30 | UTC → UTC | 2026-11-12 06:30 | `Mon, Nov 11, 2024, 6:30 AM (2 years ago)` |
| afternoon | 2026-11-12 15:05 | UTC → UTC | 15:06 | `Thu, Nov 12, 3:05 PM (1 minute ago)` |
| 1 vs many | 1 / 2 / 59 min, 1 / 5 h, 1 / 3 / 29 d, 1 / 11 months, 1 / 2 years | UTC | | `1 minute ago`, `2 minutes ago`, ..., `1 year ago`, `2 years ago` |
| 30 days | 2026-10-13 09:00 | UTC | 2026-11-12 10:00 | `1 month ago` (never "0 months") |
| just now | 30 s old, or 5 min ahead | UTC | | `just now` |
| zone shift | 2026-11-11 12:00 | Asia/Kolkata → America/New_York | 2026-11-12 06:30 UTC | `Wed, Nov 11, 1:30 AM (1 day ago)` |
| shift across midnight | 2026-11-11 02:00 | Asia/Kolkata → America/New_York | 2026-11-12 06:30 UTC | `Tue, Nov 10, 3:30 PM (1 day ago)` |
| no user zone | 2026-11-11 12:00 | Asia/Kolkata → (none) | 2026-11-12 12:00 IST | `Wed, Nov 11, 12:00 PM (1 day ago)` |
| year boundary | 2025-12-31 23:30 | UTC → Asia/Kolkata | 2026-01-02 00:00 UTC | `Thu, Jan 1, 5:00 AM (1 day ago)` (no year: it is 2026 there) |
