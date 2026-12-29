"""Copy Project Budgeting (PBT) tasks into HD Task, one way. PBT owns these tasks: here they are read-only
(HDTask.protect_pbt_task) and are changed only by this module.

Nothing runs unless the site setting `PBT_TASK_SYNC` is 1. Three jobs share one file lock:
- `sync_tasks` (every 5 minutes) reads the change feed `GET /tasks/?updated_since=` from a stored cursor;
- `reconcile_tasks` (daily) re-reads each project's full task list: tasks no longer listed are cancelled,
  tasks the feed missed are repaired and renamed projects or milestones get their new names;
- `reassign_tasks` (after an HD Agent's AIRA Employee ID or active flag changes) re-derives `assigned_to`, which for a
  synced task is always empty: administrators manage them.
"""

import json
import time
from datetime import datetime, timezone
from urllib.parse import quote

import frappe
from frappe.utils import escape_html, get_datetime, now_datetime
from frappe.utils.file_lock import LockTimeoutError
from frappe.utils.synchronization import filelock

from helpdesk.integrations.external import pbt
from helpdesk.integrations.external.client import ExternalAPIError, get_setting

ENABLED_SETTING = "PBT_TASK_SYNC"
LOCK_NAME = "hd_pbt_task_sync"
CURSOR_KEY = "hd_pbt_task_cursor"
RECONCILE_POINTER_KEY = "hd_pbt_reconcile_after"
PAUSE_KEY = "hd_pbt_sync_paused"
FAILURES_KEY = "hd_pbt_sync_failures"

# Per-run caps. The hourly limit for all PBT requests from this site (jobs and staff lookups) is enforced in
# pbt.reserve_request; see the spec for the worst-case calculation.
MAX_REQUESTS = 50
RECONCILE_MAX_REQUESTS = 300
AUTH_PAUSE = 3600
RATE_LIMIT_PAUSE = 600
MAX_BACKOFF = 3600
FIRST_BACKOFF = 300

STATUS_MAP = {
    "planned": "Planned",
    "in_progress": "In Progress",
    "completed": "Completed",
    "needs_attention": "Blocked",
}
NEEDS_ATTENTION_REASON = "Needs attention in Project Budgeting"
REMOVED_REASON = "Removed from Project Budgeting"
SUBJECT_LENGTH = 255
WEB_TASK_PATH = "/task-management?taskId={task_id}"


def is_enabled() -> bool:
    return get_setting(ENABLED_SETTING) in ("1", "true", "True")


# --- scheduler entry points ------------------------------------------------------------------------


def sync_tasks():
    """Every five minutes. A run that finds another job holding the lock does nothing."""
    run_locked(run_sync)


def reconcile_tasks():
    """Daily."""
    run_locked(run_reconciliation)


def run_locked(job):
    if not is_enabled() or is_paused():
        return
    try:
        with filelock(LOCK_NAME, timeout=1):
            job()
    except LockTimeoutError:
        return


# --- change feed -----------------------------------------------------------------------------------


def run_sync() -> dict:
    with pbt.as_scheduled_job():
        return read_feed()


def read_feed() -> dict:
    """Read the change feed from the stored cursor and upsert every task. Returns counts.

    `updated_since` is inclusive and the feed is ordered by (updated_at, task_id). After a page the next request
    starts at page 1 from the newest `updated_at` seen; only when a whole page shares the cursor's timestamp does
    it ask for the next page of the same query. The cursor is saved after every page, so a long run of equal
    timestamps continues where the last run stopped. A task seen twice is skipped by its id."""
    stats = {"created": 0, "updated": 0, "unchanged": 0, "failed": 0, "requests": 0, "stopped": None}
    budget = RequestBudget(MAX_REQUESTS)
    cursor = load_cursor()
    seen = set()
    while True:
        if not budget.take():
            stats["stopped"] = "request limit"
            break
        try:
            result = pbt.get_tasks_page(updated_since=cursor["since"], page=cursor["page"])
        except pbt.RequestLimitReached:
            stats["stopped"] = "request limit"
            break
        except ExternalAPIError as e:
            # The cursor is left where it was, so nothing is skipped.
            handle_api_error(e, "PBT task sync")
            stats["stopped"] = "api error"
            break
        finally:
            stats["requests"] = budget.used
        record_success()

        for task in result["results"]:
            key = (task["task_id"], task["updated_at"])
            stats[upsert_task(task) if key not in seen else "unchanged"] += 1
            seen.add(key)
        cursor, done = next_cursor(cursor, result)
        save_cursor(cursor)
        commit()
        if done:
            break
    return stats


