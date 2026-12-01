from typing import Any

import frappe
from bs4 import BeautifulSoup
from frappe import _
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.utils import get_fullname, get_last_day_of_week, today, validate_email_address
from frappe.utils.html_utils import sanitize_html

from helpdesk.helpdesk.doctype.hd_task.hd_task import HDTask, allowed_statuses_for
from helpdesk.integrations.external import hrms, pbt
from helpdesk.integrations.external.client import ExternalAPIError
from helpdesk.integrations.external.mapping import map_emails_to_users
from helpdesk.utils import agent_only, is_frappe_version

DOCTYPE = "HD Task"
CLOSED_STATUSES = ["Completed", "Cancelled"]
# Frappe 16 rejects SQL functions written as strings in `fields` (same as api/dashboard.py)
COUNT_NAME = (
    {"COUNT": "name", "as": "count"}
    if is_frappe_version("16", above=True)
    else "count(name) as count"
)
VIEWS = ("my", "all", "overdue", "due_this_week", "unassigned")
LIST_FIELDS = [
    "name",
    "subject",
    "status",
    "priority",
    "assigned_to",
    "reviewer",
    "project",
    "milestone",
    "assignee_type",
    "freelancer",
    "pbt_project_id",
    "pbt_project_name",
    "pbt_project_status",
    "milestone_id",
    "milestone_name",
    "assignment_id",
    "resource_type",
    "resource_code",
    "resource_name",
    "hrms_employee_id",
    "hrms_employee_name",
    "start_date",
    "due_date",
    "progress",
    "owner",
    "creation",
]
MAX_PAGE_SIZE = 100
# The only fields the task page's sidebar may edit through update_task_fields. Status goes through
# update_status, the assignee through assign_task, the checklist through update_checklist.
EDITABLE_FIELDS = (
    "priority",
    "reviewer",
    "project",
    "pbt_project_id",
    "milestone",
    "milestone_id",
    "start_date",
    "due_date",
)
MAX_RECIPIENTS = 20


