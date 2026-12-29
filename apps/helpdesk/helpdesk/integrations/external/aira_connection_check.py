"""One-time AIRA HRMS connection check that shows counts and field names only.

Run on a site where HRMS_API_BASE_URL and HRMS_API_KEY are set:

    bench --site <site> execute helpdesk.integrations.external.aira_connection_check.check_aira

It sends exactly one read-only request (GET /api/external/employees/?page=1&page_size=1, no retry, no redirect) and
returns only the HTTP status, the paging numbers and the names of the fields. AIRA's answer holds a real employee's
details, so no value from it is returned, logged, cached or stored. It is not whitelisted, so it cannot be called over
HTTP, and nothing schedules it.
"""

import requests

from helpdesk.integrations.external import hrms
from helpdesk.integrations.external.client import CONNECT_TIMEOUT, READ_TIMEOUT, get_setting

PAGING_FIELDS = ("count", "page", "page_size", "total_pages")


def check_aira() -> dict:
    base_url = get_setting(hrms.BASE_URL).rstrip("/")
    api_key = get_setting(hrms.API_KEY)
    if not base_url or not api_key:
        return {"configured": False, "requests_sent": 0}

    report = {"configured": True, "requests_sent": 1}
    try:
        response = requests.get(
            f"{base_url}{hrms.LIST_PATH}",
            params={"page": 1, "page_size": 1},
            headers={"X-API-Key": api_key, "Accept": "application/json"},
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            # A redirect would carry the key to another address: report it instead of following it.
            allow_redirects=False,
        )
    except requests.exceptions.RequestException as e:
        # The exception text can hold the URL, so only its type is shown.
        return {**report, "error": type(e).__name__}

    report["http_status"] = response.status_code
    try:
        body = response.json()
    except ValueError:
        return {**report, "body": "not JSON"}
    return {**report, **describe(body)}


def describe(body) -> dict:
    """Field names and paging numbers of an AIRA list body; never a value that could identify a person."""
    if not isinstance(body, dict):
        return {"body": type(body).__name__}
    out = {"fields": sorted(map(str, body))}
    if body.get("status") in ("success", "error"):
        out["body_status"] = body["status"]
    data = body.get("data")
    if isinstance(data, dict):
        out["data_fields"] = sorted(map(str, data))
        for key in PAGING_FIELDS:
            value = data.get(key)
            out[key] = value if isinstance(value, int) and not isinstance(value, bool) else None
        results = data.get("results")
        if isinstance(results, list):
            out["records_returned"] = len(results)
            first = results[0] if results else None
            out["record_fields"] = sorted(map(str, first)) if isinstance(first, dict) else []
    return out