def next_cursor(cursor: dict, result: dict) -> tuple[dict, bool]:
    """The cursor after one page of `updated_since=cursor.since&page=cursor.page`, and whether the feed is done.

    Mixed timestamps on the page: start again at page 1 from the newest one. One timestamp T on the whole page:
    every task in the result is at or after T (the feed is ordered), so page n+1 from T is the same as page n+1
    of this query; on the last page the same page is read again next time, so later tasks at T are not missed."""
    rows = result["results"]
    last_page = result["page"] >= result["total_pages"]
    stamps = [(parse_timestamp(t["updated_at"]), t["updated_at"]) for t in rows if parse_timestamp(t["updated_at"])]
    if not stamps:
        return {"since": cursor["since"], "page": 1 if not rows else cursor["page"] + (not last_page)}, last_page or not rows
    newest, newest_raw = max(stamps, key=lambda s: s[0])
    if min(s[0] for s in stamps) < newest:
        return {"since": newest_raw, "page": 1}, last_page
    same_query = bool(cursor["since"]) and parse_timestamp(cursor["since"]) == newest
    if last_page:
        return {"since": newest_raw, "page": cursor["page"] if same_query else 1}, True
    return {"since": newest_raw, "page": cursor["page"] + 1}, False


def load_cursor() -> dict:
    """The stored cursor, else the newest `pbt_updated_at` stored (whole seconds, so inclusive reading
    re-reads rather than skips), else None: the first run loads everything."""
    raw = read_state(CURSOR_KEY)
    try:
        cursor = json.loads(raw) if raw else None
    except ValueError:
        cursor = None
    if isinstance(cursor, dict) and isinstance(cursor.get("page"), int) and cursor["page"] >= 1:
        return {"since": cursor.get("since"), "page": cursor["page"]}
    return {"since": last_checkpoint(), "page": 1}


def save_cursor(cursor: dict) -> None:
    write_state(CURSOR_KEY, json.dumps(cursor))


def read_state(key: str) -> str | None:
    return frappe.db.get_value("DefaultValue", {"parent": "__default", "defkey": key}, "defvalue")


def write_state(key: str, value: str) -> None:
    """Keep a value of these jobs in DefaultValue. Not through frappe.db.set_default: that clears the whole site
    cache on every call (and with it the pause and the hourly request count)."""
    name = frappe.db.get_value("DefaultValue", {"parent": "__default", "defkey": key})
    if name:
        frappe.db.set_value("DefaultValue", name, "defvalue", value, update_modified=False)
        return
    frappe.get_doc(
        {
            "doctype": "DefaultValue",
            "parent": "__default",
            "parenttype": "__default",
            "parentfield": "system_defaults",
            "defkey": key,
            "defvalue": value,
        }
    ).insert(ignore_permissions=True)


def last_checkpoint() -> str | None:
    newest = frappe.get_all(
        "HD Task",
        filters={"pbt_task_id": ["is", "set"], "pbt_updated_at": ["is", "set"]},
        fields=["pbt_updated_at"],
        order_by="pbt_updated_at desc",
        limit=1,
        pluck="pbt_updated_at",
    )
    return get_datetime(newest[0]).strftime("%Y-%m-%dT%H:%M:%SZ") if newest else None


# --- one task --------------------------------------------------------------------------------------


