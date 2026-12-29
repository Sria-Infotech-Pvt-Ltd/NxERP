"""Employees see their own Project Budgeting tasks in Helpdesk (owner decision, 2026-12-29).

1. Sign-up (`register`): a person uses "Sign up" on the login page. Frappe creates a Website User and emails the
   set-password link: clicking it is the email confirmation. One HD Employee Access record is created for a new
   account only, so nobody can claim an account that already exists.
2. First login (`on_login`): Helpdesk reads AIRA's active employees once and compares the email.
   - exactly one active employee with that email: Approved at once, with that employee's id;
   - none, several, or AIRA unreachable: Waiting for approval; Super Admins are notified.
   Either way the person gets the HD Employee role (portal only: no Desk, no agent rights, no tickets), so they can
   see their status; tasks are shown only once the record is Approved.
3. A Super Admin approves (choosing the employee id) or rejects on Settings -> Employee Requests. Rejecting removes
   the role. No AIRA call is made for a decision.

Nothing here assigns a task or changes one: an employee's tasks are the synced tasks whose `hrms_employee_id` is the
id on their Approved record (helpdesk.api.employee_access.get_my_tasks)."""

import frappe
from frappe import _
from frappe.utils import now_datetime, strip_html

from helpdesk.helpdesk.doctype.hd_task.hd_task import can_access_pbt_tasks
from helpdesk.integrations.external import hrms
from helpdesk.integrations.external.client import ExternalAPIError

DOCTYPE = "HD Employee Access"
ROLE = "HD Employee"
WAITING_FIRST_LOGIN = "Waiting for first login"
WAITING_APPROVAL = "Waiting for approval"
APPROVED = "Approved"
REJECTED = "Rejected"
MATCHED, NOT_MATCHED, CHECK_FAILED = "Matched", "Not matched", "Check failed"
# An approved employee works in the agent screens, limited to their own work (helpdesk.employee_scope).
AGENT_ROLE = "Agent"
NOTE_MAX = 500
EMPLOYEE_ID_MAX = 64


def register(user: str, full_name: str) -> None:
    """Called right after Frappe's sign_up created `user`."""
    if frappe.db.exists(DOCTYPE, user):
        return
    frappe.get_doc(
        {"doctype": DOCTYPE, "user": user, "full_name": full_name, "status": WAITING_FIRST_LOGIN}
    ).insert(ignore_permissions=True)


def on_login(login_manager=None) -> None:
    """`on_session_creation` hook. Never blocks a login: any unexpected error is logged and the login goes on."""
    user = getattr(login_manager, "user", None) or frappe.session.user
    if not user or user in ("Guest", "Administrator") or not frappe.db.exists(DOCTYPE, user):
        return
    try:
        doc = frappe.get_doc(DOCTYPE, user)
        if doc.status == WAITING_FIRST_LOGIN or (doc.status == WAITING_APPROVAL and doc.aira_match == CHECK_FAILED):
            check_against_aira(doc)
        elif doc.status == APPROVED:
            # No AIRA call: an employee approved before the agent screens existed gets them at their next login.
            open_agent_screens(doc)
    except Exception:
        frappe.log_error(title="Employee access check failed")


def check_against_aira(doc) -> None:
    email = (frappe.db.get_value("User", doc.user, "email") or doc.user).strip().lower()
    try:
        matches = [e for e in hrms.get_employees() if (e.get("email") or "").lower() == email]
    except ExternalAPIError:
        matches = None

    doc.checked_on = now_datetime()
    if matches and len(matches) == 1:
        doc.aira_match = MATCHED
        doc.aira_employee_id = matches[0]["employee_id"]
        doc.aira_employee_name = matches[0].get("employee_name")
        doc.status = APPROVED
        doc.note = _("Approved automatically: the email matches one active AIRA employee.")
    else:
        doc.aira_match = CHECK_FAILED if matches is None else NOT_MATCHED
        doc.status = WAITING_APPROVAL
    save(doc)
    grant_role(doc.user)
    if doc.status == APPROVED:
        open_agent_screens(doc)
    if doc.status == WAITING_APPROVAL:
        notify_super_admins(doc)


def require_super_admin() -> None:
    if not can_access_pbt_tasks(frappe.session.user):
        frappe.throw(_("Only a Super Admin can decide employee requests"), frappe.PermissionError)


def approve(name: str, employee_id: str, note: str = "") -> dict:
    require_super_admin()
    doc = get_request(name)
    employee_id = str(employee_id or "").strip()
    if not employee_id or len(employee_id) > EMPLOYEE_ID_MAX or not all(c.isalnum() or c in "-_." for c in employee_id):
        frappe.throw(_("Enter a valid AIRA employee ID"), frappe.ValidationError)
    if doc.aira_employee_id != employee_id:
        doc.aira_employee_name = employee_name_from_tasks(employee_id)
    doc.aira_employee_id = employee_id
    decide(doc, APPROVED, note)
    grant_role(doc.user)
    open_agent_screens(doc)
    return summary(doc)


