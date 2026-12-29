"""Employee sign-up, an employee's own Project Budgeting tasks, and the Super Admin's Employee Requests screen.
The rules live in helpdesk.integrations.external.employee_access."""

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import validate_email_address
from frappe.utils.html_utils import sanitize_html

from helpdesk.integrations.external import employee_access, hrms
from helpdesk.integrations.external.client import ExternalAPIError

SIGNUP_LIMIT_PER_HOUR = 10
MAX_NAME_LENGTH = 80
# Portal Settings' default role is added to every sign-up; an employee does not become a Helpdesk customer by signing up.
CUSTOMER_ROLES = ("HD Customer", "HD Customer Manager")
TASK_LIST_FIELDS = [
    "name",
    "subject",
    "status",
    "priority",
    "pbt_project_name",
    "pbt_milestone_name",
    "start_date",
    "due_date",
    "pbt_allocated_hours",
    "pbt_consumed_hours",
    "modified",
]


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=SIGNUP_LIMIT_PER_HOUR, seconds=60 * 60)
def sign_up(email: str, full_name: str, redirect_to: str = "") -> tuple[int, str]:
    """The login page's own "Sign up" (it overrides `frappe.core.doctype.user.user.sign_up`, see hooks.py).
    Frappe creates the Website User and emails the set-password link; a new account is then registered as an
    employee request, checked against AIRA at first login. The answer is Frappe's own, so the login page shows its
    usual messages. `redirect_to` is ignored: after setting a password the employee lands on their tasks."""
    if frappe.utils.cint(frappe.get_website_settings("disable_signup")):
        frappe.throw(_("Sign-up is not available"), frappe.PermissionError)
    email = (email or "").strip().lower()
    full_name = " ".join((full_name or "").split())
    if not full_name or len(full_name) > MAX_NAME_LENGTH:
        frappe.throw(_("Enter your full name"), frappe.ValidationError)
    if not validate_email_address(email):
        frappe.throw(_("Enter a valid email address"), frappe.ValidationError)

    from frappe.core.doctype.user.user import sign_up as frappe_sign_up

    existed = bool(frappe.db.exists("User", email))
    result = frappe_sign_up(email=email, full_name=full_name, redirect_to="")
    if not existed and frappe.db.exists("User", email):
        drop_customer_roles(email)
        employee_access.register(email, full_name)
    return result


def drop_customer_roles(user: str) -> None:
    frappe.db.delete("Has Role", {"parent": user, "parenttype": "User", "role": ["in", CUSTOMER_ROLES]})
    frappe.clear_cache(user=user)


def require_employee() -> str:
    if employee_access.ROLE not in frappe.get_roles():
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    return frappe.session.user


@frappe.whitelist(methods=["GET"])
def get_my_status() -> dict:
    user = require_employee()
    row = frappe.db.get_value(
        employee_access.DOCTYPE, user, ["status", "aira_employee_name"], as_dict=True
    )
    return {"status": row.status if row else None, "employee_name": row.aira_employee_name if row else None}


def my_task_filters(employee_id: str) -> dict:
    return {"pbt_task_id": ["is", "set"], "hrms_employee_id": employee_id}


@frappe.whitelist(methods=["GET"])
def get_my_tasks() -> list[dict]:
    """The caller's own synced tasks, read-only. The filter on the Approved employee id is the access check, so the
    read itself ignores HD Task permissions (an employee holds none)."""
    require_employee()
    employee_id = employee_access.approved_employee_id()
    if not employee_id:
        return []
    return frappe.get_all(
        "HD Task",
        filters=my_task_filters(employee_id),
        fields=TASK_LIST_FIELDS,
        order_by="due_date asc, creation desc",
        limit_page_length=500,
    )


