"""AIRA HRMS employee client. Read-only.

Contract confirmed by the AIRA team on 2026-12-23 (docs/tasks.md): GET /api/external/employees/ with X-API-Key,
`page` (from 1) and `page_size` (at most 100), sorted by employee_id, body
{"status", "message", "data": {"count", "page", "page_size", "total_pages", "results": [...]}}. Inactive employees
are listed only with include_inactive=true. A page after total_pages repeats the last page, so paging stops at
total_pages. Only the fields in FIELD_CANDIDATES are kept; the rest of each record is dropped.
"""

import copy

import frappe
from frappe import _

from helpdesk.integrations.external.client import ExternalAPIError, get_json

SERVICE = "HRMS"
BASE_URL = "HRMS_API_BASE_URL"
API_KEY = "HRMS_API_KEY"
LIST_PATH = "/api/external/employees/"
DETAIL_PATH = "/api/external/employees/{employee_id}/"

# The first key present wins. AIRA sends employee_id, full_name and email.
FIELD_CANDIDATES = {
    "employee_id": ("employee_id",),
    "employee_name": ("full_name", "employee_name"),
    "email": ("email",),
    "department": ("department", "department_name"),
    "designation": ("designation", "designation_name"),
}
# AIRA wraps the list as data.results; the others are kept for older bodies.
LIST_KEYS = ("results", "data", "employees")
PAGE_SIZE = 100
# Guards against an upstream that never stops reporting more pages.
MAX_PAGES = 50
# The task form's Employee list is kept this long, so reopening it does not spend AIRA's 600 requests an hour.
EMPLOYEES_CACHE_KEY = "hd_aira_employees"
EMPLOYEES_CACHE_SECONDS = 300


def get_employees() -> list[dict]:
    """Every active employee, following `total_pages`, for the task form. A complete, non-empty list is cached for
    EMPLOYEES_CACHE_SECONDS; a failed, partial (page cap reached) or empty read is returned but never cached."""
    # Read Redis itself: Frappe's per-request copy would outlive the expiry within one request.
    cached = frappe.cache.get_value(EMPLOYEES_CACHE_KEY, expires=True, use_local_cache=False)
    if cached is not None:
        return copy.deepcopy(cached)
    employees, page, complete = [], 1, False
    while page <= MAX_PAGES:
        body = get_json(SERVICE, BASE_URL, API_KEY, LIST_PATH, {"page": page, "page_size": PAGE_SIZE})
        rows = [r for r in extract_list(body) if not (isinstance(r, dict) and r.get("is_active") is False)]
        employees += [e for e in (normalize_employee(r) for r in rows) if e]
        if page >= total_pages(body):
            complete = True
            break
        page += 1
    if complete and employees:
        frappe.cache.set_value(EMPLOYEES_CACHE_KEY, employees, expires_in_sec=EMPLOYEES_CACHE_SECONDS)
    return copy.deepcopy(employees)


def clear_employee_cache() -> None:
    frappe.cache.delete_value(EMPLOYEES_CACHE_KEY)


def get_employee_directory() -> list[dict]:
    """Never cached: the hourly match always reads AIRA afresh. Every employee, active or not (include_inactive=true): normalised rows plus `is_active`, one per employee id.
    Raises ExternalAPIError unless every page was read, so a caller never clears a mapping because of a missing page.
    A record can still shift between pages while the list changes, so a caller must not treat one absence as removal."""
    employees = {}
    for row in read_directory_rows():
        employees[row["employee_id"]] = row
    return list(employees.values())


def read_directory_rows(before_attempt=None) -> list[dict]:
    """Every {employee_id, email, is_active} row of AIRA's full list (include_inactive=true), in AIRA's order, an id
    listed twice kept twice, so a caller can notice a record that changed while the pages were read. Never cached.
    Raises ExternalAPIError unless every page was read. `before_attempt` runs before every request (see get_json)."""
    rows, page = [], 1
    while True:
        if page > MAX_PAGES:
            raise ExternalAPIError(_("{0} returned more pages than expected").format(SERVICE))
        params = {"page": page, "page_size": PAGE_SIZE, "include_inactive": "true"}
        body = get_json(SERVICE, BASE_URL, API_KEY, LIST_PATH, params, before_attempt=before_attempt)
        for raw in extract_list(body):
            employee = normalize_employee(raw)
            if employee:
                rows.append(
                    {
                        "employee_id": employee["employee_id"],
                        "email": employee["email"],
                        "is_active": raw.get("is_active") is not False,
                    }
                )
        if page >= total_pages(body):
            return rows
        page += 1


def total_pages(body) -> int:
    data = body.get("data") if isinstance(body, dict) else None
    for source in (data, body):
        if isinstance(source, dict) and isinstance(source.get("total_pages"), int):
            return source["total_pages"]
    return 1


def get_employee(employee_id: str, before_attempt=None) -> dict | None:
    employee_id = str(employee_id or "").strip()
    # The id becomes part of a URL path, so only a plain token is allowed.
    if (
        not employee_id
        or employee_id in (".", "..")
        or not all(c.isalnum() or c in "-_." for c in employee_id)
    ):
        raise ExternalAPIError(_("Invalid employee id"))
    body = get_json(
        SERVICE, BASE_URL, API_KEY, DETAIL_PATH.format(employee_id=employee_id), before_attempt=before_attempt
    )
    if isinstance(body, dict):
        for key in ("data", "employee"):
            if isinstance(body.get(key), dict):
                body = body[key]
                break
    employee = normalize_employee(body)
    # An answer for some other id must not be accepted as the requested employee.
    return employee if employee and employee["employee_id"] == employee_id else None


def extract_list(body) -> list:
    if isinstance(body, dict) and body.get("status") == "error":
        raise ExternalAPIError(_("{0} returned an error").format(SERVICE))
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for key in LIST_KEYS:
            value = body.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                for inner in LIST_KEYS:
                    if isinstance(value.get(inner), list):
                        return value[inner]
    raise ExternalAPIError(_("{0} returned an invalid response").format(SERVICE))


def normalize_employee(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    out = {field: first_value(raw, keys) for field, keys in FIELD_CANDIDATES.items()}
    if not out["employee_id"] or not out["employee_name"]:
        return None
    email = out["email"]
    out["email"] = email.lower() if email and "@" in email else None
    return out


def first_value(raw: dict, keys: tuple[str, ...]):
    for key in keys:
        value = raw.get(key)
        if isinstance(value, dict):  # a nested {"name": ...} object
            value = value.get("name")
        if value not in (None, ""):
            return str(value).strip()
    return None