def reject(name: str, note: str = "") -> dict:
    require_super_admin()
    doc = get_request(name)
    decide(doc, REJECTED, note)
    close_agent_screens(doc.user)
    revoke_role(doc.user)
    return summary(doc)


def get_request(name: str):
    if not isinstance(name, str) or not frappe.db.exists(DOCTYPE, name):
        frappe.throw(_("Request not found"), frappe.DoesNotExistError)
    return frappe.get_doc(DOCTYPE, name)


def decide(doc, status: str, note: str) -> None:
    note = strip_html(note or "").strip()
    if len(note) > NOTE_MAX:
        frappe.throw(_("A note is at most {0} characters").format(NOTE_MAX), frappe.ValidationError)
    doc.status = status
    doc.decided_by = frappe.session.user
    doc.decided_on = now_datetime()
    doc.note = note or None
    save(doc)


def save(doc) -> None:
    doc.flags.ignore_permissions = True
    doc.save()


def grant_role(user: str) -> None:
    """A system action: at first login it runs as the employee, who may not write their own roles (Frappe would
    silently reset the field), so the save ignores permissions. Only this one portal role is ever added."""
    if ROLE in frappe.get_roles(user):
        return
    doc = frappe.get_doc("User", user)
    doc.flags.ignore_permissions = True
    doc.add_roles(ROLE)


def revoke_role(user: str) -> None:
    if ROLE not in frappe.get_roles(user):
        return
    doc = frappe.get_doc("User", user)
    doc.flags.ignore_permissions = True
    doc.remove_roles(ROLE)


def open_agent_screens(doc) -> None:
    """System action for an Approved employee: an active HD Agent record and the Agent role, so Helpdesk shows them
    its agent screens. What they may see there is limited by helpdesk.employee_scope. An earlier, deactivated agent
    record of the same user is switched back on (HDAgent.protect_active_flag guards only manual edits)."""
    user = doc.user
    if frappe.db.exists("HD Agent", user):
        if not frappe.db.get_value("HD Agent", user, "is_active"):
            frappe.db.set_value("HD Agent", user, "is_active", 1)
    else:
        frappe.get_doc(
            {
                "doctype": "HD Agent",
                "user": user,
                "agent_name": doc.full_name or frappe.db.get_value("User", user, "full_name") or user,
                "is_active": 1,
            }
        ).insert(ignore_permissions=True)
    if AGENT_ROLE not in frappe.get_roles(user):
        user_doc = frappe.get_doc("User", user)
        user_doc.flags.ignore_permissions = True
        user_doc.add_roles(AGENT_ROLE)


def close_agent_screens(user: str) -> None:
    """On rejection or removal: the agent record is switched off (never deleted) and the Agent role removed."""
    if frappe.db.get_value("HD Agent", user, "is_active"):
        frappe.db.set_value("HD Agent", user, "is_active", 0)
    if AGENT_ROLE in frappe.get_roles(user):
        user_doc = frappe.get_doc("User", user)
        user_doc.flags.ignore_permissions = True
        user_doc.remove_roles(AGENT_ROLE)


def approved_employee_id(user: str | None = None) -> str | None:
    """The AIRA employee id whose tasks `user` may see, or None."""
    user = user or frappe.session.user
    if ROLE not in frappe.get_roles(user):
        return None
    row = frappe.db.get_value(DOCTYPE, user, ["status", "aira_employee_id"], as_dict=True)
    return row.aira_employee_id if row and row.status == APPROVED and row.aira_employee_id else None


def employee_name_from_tasks(employee_id: str) -> str | None:
    return frappe.db.get_value(
        "HD Task", {"pbt_task_id": ["is", "set"], "hrms_employee_id": employee_id}, "hrms_employee_name"
    )


def notify_super_admins(doc) -> None:
    """A bell notification for every enabled System Manager (Administrator included)."""
    users = set(
        frappe.get_all(
            "Has Role", filters={"role": "System Manager", "parenttype": "User"}, pluck="parent"
        )
    ) | {"Administrator"}
    enabled = frappe.get_all("User", filters={"name": ["in", list(users)], "enabled": 1}, pluck="name")
    subject = _("Employee waiting for approval: {0}").format(frappe.bold(doc.full_name or doc.user))
    for user in enabled:
        frappe.get_doc(
            {
                "doctype": "Notification Log",
                "for_user": user,
                "type": "Alert",
                "subject": subject,
                "document_type": DOCTYPE,
                "document_name": doc.name,
                "from_user": "Administrator",
            }
        ).insert(ignore_permissions=True)


def summary(doc) -> dict:
    return {
        field: doc.get(field)
        for field in (
            "name", "user", "full_name", "status", "aira_match", "aira_employee_id", "aira_employee_name",
            "checked_on", "decided_by", "decided_on", "note", "creation",
        )
    }