@frappe.whitelist(methods=["GET"])
def get_my_task(name: str) -> dict:
    require_employee()
    employee_id = employee_access.approved_employee_id()
    rows = (
        frappe.get_all(
            "HD Task",
            filters={**my_task_filters(employee_id), "name": name},
            fields=[*TASK_LIST_FIELDS, "description", "pbt_task_status", "pbt_removed_on"],
            limit_page_length=1,
        )
        if employee_id and isinstance(name, str)
        else []
    )
    if not rows:
        # The same answer for a task that does not exist and one that is someone else's.
        frappe.throw(_("Task not found"), frappe.DoesNotExistError)
    task = rows[0]
    task["description"] = sanitize_html(task.description or "")
    return task


@frappe.whitelist(methods=["GET"])
def get_requests(status: str | None = None) -> list[dict]:
    employee_access.require_super_admin()
    filters = {"status": status} if status else {}
    names = frappe.get_all(
        employee_access.DOCTYPE, filters=filters, pluck="name", order_by="creation desc", limit_page_length=500
    )
    return [employee_access.summary(frappe.get_doc(employee_access.DOCTYPE, n)) for n in names]


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=30, seconds=60 * 60)
def get_aira_employees() -> dict:
    """Super Admin's AIRA Employees screen (owner decision, 2026-12-29): every active AIRA employee with their
    Helpdesk account state and synced task count. One read-only AIRA list call, cached for a few minutes by
    hrms.get_employees; nothing is created or changed."""
    employee_access.require_super_admin()
    try:
        employees = hrms.get_employees()
    except ExternalAPIError:
        frappe.throw(_("AIRA could not be reached. Try again in a few minutes."))

    requests = frappe.get_all(
        employee_access.DOCTYPE, fields=["name", "user", "status", "aira_employee_id"], limit_page_length=0
    )
    by_id = {r.aira_employee_id: r for r in requests if r.aira_employee_id}
    by_email = {(r.user or "").lower(): r for r in requests}
    users = {
        u.name.lower(): u
        for u in frappe.get_all("User", fields=["name", "enabled"], filters={"user_type": ["!=", ""]}, limit_page_length=0)
    }
    tasks = dict(
        frappe.db.sql(
            """select hrms_employee_id, count(*) from `tabHD Task`
            where ifnull(pbt_task_id, '') != '' and ifnull(hrms_employee_id, '') != '' group by hrms_employee_id"""
        )
    )
    rows = []
    for e in employees:
        email = (e.get("email") or "").lower()
        request = by_id.get(e["employee_id"]) or by_email.get(email)
        if request:
            account = request.status
        elif email in users:
            account = "Has another account"
        else:
            account = "No Helpdesk account"
        rows.append(
            {
                "employee_id": e["employee_id"],
                "employee_name": e.get("employee_name"),
                "email": e.get("email"),
                "department": e.get("department"),
                "designation": e.get("designation"),
                "account": account,
                "user": request.user if request else None,
                "tasks": tasks.get(e["employee_id"], 0),
            }
        )
    rows.sort(key=lambda r: (r["employee_name"] or "").lower())
    return {"employees": rows, "total": len(rows)}


@frappe.whitelist(methods=["GET"])
def get_task_employees() -> list[dict]:
    """The employee ids that appear on synced tasks, to choose from when approving. Read locally: no AIRA call."""
    employee_access.require_super_admin()
    return frappe.db.sql(
        """select hrms_employee_id as employee_id, max(hrms_employee_name) as employee_name, count(*) as tasks
        from `tabHD Task` where ifnull(pbt_task_id, '') != '' and ifnull(hrms_employee_id, '') != ''
        group by hrms_employee_id order by employee_name""",
        as_dict=True,
    )


@frappe.whitelist(methods=["POST"])
def approve(name: str, employee_id: str, note: str = "") -> dict:
    return employee_access.approve(name, employee_id, note)


@frappe.whitelist(methods=["POST"])
def reject(name: str, note: str = "") -> dict:
    return employee_access.reject(name, note)
