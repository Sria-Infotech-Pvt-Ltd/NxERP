"""Project Budgeting Tool (PBT) client. Read-only; projects are never copied into HD Task Project.

Response envelope (from the integration contract, not yet checked against the live server):
    {"status": "success", "message": "...", "data": {"count", "page", "page_size", "total_pages", "results": []}}
"""

from frappe import _

from helpdesk.integrations.external.client import ExternalAPIError, get_json

SERVICE = "PBT"
BASE_URL = "PBT_API_BASE_URL"
API_KEY = "PBT_API_KEY"
PROJECTS_PATH = "/api/v1/projects/"
MILESTONES_PATH = "/api/v1/projects/{project_id}/milestones/"
RESOURCES_PATH = "/api/v1/projects/{project_id}/resources/"
PAGE_SIZE = 100
# Guards against an upstream that never stops reporting more pages.
MAX_PAGES = 50
PROJECT_STATUSES = (
    "planning",
    "development",
    "testing",
    "uat",
    "ready_for_deployment",
    "deployed",
    "on_hold",
)
MILESTONE_STATUSES = ("not_started", "in_progress", "completed", "on_hold", "cancelled")
RESOURCE_STATUSES = ("active", "completed", "on_hold", "removed")
RESOURCE_TYPES = ("employee", "freelancer", "vendor", "external")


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
    status = validate_status_filter(status, PROJECT_STATUSES, "project")
    body = get_json(
        SERVICE,
        BASE_URL,
        API_KEY,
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


def get_project_milestones_page(
    project_id: str, status: str | None = None, page: int = 1, page_size: int = PAGE_SIZE
) -> dict:
    project_id = safe_path_id(project_id, "project")
    status = validate_status_filter(status, MILESTONE_STATUSES, "milestone")
    body = get_json(
        SERVICE,
        BASE_URL,
        API_KEY,
        MILESTONES_PATH.format(project_id=project_id),
        {"status": status, "page": page, "page_size": page_size},
    )
    data = unwrap(body)
    validate_project_page(data, project_id)
    results = data.get("results")
    if not isinstance(results, list):
        raise ExternalAPIError(_("{0} returned an invalid response").format(SERVICE))
    return {
        "project_id": project_id,
        "project_name": data.get("project_name"),
        "count": data.get("count") or len(results),
        "page": data.get("page") or page,
        "page_size": data.get("page_size") or page_size,
        "total_pages": data.get("total_pages") or 1,
        "results": [
            milestone
            for milestone in (normalize_milestone(row, project_id) for row in results)
            if milestone
        ],
    }


def get_all_project_milestones(project_id: str, status: str | None = None) -> list[dict]:
    project_id = safe_path_id(project_id, "project")
    milestones, page = [], 1
    while page <= MAX_PAGES:
        result = get_project_milestones_page(project_id, status=status, page=page)
        milestones += result["results"]
        if page >= result["total_pages"]:
            break
        page += 1
    return milestones


def get_project_milestone(project_id: str, milestone_id: str) -> dict | None:
    milestone_id = safe_path_id(milestone_id, "milestone")
    return next(
        (
            milestone
            for milestone in get_all_project_milestones(project_id)
            if milestone["milestone_id"] == milestone_id
        ),
        None,
    )


def get_project_resources_page(
    project_id: str,
    milestone_id: str | None = None,
    resource_type: str | None = None,
    status: str | None = "active",
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> dict:
    project_id = safe_path_id(project_id, "project")
    milestone_id = safe_path_id(milestone_id, "milestone") if milestone_id else None
    if resource_type and resource_type not in RESOURCE_TYPES:
        raise ExternalAPIError(_("Unknown PBT resource type {0}").format(resource_type))
    status = validate_status_filter(status, RESOURCE_STATUSES, "resource")
    body = get_json(
        SERVICE,
        BASE_URL,
        API_KEY,
        RESOURCES_PATH.format(project_id=project_id),
        {
            "milestone_id": milestone_id,
            "resource_type": resource_type,
            "status": status,
            "page": page,
            "page_size": page_size,
        },
    )
    data = unwrap(body)
    validate_project_page(data, project_id)
    results = data.get("results")
    if not isinstance(results, list):
        raise ExternalAPIError(_("{0} returned an invalid response").format(SERVICE))
    return {
        "project_id": project_id,
        "project_name": data.get("project_name"),
        "count": data.get("count") or len(results),
        "page": data.get("page") or page,
        "page_size": data.get("page_size") or page_size,
        "total_pages": data.get("total_pages") or 1,
        "results": [
            resource
            for resource in (normalize_resource(row, project_id) for row in results)
            if resource
        ],
    }


def get_all_project_resources(
    project_id: str,
    milestone_id: str | None = None,
    resource_type: str | None = None,
    status: str | None = "active",
) -> list[dict]:
    project_id = safe_path_id(project_id, "project")
    resources, page = [], 1
    while page <= MAX_PAGES:
        result = get_project_resources_page(
            project_id,
            milestone_id=milestone_id,
            resource_type=resource_type,
            status=status,
            page=page,
        )
        resources += result["results"]
        if page >= result["total_pages"]:
            break
        page += 1
    return resources


def get_project_resource(
    project_id: str, assignment_id: str, milestone_id: str | None = None
) -> dict | None:
    assignment_id = safe_path_id(assignment_id, "assignment")
    return next(
        (
            resource
            for resource in get_all_project_resources(
                project_id, milestone_id=milestone_id, status="active"
            )
            if resource["assignment_id"] == assignment_id
        ),
        None,
    )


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


def validate_status_filter(status: str | None, allowed: tuple[str, ...], item: str) -> str | None:
    if not status:
        return None
    values = [value.strip() for value in status.split(",")]
    if not values or any(value not in allowed for value in values):
        raise ExternalAPIError(_("Unknown PBT {0} status").format(item))
    return ",".join(dict.fromkeys(values))


def safe_path_id(value: str, label: str) -> str:
    value = str(value or "").strip()
    if not value or value in (".", "..") or not all(c.isalnum() or c in "-_." for c in value):
        raise ExternalAPIError(_("Invalid PBT {0} id").format(label))
    return value


def validate_project_page(data: dict, project_id: str) -> None:
    if str(data.get("project_id") or "").strip() != project_id:
        raise ExternalAPIError(_("{0} returned an invalid response").format(SERVICE))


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


def normalize_milestone(raw, project_id: str) -> dict | None:
    if (
        not isinstance(raw, dict)
        or raw.get("milestone_id") in (None, "")
        or not isinstance(raw.get("milestone_name"), str)
        or not raw["milestone_name"].strip()
    ):
        return None
    return {
        "milestone_id": str(raw["milestone_id"]),
        "milestone_name": raw["milestone_name"].strip(),
        "project_id": project_id,
        "sequence": raw.get("sequence"),
        "status": raw.get("status"),
        "status_display": raw.get("status_display") or raw.get("status"),
        "start_date": raw.get("start_date"),
        "end_date": raw.get("end_date"),
        "completion_percent": raw.get("completion_percent"),
        "updated_at": raw.get("updated_at"),
    }


def normalize_resource(raw, project_id: str) -> dict | None:
    if (
        not isinstance(raw, dict)
        or raw.get("assignment_id") in (None, "")
        or raw.get("resource_type") not in RESOURCE_TYPES
        or not isinstance(raw.get("resource_name"), str)
        or not raw["resource_name"].strip()
    ):
        return None
    code = raw.get("resource_code")
    milestone_id = raw.get("milestone_id")
    return {
        "assignment_id": str(raw["assignment_id"]),
        "resource_type": raw["resource_type"],
        "resource_type_display": raw.get("resource_type_display") or raw["resource_type"],
        "resource_code": str(code) if code not in (None, "") else None,
        "resource_name": raw["resource_name"].strip(),
        "project_id": project_id,
        "milestone_id": str(milestone_id) if milestone_id not in (None, "") else None,
        "milestone_name": raw.get("milestone_name"),
        "role": raw.get("role"),
        "start_date": raw.get("start_date"),
        "end_date": raw.get("end_date"),
        "allocation_percent": raw.get("allocation_percent"),
        "status": raw.get("status"),
        "status_display": raw.get("status_display") or raw.get("status"),
        "updated_at": raw.get("updated_at"),
    }


def clean_description(value) -> str | None:
    """UNVERIFIED: `description` is the assumed key; it has not been checked against a live PBT
    response. Anything but non-empty text becomes None, so a missing key just leaves the field blank."""
    if not isinstance(value, str) or not value.strip():
        return None
    return value
