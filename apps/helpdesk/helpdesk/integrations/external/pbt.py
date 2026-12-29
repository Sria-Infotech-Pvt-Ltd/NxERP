"""Project Budgeting Tool (PBT) client. Read-only; projects are never copied into HD Task Project.

Response envelope (from the integration contract, not yet checked against the live server):
    {"status": "success", "message": "...", "data": {"count", "page", "page_size", "total_pages", "results": []}}
"""

import time
import uuid
from contextlib import contextmanager

import frappe
from frappe import _

from helpdesk.integrations.external.client import ExternalAPIError, get_json

SERVICE = "PBT"
BASE_URL = "PBT_API_BASE_URL"
API_KEY = "PBT_API_KEY"
PROJECTS_PATH = "/api/v1/projects/"
TASKS_PATH = "/api/v1/tasks/"
PROJECT_TASKS_PATH = "/api/v1/projects/{project_id}/tasks/"
TASK_STATUSES = ("planned", "in_progress", "completed", "needs_attention")
ASSIGNEE_TYPES = ("employee", "freelancer")
# The task fields of the handoff document. A row that lacks any of them may be used to detect deletions and to
# refresh names, never to overwrite a stored task.
TASK_FIELDS = (
    "task_id",
    "title",
    "description",
    "status",
    "project_id",
    "project_name",
    "milestone_id",
    "milestone_name",
    "assignee",
    "start_date",
    "end_date",
    "allocated_hours",
    "consumed_hours",
    "updated_at",
)
PAGE_SIZE = 100
# Guards against an upstream that never stops reporting more pages.
MAX_PAGES = 50

# PBT allows 1,200 requests in an hour per client IP for these endpoints. Every PBT request from this site (scheduled
# jobs, staff project lookups, retries) is counted in one rolling hour and refused beyond HOURLY_LIMIT; scheduled jobs
# stop at JOB_HOURLY_LIMIT, so staff always keep at least HOURLY_LIMIT - JOB_HOURLY_LIMIT of it.
HOURLY_LIMIT = 1100
JOB_HOURLY_LIMIT = 900
LIMIT_WINDOW = 3600
REQUEST_LOG_KEY = "hd_pbt_request_log"
# Atomic check-and-record, so concurrent workers and web requests can never pass the limit together.
RESERVE_SCRIPT = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', tonumber(ARGV[1]) - tonumber(ARGV[2]))
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[3]) then return 0 end
redis.call('ZADD', KEYS[1], ARGV[1], ARGV[4])
redis.call('EXPIRE', KEYS[1], ARGV[2])
return 1
"""


class RequestLimitReached(ExternalAPIError):
    """This site has used its share of PBT's hourly limit; nothing was sent."""
STATUSES = (
    "planning",
    "development",
    "testing",
    "uat",
    "ready_for_deployment",
    "deployed",
    "on_hold",
)


