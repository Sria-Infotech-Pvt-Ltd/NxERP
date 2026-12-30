"""AIRA employees for the task form, read from the shared layer (the `employee_ref` entity) instead of from AIRA on every open.

DISPLAY ONLY. This copy is refreshed every few minutes by the shared service, so it is good for a list in a dropdown and wrong for
a decision. Who may sign in, who is approved and which employee a person is stay with `integrations/external/hrms.py` (AIRA asked
directly): never use this module for access.

Off unless the site config key `nxerp_shared_employees` is set (and the Read API address and token are configured). It never raises:
`get_employees()` answers `None` whenever the copy cannot be trusted (off, not configured, Read API down, empty, or the AIRA sync has
gone quiet for 45 minutes) and the caller then asks AIRA exactly as before. So switching it on can only save calls, never lose the list.
"""

import time

import frappe

from helpdesk.integrations.shared import read_client

ENTITY = "employee_ref"
SOURCE_KEY = "aira_hrms"
PAGE_SIZE = 200
MAX_PAGES = 50
CACHE_KEY = "nxdesk_shared:employee_ref:list"
CACHE_SECONDS = 60
SYNC_STALE_AFTER_SECONDS = 45 * 60  # three of the shared service's default 15 minute reads


def is_on() -> bool:
    return bool(frappe.utils.cint(frappe.conf.get("nxerp_shared_employees")))


def _sync_is_recent() -> bool:
    """True when the AIRA sync reported a successful read in the last 45 minutes (from /v1/metrics). Unknown counts as not recent."""
    try:
        gauges = read_client._fetch_json("/v1/metrics").get("projector") or {}
    except read_client.ReadFailed:
        return False
    last = gauges.get(f"{SOURCE_KEY}.last_success")
    return isinstance(last, int | float) and time.time() - last <= SYNC_STALE_AFTER_SECONDS


def _read_all() -> list[dict]:
    rows, after = [], ""
    for _page in range(MAX_PAGES):
        body = read_client._fetch_list(
            f"/v1/{ENTITY}", {"limit": PAGE_SIZE, "after": after}
        )
        rows.extend(body["data"])
        after = body.get("next_after")
        if not after:
            return rows
    raise read_client.ReadFailed("bad_answer")  # more pages than any real company has


def _shape(row: dict) -> dict:
    return {
        "employee_id": row["entity_id"],
        "employee_name": row.get("display_name"),
        "email": None,  # the shared layer never carries a personal email
        "department": row.get("department"),
        "designation": row.get("designation"),
        "source": "shared",
    }


def get_employees() -> list[dict] | None:
    """Active employees in the same shape as `hrms.get_employees`, or None when the caller must ask AIRA itself."""
    if not is_on():
        return None
    cached = frappe.cache.get_value(CACHE_KEY)
    if cached and time.time() - cached["fetched_at"] < CACHE_SECONDS:
        return cached["data"] or None
    try:
        if not _sync_is_recent():
            return None
        rows = _read_all()
    except read_client.ReadFailed:
        return None
    employees = [
        _shape(r) for r in rows if r.get("active") and r.get("entity_id") and r.get("display_name")
    ]
    frappe.cache.set_value(
        CACHE_KEY, {"data": employees, "fetched_at": time.time()}, expires_in_sec=CACHE_SECONDS * 5
    )
    return employees or None