def parse_json(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    return frappe.parse_json(value) if isinstance(value, str) else value


def view_filters(view: str) -> list[list]:
    """Filters that define each view. Record-level access is applied by get_list itself."""
    if view not in VIEWS:
        frappe.throw(_("Unknown view {0}").format(view))

    if view == "my":
        return [[DOCTYPE, "assigned_to", "=", frappe.session.user]]
    if view == "overdue":
        # get_list treats a NULL date as the earliest date, so "<" alone would match it
        return [
            [DOCTYPE, "due_date", "is", "set"],
            [DOCTYPE, "due_date", "<", today()],
            [DOCTYPE, "status", "not in", CLOSED_STATUSES],
        ]
    if view == "due_this_week":
        return [
            [DOCTYPE, "due_date", "between", [today(), get_last_day_of_week(today())]],
            [DOCTYPE, "status", "not in", CLOSED_STATUSES],
        ]
    if view == "unassigned":
        return [[DOCTYPE, "assigned_to", "is", "not set"]]
    return []


def count_tasks(filters: list[list]) -> int:
    rows = frappe.get_list(
        DOCTYPE, filters=filters, fields=[COUNT_NAME], limit_page_length=0
    )
    return rows[0].count if rows else 0


def user_details(users: set[str]) -> dict[str, dict]:
    users.discard(None)
    if not users:
        return {}
    rows = frappe.get_all(
        "User",
        filters={"name": ["in", list(users)]},
        fields=["name", "full_name", "user_image"],
    )
    return {row.name: row for row in rows}


def attach_user_details(rows: list[dict]) -> list[dict]:
    users = {r[key] for r in rows for key in ("assigned_to", "reviewer", "owner")}
    details = user_details(users)
    for row in rows:
        row["assignee"] = details.get(row.assigned_to)
        row["reviewer_details"] = details.get(row.reviewer)
        row["creator"] = details.get(row.owner)
    return rows


def load_for_update(name: str):
    """Lock the row before reading it, so two simultaneous edits queue up instead of the
    second failing with a TimestampMismatchError (e.g. a double-clicked checklist box)."""
    frappe.db.get_value(DOCTYPE, name, "name", for_update=True)
    return frappe.get_doc(DOCTYPE, name)


@frappe.whitelist(methods=["GET","POST"])
@agent_only
def get_tasks(
    filters: dict | str | None = None,
    view: str = "my",
    page: int = 1,
    page_size: int = 20,
) -> dict:
    filters = parse_json(filters, {})
    page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
    page = max(1, int(page))

    conditions = view_filters(view)
    for fieldname in ("status", "priority", "assigned_to", "project", "pbt_project_id"):
        if filters.get(fieldname):
            conditions.append([DOCTYPE, fieldname, "=", filters[fieldname]])

    or_filters = []
    if search := (filters.get("search") or "").strip():
        or_filters = [
            [DOCTYPE, "subject", "like", f"%{search}%"],
            [DOCTYPE, "name", "like", f"%{search}%"],
        ]

    rows = frappe.get_list(
        DOCTYPE,
        filters=conditions,
        or_filters=or_filters,
        fields=LIST_FIELDS,
        order_by="creation desc",
        limit_start=(page - 1) * page_size,
        limit_page_length=page_size,
    )
    total = frappe.get_list(
        DOCTYPE,
        filters=conditions,
        or_filters=or_filters,
        fields=[COUNT_NAME],
        limit_page_length=0,
    )[0].count

    return {
        "data": HDTask.add_freelancer_names(attach_user_details(rows)),
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@frappe.whitelist(methods=["GET","POST"])
@agent_only
def get_task_form_options(project: str | None = None, department: str | None = None) -> dict:
    """Choices for the Add Task form. Milestones follow `project`; employees (active agents)
    are narrowed to the members of the `department` (an HD Team) when one is given."""
    milestones = []
    if project:
        milestones = frappe.get_all(
            "HD Task Milestone",
            filters={"project": project},
            fields=["name", "milestone_name"],
            order_by="creation asc",
        )

    agent_filters = {"is_active": 1}
    if department:
        members = frappe.get_all(
            "HD Team Member", filters={"parent": department}, pluck="user"
        )
        agent_filters["user"] = ["in", members or [""]]

    return {
        "milestones": milestones,
        "departments": frappe.get_all("HD Team", filters={"disabled": 0}, pluck="name"),
        "designations": frappe.get_all("HD Task Designation", pluck="name"),
        "freelancers": frappe.get_all(
            "HD Task Freelancer", fields=["name", "freelancer_name"]
        ),
        "employees": frappe.get_all(
            "HD Agent", filters=agent_filters, fields=["user", "agent_name"]
        ),
    }


class ExternalServiceError(frappe.ValidationError):
    """An upstream failure; Frappe's ValidationError default would report it as 417."""

    http_status_code = 502


class ExternalServiceUnavailable(ExternalServiceError):
    http_status_code = 503


class ExternalServiceTimeout(ExternalServiceError):
    http_status_code = 504


class InvalidTask(frappe.ValidationError):
    http_status_code = 422


EXTERNAL_ERRORS = {503: ExternalServiceUnavailable, 504: ExternalServiceTimeout}


def external_call(fn, *args, **kwargs):
    """Run an external API call, turning a failure into a safe, translated error."""
    try:
        return fn(*args, **kwargs)
    except ExternalAPIError as e:
        frappe.throw(
            e.message,
            exc=EXTERNAL_ERRORS.get(e.http_status, ExternalServiceError),
            title=_("External service error"),
        )


@frappe.whitelist(methods=["GET","POST"])
@agent_only
def get_pbt_projects(
    search: str | None = None, status: str | None = None, client_id: str | None = None
) -> list[dict]:
    """Every PBT project matching the filters (all pages). Read-only proxy; the API key stays server-side."""
    return external_call(
        pbt.get_all_projects,
        search=(search or "").strip()[:140] or None,
        status=status or None,
        client_id=client_id or None,
    )


@frappe.whitelist(methods=["GET", "POST"])
@agent_only
def get_pbt_project_milestones(project_id: str, status: str | None = None) -> list[dict]:
    """Active milestones for one PBT project; archived milestones are excluded upstream."""
    return external_call(
        pbt.get_all_project_milestones,
        project_id,
        status=status or None,
    )


@frappe.whitelist(methods=["GET", "POST"])
@agent_only
def get_pbt_project_resources(
    project_id: str,
    milestone_id: str | None = None,
    resource_type: str | None = None,
    status: str | None = "active",
) -> list[dict]:
    """Active PBT assignments, including project-level rows when a milestone filter is given."""
    resources = external_call(
        pbt.get_all_project_resources,
        project_id,
        resource_type=resource_type or None,
        status=status or "active",
    )
    if milestone_id:
        milestone_id = str(milestone_id)
        resources = [
            resource
            for resource in resources
            if resource["milestone_id"] in (None, milestone_id)
        ]
    return resources


@frappe.whitelist(methods=["GET","POST"])
@agent_only
def get_hrms_employees() -> list[dict]:
    """HRMS employees. `user` is the Frappe User with the same email, when there is exactly such an
    enabled user, else None (that employee can be recorded on a task but cannot be notified)."""
    employees = external_call(hrms.get_employees)
    users = map_emails_to_users([e["email"] for e in employees])
    return [{**e, "user": users.get(e["email"])} for e in employees]


@frappe.whitelist(methods=["GET","POST"])
@agent_only
def get_hrms_employee(employee_id: str) -> dict:
    employee = external_call(hrms.get_employee, employee_id)
    if not employee:
        frappe.throw(_("Employee {0} was not found in HRMS").format(employee_id))
    return {**employee, "user": map_emails_to_users([employee["email"]]).get(employee["email"])}


@frappe.whitelist(methods=["GET"])
@agent_only
def get_task_counts() -> dict:
    counts = {view: count_tasks(view_filters(view)) for view in VIEWS}
    counts["open"] = count_tasks([[DOCTYPE, "status", "not in", CLOSED_STATUSES]])
    return counts


@frappe.whitelist(methods=["GET"])
@agent_only
def get_task(name: str) -> dict:
    doc = frappe.get_doc(DOCTYPE, name)
    doc.check_permission("read")

    task = doc.as_dict()
    task["description"] = sanitize_html(doc.description or "")
    task.update(
        {
            "assignee": None,
            "reviewer_details": None,
            "creator": None,
            "attachments": get_attachments(name),
            "comments": get_comments(name),
            "emails": get_emails(name),
            "reply_recipients": default_reply_recipients(doc),
            "activity": get_activity(name),
            "permissions": {
                "write": doc.has_permission("write"),
                "delete": doc.has_permission("delete"),
            },
            # Only what the server would accept right now; HDTask.validate still decides.
            "allowed_statuses": allowed_statuses_for(doc),
            # "Today" in the site's time zone, so the page does not depend on the browser's clock.
            "today": today(),
        }
    )
    attach_user_details([task])
    return task


def get_attachments(name: str) -> list[dict]:
    return frappe.get_all(
        "File",
        filters={"attached_to_doctype": DOCTYPE, "attached_to_name": name},
        fields=["name", "file_name", "file_url", "file_size", "is_private", "creation"],
        order_by="creation asc",
    )


def get_comments(name: str) -> list[dict]:
    comments = frappe.get_all(
        "Comment",
        filters={
            "reference_doctype": DOCTYPE,
            "reference_name": name,
            "comment_type": "Comment",
        },
        fields=["name", "content", "owner", "comment_email", "creation"],
        order_by="creation asc",
    )
    details = user_details({c.owner for c in comments})
    for comment in comments:
        comment["content"] = sanitize_html(comment.content or "")
        comment["user"] = details.get(comment.owner)
    return comments


def default_reply_recipients(doc) -> list[str]:
    """Who a reply about this task goes to by default: the assignee (a user for an Employee,
    the freelancer's email for a Freelancer) and the reviewer. Only addresses that exist."""
    people = []
    if doc.assignee_type == "Freelancer":
        if doc.freelancer:
            people.append(frappe.db.get_value("HD Task Freelancer", doc.freelancer, "email"))
    elif doc.assigned_to:
        people.append(frappe.db.get_value("User", doc.assigned_to, "email"))
    if doc.reviewer:
        people.append(frappe.db.get_value("User", doc.reviewer, "email"))
    unique = []
    for email in people:
        if email and email.lower() not in {u.lower() for u in unique}:
            unique.append(email)
    return unique


def get_emails(name: str) -> list[dict]:
    """Replies sent from this task: Communications linked to it, oldest first."""
    emails = frappe.get_all(
        "Communication",
        filters={
            "reference_doctype": DOCTYPE,
            "reference_name": name,
            "communication_type": "Communication",
        },
        fields=[
            "name",
            "subject",
            "content",
            "sender",
            "sender_full_name",
            "recipients",
            "cc",
            "bcc",
            "sent_or_received",
            "owner",
            "creation",
        ],
        order_by="creation asc",
    )
    details = user_details({e.owner for e in emails})
    for email in emails:
        email["content"] = sanitize_html(email.content or "")
        email["user"] = details.get(email.owner)
    return emails


def get_activity(name: str) -> list[dict]:
    versions = frappe.get_all(
        "Version",
        filters={"ref_doctype": DOCTYPE, "docname": name},
        fields=["name", "data", "owner", "creation"],
        order_by="creation desc",
    )
    details = user_details({v.owner for v in versions})
    activity = []
    for version in versions:
        data = frappe.parse_json(version.data or "{}")
        changes = [
            {"field": field, "old": old, "new": new}
            for field, old, new in data.get("changed", [])
        ]
        if data.get("added") or data.get("removed") or data.get("row_changed"):
            changes.append({"field": "checklist", "old": None, "new": None})
        if changes:
            activity.append(
                {
                    "creation": version.creation,
                    "user": details.get(version.owner),
                    "changes": changes,
                }
            )
    return activity


@frappe.whitelist(methods=["POST"])
@agent_only
def create_task(doc: dict | str, request_id: str | None = None) -> dict:
    """Insert a Task and answer 201 Created. `request_id` is generated once per form, so a
    double click or a retry returns the task it already made (200) instead of a second one."""
    values = parse_json(doc, {})
    if not isinstance(values, dict):
        frappe.throw(_("Invalid task"), exc=InvalidTask)
    values["doctype"] = DOCTYPE

    cache_key = f"hd_task_create:{frappe.session.user}:{request_id}" if request_id else None
    if cache_key:
        existing = frappe.cache().get_value(cache_key, expires=True)
        if existing and frappe.db.exists(DOCTYPE, existing):
            return frappe.get_doc(DOCTYPE, existing).as_dict()

    try:
        task = frappe.get_doc(values).insert()
    except frappe.PermissionError:
        raise
    except frappe.ValidationError as e:
        if type(e) is not frappe.ValidationError:
            raise
        # The reason is already queued by the original throw; only the status changes.
        raise InvalidTask(str(e)) from e

    if cache_key:
        frappe.cache().set_value(cache_key, task.name, expires_in_sec=300)
    frappe.local.response["http_status_code"] = 201
    return task.as_dict()


@frappe.whitelist(methods=["POST"])
@agent_only
def update_status(name: str, status: str, reason: str | None = None) -> dict:
    doc = load_for_update(name)
    apply_status(doc, status, reason)
    return get_task(name)


def apply_status(doc, status: str, reason: str | None = None) -> None:
    doc.check_permission("write")
    doc.flags.status_reason = reason
    if status == "Blocked":
        doc.blocked_reason = reason
    doc.status = status
    doc.save()


@frappe.whitelist(methods=["POST"])
@agent_only
def update_checklist(name: str, checklist: list | str) -> dict:
    items = parse_json(checklist, [])
    doc = load_for_update(name)
    doc.check_permission("write")
    doc.set("checklist", [])
    for item in items:
        text = (item.get("item") or "").strip()
        if text:
            doc.append("checklist", {"item": text, "done": 1 if item.get("done") else 0})
    doc.save()
    return get_task(name)


@frappe.whitelist(methods=["POST"])
@agent_only
def add_comment(name: str, content: str) -> dict:
    doc = frappe.get_doc(DOCTYPE, name)
    doc.check_permission("read")
    if not (content or "").strip():
        frappe.throw(_("Comment cannot be empty"))
    doc.add_comment("Comment", restrict_mentions(doc, sanitize_html(content)))
    return get_task(name)


def restrict_mentions(doc, content: str) -> str:
    """Core notifies every @mentioned user with the comment text, without checking that
    they can open the document. Turn mentions of users who cannot read this task (and
    group mentions, which expand to unchecked members) into plain text."""
    soup = BeautifulSoup(content, "html.parser")
    for node in soup.find_all(class_="mention"):
        user = node.get("data-id")
        allowed = (
            node.get("data-is-group") != "true"
            and user
            and frappe.db.get_value("User", {"name": user, "enabled": 1})
            and frappe.has_permission(DOCTYPE, "read", doc=doc, user=user)
        )
        if not allowed:
            node.replace_with("@" + node.get_text().lstrip("@"))
    return str(soup)


@frappe.whitelist(methods=["GET"])
@agent_only
def get_mentionable_users(name: str) -> list[dict]:
    """Active agents who can read this task, as `{id, label}` for the editor's @ list."""
    doc = frappe.get_doc(DOCTYPE, name)
    doc.check_permission("read")
    agents = frappe.get_all(
        "HD Agent", filters={"is_active": 1}, fields=["user", "agent_name"]
    )
    return [
        {"id": a.user, "label": a.agent_name or a.user}
        for a in agents
        if frappe.has_permission(DOCTYPE, "read", doc=doc, user=a.user)
    ]


def clean_addresses(value: Any, label: str, required: bool = False) -> list[str]:
    """Split a comma or semicolon separated string (or a list) into validated, unique addresses."""
    if isinstance(value, str):
        value = value.replace(";", ",").split(",")
    addresses = []
    for item in value or []:
        item = (item or "").strip()
        if not item:
            continue
        # validate_email_address returns "" for an invalid address; whitespace inside one would
        # allow header injection through a crafted value
        if any(c.isspace() for c in item) or not validate_email_address(item):
            frappe.throw(_("{0}: {1} is not a valid email address").format(label, item))
        if item.lower() not in {a.lower() for a in addresses}:
            addresses.append(item)
    if required and not addresses:
        frappe.throw(_("Add at least one recipient in {0}").format(label))
    if len(addresses) > MAX_RECIPIENTS:
        frappe.throw(_("{0}: at most {1} recipients").format(label, MAX_RECIPIENTS))
    return addresses


@frappe.whitelist(methods=["POST"])
@agent_only
def reply_via_email(
    name: str,
    message: str,
    to: str | list,
    cc: str | list | None = None,
    bcc: str | list | None = None,
) -> dict:
    """Email a reply about this task. Needs write access to it. The reply is stored as a
    Communication linked to the task and sent through Frappe's email queue."""
    doc = frappe.get_doc(DOCTYPE, name)
    doc.check_permission("write")

    if not BeautifulSoup(message or "", "html.parser").get_text().strip():
        frappe.throw(_("Reply cannot be empty"))
    recipients = clean_addresses(to, _("To"), required=True)
    cc_list = clean_addresses(cc, _("Cc"))
    bcc_list = clean_addresses(bcc, _("Bcc"))

    # Before anything is written: without an account nothing could be sent, and the
    # editor keeps the text.
    account = EmailAccount.find_default_outgoing()
    if not account or not account.email_id:
        frappe.throw(_("No outgoing email account is configured"))

    content = sanitize_html(message)
    subject = f"Re: {doc.subject}"
    communication = frappe.get_doc(
        {
            "doctype": "Communication",
            "communication_type": "Communication",
            "communication_medium": "Email",
            "sent_or_received": "Sent",
            "status": "Linked",
            "email_status": "Open",
            "email_account": account.name,
            "sender": account.email_id,
            "sender_full_name": get_fullname(),
            "recipients": ", ".join(recipients),
            "cc": ", ".join(cc_list),
            "bcc": ", ".join(bcc_list),
            "subject": subject,
            "content": content,
            "reference_doctype": DOCTYPE,
            "reference_name": name,
        }
    ).insert(ignore_permissions=True)

    # An error here rolls the request back, so no Communication is left without its email.
    frappe.sendmail(
        communication=communication.name,
        recipients=recipients,
        cc=cc_list,
        bcc=bcc_list,
        subject=subject,
        message=content,
        reference_doctype=DOCTYPE,
        reference_name=name,
        sender=account.email_id,
        reply_to=account.email_id,
        delayed=True,
        expose_recipients="header",
        with_container=False,
    )
    return get_task(name)


@frappe.whitelist(methods=["POST"])
@agent_only
def bulk_assign(names: list | str, assigned_to: str) -> dict:
    def assign(doc):
        doc.check_permission("write")
        doc.assigned_to = assigned_to
        doc.save()

    return run_bulk(names, assign)


ASSIGNEE_FIELDS = (
    "assignee_type",
    "assigned_to",
    "freelancer",
    "hrms_employee_id",
    "hrms_employee_name",
    "hrms_department",
    "hrms_designation",
    "milestone_id",
    "milestone_name",
    "assignment_id",
    "resource_type",
    "resource_code",
    "resource_name",
)


@frappe.whitelist(methods=["POST"])
@agent_only
def assign_task(
    name: str,
    assignee_type: str,
    hrms_employee_id: str | None = None,
    freelancer: str | None = None,
    assignment_id: str | None = None,
) -> dict:
    """Hand a task to an HRMS employee, freelancer, or active PBT resource.

    Only sets the fields; HD Task.validate verifies the employee in HRMS, links a user by email,
    verifies PBT assignments against the selected project, clears other assignee types, and
    on_update sends the assignment notification.
    Returns the assignment, not the whole task: the caller may lose read access by reassigning."""
    if assignee_type not in ("Employee", "Freelancer", "PBT Resource"):
        frappe.throw(_("Invalid assignee type"), exc=InvalidTask)

    doc = load_for_update(name)
    doc.check_permission("write")

    if assignee_type == "PBT Resource":
        if not doc.pbt_project_id:
            frappe.throw(_("PBT resources can only be assigned to a PBT project"), exc=InvalidTask)
        if not assignment_id:
            frappe.throw(_("Select a PBT resource"), exc=InvalidTask)
        doc.assignment_id = assignment_id
        doc.hrms_employee_id = None
        doc.freelancer = None
        doc.assigned_to = None
    elif assignee_type == "Employee":
        if not hrms_employee_id:
            frappe.throw(_("Select an employee"), exc=InvalidTask)
        if hrms_employee_id != doc.hrms_employee_id:
            # Re-derived from HRMS during validate.
            doc.assigned_to = None
        doc.hrms_employee_id = hrms_employee_id
        doc.freelancer = None
        doc.assignment_id = None
    else:
        if not freelancer or not frappe.db.exists("HD Task Freelancer", freelancer):
            frappe.throw(_("Select a valid freelancer"), exc=InvalidTask)
        doc.freelancer = freelancer
        doc.assignment_id = None
    doc.assignee_type = assignee_type

    try:
        doc.save()
    except frappe.PermissionError:
        raise
    except frappe.ValidationError as e:
        if type(e) is not frappe.ValidationError:
            raise
        raise InvalidTask(str(e)) from e

    result = {field: doc.get(field) for field in ASSIGNEE_FIELDS}
    result["assignee"] = user_details({doc.assigned_to}).get(doc.assigned_to)
    return result


@frappe.whitelist(methods=["POST"])
@agent_only
def update_task_fields(name: str, values: dict | str) -> dict:
    """Save sidebar edits: priority, reviewer, project (local `project` or `pbt_project_id`),
    milestone and the two dates. Anything else is refused. Saved with doc.save(), so
    HDTask.validate checks every rule (milestone belongs to the project, dates in order,
    users enabled, PBT project re-read from PBT).
    Returns the whole task, or {"access_lost": True} when the edit took away the caller's own access
    (for example a reviewer handing the review to someone else)."""
    changes = parse_json(values, {})
    if not isinstance(changes, dict) or not changes:
        frappe.throw(_("Nothing to change"), exc=InvalidTask)
    unknown = sorted(set(changes) - set(EDITABLE_FIELDS))
    if unknown:
        frappe.throw(_("{0} cannot be changed here").format(", ".join(unknown)), exc=InvalidTask)

    doc = load_for_update(name)
    doc.check_permission("write")
    old_project = doc.project
    old_pbt_project_id = doc.pbt_project_id
    old_milestone_id = doc.milestone_id
    old_assignee_type = doc.assignee_type
    for fieldname, value in changes.items():
        doc.set(fieldname, value if value not in ("", None) else None)

    pbt_context_changed = old_pbt_project_id != doc.pbt_project_id or (
        (old_pbt_project_id or doc.pbt_project_id) and old_project != doc.project
    )
    pbt_milestone_changed = (
        old_milestone_id != doc.milestone_id and bool(old_pbt_project_id or doc.pbt_project_id)
    )
    if pbt_context_changed or (pbt_milestone_changed and old_assignee_type == "PBT Resource"):
        doc.assignment_id = None
        doc.resource_type = None
        doc.resource_code = None
        doc.resource_name = None
        if pbt_context_changed and "milestone_id" not in changes:
            doc.milestone_id = None
            doc.milestone_name = None
        doc.flags.allow_unassigned_pbt_resource = True
    if pbt_context_changed and doc.pbt_project_id:
        doc.assignee_type = "PBT Resource"
        doc.assigned_to = None
        doc.hrms_employee_id = None
        doc.freelancer = None
    elif pbt_context_changed and old_assignee_type == "PBT Resource":
        doc.assignee_type = "Employee"
        doc.assigned_to = None
        doc.hrms_employee_id = None

    try:
        doc.save()
    except frappe.PermissionError:
        raise
    except frappe.ValidationError as e:
        if type(e) is not frappe.ValidationError:
            raise
        raise InvalidTask(str(e)) from e

    if not frappe.has_permission(DOCTYPE, "read", doc=name):
        return {"name": name, "access_lost": True}
    return get_task(name)


@frappe.whitelist(methods=["POST"])
@agent_only
def bulk_update_status(
    names: list | str, status: str, reason: str | None = None
) -> dict:
    return run_bulk(names, lambda doc: apply_status(doc, status, reason))


def run_bulk(names: list | str, action) -> dict:
    """Run `action` per task so one rejected task never blocks the rest."""
    result = {"updated": [], "failed": []}
    for name in parse_json(names, []):
        frappe.db.savepoint("hd_task_bulk")
        try:
            action(load_for_update(name))
            result["updated"].append(name)
        except Exception as e:
            frappe.db.rollback(save_point="hd_task_bulk")
            result["failed"].append({"name": name, "error": str(e)})
    return result