def get_projects_page(
    search: str | None = None,
    status: str | None = None,
    client_id: str | None = None,
    project_id: str | None = None,
    updated_since: str | None = None,
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> dict:
    """One page of projects: {"count", "page", "page_size", "total_pages", "results"}."""
    if status and status not in STATUSES:
        raise ExternalAPIError(_("Unknown project status {0}").format(status))
    body = request(
        PROJECTS_PATH,
        {
            "search": search,
            "status": status,
            "client_id": client_id,
            "project_id": project_id,
            "updated_since": updated_since,
            "page": page,
            "page_size": page_size,
        },
    )
    data = unwrap(body)
    results = data.get("results")
    if not isinstance(results, list):
        raise ExternalAPIError(_("{0} returned an invalid response").format(SERVICE))
    return {
        "count": data.get("count") or len(results),
        "page": data.get("page") or page,
        "page_size": data.get("page_size") or page_size,
        "total_pages": data.get("total_pages") or 1,
        "results": [p for p in (normalize_project(r) for r in results) if p],
    }


def get_all_projects(**filters) -> list[dict]:
    """Every project matching `filters`, following total_pages (page 1 is not assumed complete)."""
    projects, page = [], 1
    while page <= MAX_PAGES:
        result = get_projects_page(page=page, **filters)
        projects += result["results"]
        if page >= result["total_pages"]:
            break
        page += 1
    return projects


def get_project(project_id: str) -> dict | None:
    """The project whose id is exactly `project_id`, or None. The contract has no detail endpoint."""
    project_id = str(project_id)
    result = get_projects_page(project_id=project_id)
    return next((p for p in result["results"] if p["project_id"] == project_id), None)


def get_tasks_page(updated_since: str | None = None, page: int = 1, page_size: int = PAGE_SIZE) -> dict:
    """One page of the task change feed (`GET /tasks/`, oldest change first):
    {"count", "page", "page_size", "total_pages", "results"}."""
    body = request(
        TASKS_PATH,
        {"updated_since": updated_since, "page": page, "page_size": page_size},
    )
    data = unwrap(body)
    results = data.get("results")
    if not isinstance(results, list):
        raise ExternalAPIError(_("{0} returned an invalid response").format(SERVICE))
    return {
        "count": data.get("count") or len(results),
        "page": data.get("page") or page,
        "page_size": data.get("page_size") or page_size,
        "total_pages": data.get("total_pages") or 1,
        "results": [t for t in (normalize_task(r) for r in results) if t],
    }


def get_project_tasks_page(project_id: str, page: int = 1, page_size: int = PAGE_SIZE) -> dict:
    """One page of a project's current task list (`GET /projects/{id}/tasks/`, every status; a deleted task is
    no longer listed): {"count", "page", "page_size", "total_pages", "results"}. A deleted project answers 404."""
    project_id = str(project_id or "").strip()
    # The id becomes part of a URL path, so only a plain token is allowed.
    if not project_id or not all(c.isalnum() or c in "-_" for c in project_id):
        raise ExternalAPIError(_("Invalid project id"))
    body = request(
        PROJECT_TASKS_PATH.format(project_id=project_id),
        {"page": page, "page_size": page_size},
    )
    data = unwrap(body)
    results = data.get("results")
    if not isinstance(results, list):
        raise ExternalAPIError(_("{0} returned an invalid response").format(SERVICE))
    return {
        "count": data.get("count"),
        "page": data.get("page") or page,
        "page_size": data.get("page_size") or page_size,
        "total_pages": data.get("total_pages") or 1,
        "results": [t for t in (normalize_task(r) for r in results) if t],
        # Rows dropped by normalize_task still count towards `count`.
        "raw_count": len(results),
    }


def normalize_task(raw) -> dict | None:
    """Keep the documented task fields. Rows without an id or a title are dropped; an assignee that
    is not an employee or freelancer with a code counts as no assignee."""
    if not isinstance(raw, dict) or raw.get("task_id") in (None, "") or not raw.get("title"):
        return None
    assignee = raw.get("assignee")
    if not (
        isinstance(assignee, dict)
        and assignee.get("resource_type") in ASSIGNEE_TYPES
        and assignee.get("resource_code") not in (None, "")
    ):
        assignee = None
    return {
        "task_id": str(raw["task_id"]),
        "title": raw["title"],
        "description": clean_description(raw.get("description")),
        "status": raw.get("status"),
        "project_id": None if raw.get("project_id") in (None, "") else str(raw["project_id"]),
        "project_name": raw.get("project_name"),
        "milestone_id": None if raw.get("milestone_id") in (None, "") else str(raw["milestone_id"]),
        "milestone_name": raw.get("milestone_name"),
        "assignee": assignee
        and {
            "resource_type": assignee["resource_type"],
            "resource_code": str(assignee["resource_code"]),
            "resource_name": assignee.get("resource_name"),
        },
        "start_date": raw.get("start_date"),
        "end_date": raw.get("end_date"),
        "allocated_hours": raw.get("allocated_hours"),
        "consumed_hours": raw.get("consumed_hours"),
        "updated_at": raw.get("updated_at"),
        "complete": all(field in raw for field in TASK_FIELDS),
    }


def unwrap(body) -> dict:
    if (
        not isinstance(body, dict)
        or body.get("status") != "success"
        or not isinstance(body.get("data"), dict)
    ):
        raise ExternalAPIError(_("{0} returned an invalid response").format(SERVICE))
    return body["data"]


def normalize_project(raw) -> dict | None:
    """Keep the documented fields; nullable ones become None. Rows without an id or name are dropped."""
    if (
        not isinstance(raw, dict)
        or raw.get("project_id") in (None, "")
        or not raw.get("project_name")
    ):
        return None
    return {
        "project_id": str(raw["project_id"]),
        "project_name": raw["project_name"],
        "client_id": raw.get("client_id"),
        "client_name": raw.get("client_name"),
        "status": raw.get("status"),
        "status_display": raw.get("status_display") or raw.get("status"),
        "project_type": raw.get("project_type"),
        "project_type_display": raw.get("project_type_display"),
        "engagement_type": raw.get("engagement_type"),
        "engagement_type_display": raw.get("engagement_type_display"),
        "start_date": raw.get("start_date"),
        "end_date": raw.get("end_date"),
        "project_manager_name": raw.get("project_manager_name"),
        "description": clean_description(raw.get("description")),
    }


def clean_description(value) -> str | None:
    """PBT confirmed (2026-12-22) that `description` is plain text and never null ("" when empty). Anything but
    non-empty text becomes None, so an empty or missing description leaves the field blank."""
    if not isinstance(value, str) or not value.strip():
        return None
    return value


def request(path: str, params: dict | None = None):
    """Every PBT request goes through here, so none escapes the hourly limit."""
    return get_json(SERVICE, BASE_URL, API_KEY, path, params, before_attempt=reserve_request)


def reserve_request() -> None:
    """Record one PBT request in the rolling hour, or raise RequestLimitReached without sending it."""
    limit = JOB_HOURLY_LIMIT if frappe.flags.get("pbt_scheduled_job") else HOURLY_LIMIT
    allowed = frappe.cache.eval(
        RESERVE_SCRIPT,
        1,
        frappe.cache.make_key(REQUEST_LOG_KEY),
        f"{time.time():.6f}",
        LIMIT_WINDOW,
        limit,
        uuid.uuid4().hex,
    )
    if not allowed:
        raise RequestLimitReached(
            _("{0} request limit for this hour reached, try again in a few minutes").format(SERVICE),
            status=429,
            http_status=503,
        )


def requests_in_last_hour() -> int:
    key = frappe.cache.make_key(REQUEST_LOG_KEY)
    frappe.cache.zremrangebyscore(key, "-inf", time.time() - LIMIT_WINDOW)
    return frappe.cache.zcard(key)


@contextmanager
def as_scheduled_job():
    """Count the requests made inside against the scheduled jobs' share (JOB_HOURLY_LIMIT)."""
    previous = frappe.flags.get("pbt_scheduled_job")
    frappe.flags.pbt_scheduled_job = True
    try:
        yield
    finally:
        frappe.flags.pbt_scheduled_job = previous