def upsert_task(task: dict, refresh_names: dict | None = None) -> str:
    """Create or update the HD Task for one PBT task: "created", "updated", "unchanged" or "failed".
    `refresh_names` ({"project_name", "milestone_name"}) also updates names a rename did not stamp with a new
    `updated_at`. A row without every documented field, or without `updated_at` for a stored task, never overwrites
    the stored task (it can only refresh names). One bad task is logged and skipped; it never stops the rest."""
    frappe.db.savepoint("hd_pbt_task_sync")
    try:
        name = frappe.db.get_value("HD Task", {"pbt_task_id": task["task_id"]})
        doc = frappe.get_doc("HD Task", name) if name else frappe.new_doc("HD Task")
        updated_at = parse_timestamp(task["updated_at"])
        if not name and not task.get("complete", True):
            return "unchanged"
        changed = task.get("complete", True) and (
            not name or bool(updated_at and not (doc.pbt_updated_at and get_datetime(doc.pbt_updated_at) >= updated_at))
        )
        if changed:
            apply_task(doc, task, updated_at)
        if refresh_names and apply_names(doc, refresh_names):
            changed = True
        if not changed:
            return "unchanged"

        save_synced(doc)
        return "updated" if name else "created"
    except Exception:
        frappe.db.rollback(save_point="hd_pbt_task_sync")
        frappe.log_error(title=f"PBT task sync: task {task.get('task_id')} skipped")
        return "failed"


def apply_task(doc, task: dict, updated_at: datetime | None) -> None:
    """Set every synced field from the PBT task. Nothing is saved here."""
    status = STATUS_MAP.get(task["status"], doc.status or "Planned")
    doc.update(
        {
            "pbt_task_id": task["task_id"],
            "subject": task["title"][:SUBJECT_LENGTH],
            "description": plain_text_to_html(task["description"]),
            "status": status,
            "blocked_reason": NEEDS_ATTENTION_REASON if status == "Blocked" else None,
            "pbt_task_status": task["status"],
            "pbt_removed_on": None,
            "project": None,
            "milestone": None,
            "pbt_project_id": task["project_id"],
            "pbt_project_name": task["project_name"],
            "pbt_milestone_id": task["milestone_id"],
            "pbt_milestone_name": task["milestone_name"],
            "start_date": task["start_date"],
            "due_date": task["end_date"],
            "pbt_allocated_hours": to_float(task["allocated_hours"]),
            "pbt_consumed_hours": to_float(task["consumed_hours"]),
            "pbt_updated_at": updated_at,
        }
    )
    apply_assignee(doc, task["assignee"])


def apply_names(doc, names: dict) -> bool:
    """Take newer project and milestone names; True when one changed."""
    changed = False
    for field, key in (("pbt_project_name", "project_name"), ("pbt_milestone_name", "milestone_name")):
        if names.get(key) and doc.get(field) != names[key]:
            doc.set(field, names[key])
            changed = True
    return changed


def apply_assignee(doc, assignee: dict | None) -> None:
    """Record PBT's assignee. HDTask.set_default_assignee turns it into `assigned_to`: the active agent whose AIRA
    Employee ID matches, or nobody (then only managers see the task); a freelancer is never a Help Desk user."""
    is_employee = bool(assignee) and assignee["resource_type"] == "employee"
    doc.update(
        {
            "assignee_type": "Freelancer" if assignee and not is_employee else "Employee",
            "freelancer": None,
            "pbt_assignee_type": assignee and assignee["resource_type"],
            "pbt_assignee_code": assignee and assignee["resource_code"],
            "pbt_assignee_name": assignee and assignee["resource_name"],
            "hrms_employee_id": assignee["resource_code"] if is_employee else None,
            "hrms_employee_name": assignee["resource_name"] if is_employee else None,
        }
    )


def save_synced(doc) -> None:
    doc.flags.from_pbt_sync = True
    doc.flags.ignore_permissions = True
    doc.save()


# --- daily reconciliation --------------------------------------------------------------------------


def run_reconciliation() -> dict:
    with pbt.as_scheduled_job():
        return reconcile_all()


def reconcile_all() -> dict:
    """Compare each project's full PBT task list with the synced tasks of that project.

    A task is cancelled ("Removed from Project Budgeting") only when it is absent from a list that was read
    completely and consistently; a project only when PBT answers 404 for it and it is also missing from the
    complete project list. Anything less (an error, a missing page, a count that does not add up) changes nothing.
    Projects are checked in id order from where the last run stopped, so a request limit never starves the end."""
    stats = {"projects": 0, "cancelled": 0, "repaired": 0, "skipped": 0, "requests": 0, "stopped": None}
    budget = RequestBudget(RECONCILE_MAX_REQUESTS)
    try:
        projects, projects_complete = read_project_list(budget)
    except pbt.RequestLimitReached:
        projects, projects_complete = [], False
    except ExternalAPIError as e:
        handle_api_error(e, "PBT task reconciliation")
        stats.update(requests=budget.used, stopped="api error")
        return stats
    record_success()

    names = {p["project_id"]: p["project_name"] for p in projects}
    for project_id in projects_to_check():
        outcome = reconcile_project(project_id, names, projects_complete, budget, stats)
        stats["requests"] = budget.used
        if outcome in ("request limit", "api error"):
            stats["stopped"] = outcome
            break
        write_state(RECONCILE_POINTER_KEY, project_id)
        commit()
    else:
        write_state(RECONCILE_POINTER_KEY, "")
    stats["requests"] = budget.used
    commit()
    return stats


def read_project_list(budget) -> tuple[list[dict], bool]:
    """All PBT projects, and whether every page was read (needed before treating a 404 as a deleted project)."""
    projects, page = [], 1
    while True:
        if not budget.take():
            return projects, False
        result = pbt.get_projects_page(page=page)
        projects += result["results"]
        if page >= result["total_pages"]:
            return projects, True
        page += 1


def projects_to_check() -> list[str]:
    """Projects that have synced tasks still open here, starting after the one the last run stopped at."""
    ids = sorted(
        set(
            frappe.get_all(
                "HD Task",
                filters={"pbt_task_id": ["is", "set"], "pbt_project_id": ["is", "set"], "pbt_removed_on": ["is", "not set"]},
                pluck="pbt_project_id",
            )
        )
    )
    after = read_state(RECONCILE_POINTER_KEY)
    if after:
        ids = [i for i in ids if i > after] + [i for i in ids if i <= after]
    return ids


def reconcile_project(project_id: str, names: dict, projects_complete: bool, budget, stats: dict) -> str:
    stats["projects"] += 1
    try:
        rows = read_project_tasks(project_id, budget)
    except pbt.RequestLimitReached:
        return "request limit"
    except ExternalAPIError as e:
        if e.status == 404 and projects_complete and project_id not in names:
            stats["cancelled"] += cancel_removed(project_id, keep=set())
            return "done"
        if e.status == 404:
            stats["skipped"] += 1
            return "done"
        handle_api_error(e, "PBT task reconciliation")
        return "api error"
    if rows is None:
        return "request limit"
    if rows is False:
        stats["skipped"] += 1
        return "done"

    record_success()
    for task in rows:
        refresh = {"project_name": names.get(project_id) or task["project_name"], "milestone_name": task["milestone_name"]}
        if upsert_task(task, refresh_names=refresh) in ("created", "updated"):
            stats["repaired"] += 1
    stats["cancelled"] += cancel_removed(project_id, keep={t["task_id"] for t in rows})
    return "done"


def read_project_tasks(project_id: str, budget):
    """Every task of the project; None when the request limit stopped the read; False when the pages were not
    consistent (the total changed, or a task moved between pages while they were read)."""
    rows, raw_rows, counts, page = [], 0, set(), 1
    while True:
        if not budget.take():
            return None
        result = pbt.get_project_tasks_page(project_id, page=page)
        rows += result["results"]
        raw_rows += result["raw_count"]
        counts.add(result["count"])
        if page >= result["total_pages"]:
            break
        page += 1
    unique = {t["task_id"] for t in rows}
    total = next(iter(counts)) if len(counts) == 1 else None
    if total is None or not isinstance(total, int) or raw_rows != total or len(unique) != len(rows):
        return False
    return rows


def cancel_removed(project_id: str, keep: set) -> int:
    """Cancel this project's synced tasks that PBT no longer lists. Comments and files stay."""
    names = frappe.get_all(
        "HD Task",
        filters={"pbt_project_id": project_id, "pbt_task_id": ["is", "set"], "pbt_removed_on": ["is", "not set"]},
        fields=["name", "pbt_task_id"],
    )
    cancelled = 0
    for row in names:
        if row.pbt_task_id in keep:
            continue
        doc = frappe.get_doc("HD Task", row.name)
        doc.status = "Cancelled"
        doc.blocked_reason = None
        doc.pbt_removed_on = now_datetime()
        doc.flags.status_reason = REMOVED_REASON
        save_synced(doc)
        cancelled += 1
    return cancelled


# --- reassignment after an agent's mapping changes -------------------------------------------------


def reassign_tasks(employee_ids: list[str] | None = None, user: str | None = None) -> int:
    """Re-derive `assigned_to` for synced tasks of these AIRA employee ids or currently assigned to `user`.
    Called after an HD Agent's AIRA Employee ID or active flag changes. Helpdesk tasks are never touched."""
    or_filters = []
    employee_ids = [e for e in employee_ids or [] if e]
    if employee_ids:
        or_filters.append(["pbt_assignee_code", "in", employee_ids])
    if user:
        or_filters.append(["assigned_to", "=", user])
    if not or_filters:
        return 0
    names = frappe.get_all(
        "HD Task", filters={"pbt_task_id": ["is", "set"]}, or_filters=or_filters, pluck="name"
    )
    changed = 0
    for name in names:
        doc = frappe.get_doc("HD Task", name)
        expected = expected_assignee(doc)
        if doc.assigned_to != expected:
            save_synced(doc)  # HDTask.set_default_assignee sets `assigned_to` from the mapping
            changed += 1
    return changed


def expected_assignee(doc) -> str | None:
    """A synced task is never given to an agent: administrators manage it (HDTask.set_default_assignee)."""
    return None


# --- request budget, pauses and errors -------------------------------------------------------------


class RequestBudget:
    """At most `limit` requests for one run (the hourly limit is pbt.reserve_request's)."""

    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0

    def take(self) -> bool:
        if self.used >= self.limit:
            return False
        self.used += 1
        return True


def is_paused() -> bool:
    return bool(frappe.cache.get_value(PAUSE_KEY))


def pause(seconds: int) -> None:
    frappe.cache.set_value(PAUSE_KEY, int(time.time()) + seconds, expires_in_sec=seconds)


def resume():
    """Clear a pause by hand, for example after replacing a rejected API key:
    `bench --site <site> execute helpdesk.integrations.external.pbt_task_sync.resume`."""
    frappe.cache.delete_value([PAUSE_KEY, FAILURES_KEY])


def record_success() -> None:
    frappe.cache.delete_value(FAILURES_KEY)


def handle_api_error(error: ExternalAPIError, title: str) -> None:
    """Pause the jobs instead of repeating a failing call every five minutes, and log it once per pause.
    401/403: one hour (a key does not fix itself). 429: PBT's `retry_after_seconds`. Anything else (400, 5xx,
    no answer): 5, 10, 20, 40 minutes, then hourly. The message never contains the URL, the key or the body."""
    if error.status in (401, 403):
        seconds = AUTH_PAUSE
    elif error.status == 429:
        seconds = min(max(int(error.retry_after or RATE_LIMIT_PAUSE), 60), MAX_BACKOFF)
    else:
        failures = int(frappe.cache.get_value(FAILURES_KEY) or 0) + 1
        frappe.cache.set_value(FAILURES_KEY, failures, expires_in_sec=2 * MAX_BACKOFF)
        seconds = min(FIRST_BACKOFF * 2 ** (failures - 1), MAX_BACKOFF)
    pause(seconds)
    frappe.log_error(
        title=f"{title} failed",
        message=f"{error.message} (HTTP {error.status or 'no answer'}). Paused for {seconds // 60} minutes.",
    )


def commit() -> None:
    if not frappe.in_test:
        frappe.db.commit()


# --- values ----------------------------------------------------------------------------------------


def web_url(task_id: str | None) -> str | None:
    """The task's page in Project Budgeting: `PBT_WEB_URL` (else the API base URL) + /task-management?taskId=."""
    base = (get_setting("PBT_WEB_URL") or get_setting(pbt.BASE_URL)).rstrip("/")
    if not task_id or not base.startswith(("https://", "http://")):
        return None
    return base + WEB_TASK_PATH.format(task_id=quote(str(task_id), safe=""))


def parse_timestamp(value) -> datetime | None:
    """PBT's ISO 8601 time as a naive UTC datetime (how pbt_updated_at is stored), or None."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def plain_text_to_html(value: str | None) -> str | None:
    """PBT sends plain text exactly as typed; the description field holds HTML."""
    return escape_html(value).replace("\n", "<br>") if value else None


def to_float(value) -> float | None:
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None
