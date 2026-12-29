"""Who is a limited employee (owner decision, 2026-12-29).

An approved employee works in the agent screens (Dashboard, Tickets, Knowledge Base, Customers, Contacts, Tasks) but
sees only their own work: tickets assigned to them, their own Helpdesk tasks and their own Project Budgeting tasks.
Knowledge Base, Customers and Contacts are read-only for them, and Settings is not shown. The permission hooks that
enforce this ask the helpers below. This module imports nothing from Helpdesk, so any doctype can use it.
"""

import frappe

EMPLOYEE_ROLE = "HD Employee"
ACCESS_DOCTYPE = "HD Employee Access"
APPROVED = "Approved"
# A user holding one of these is never limited as an employee.
ELEVATED_ROLES = {"System Manager", "Agent Manager"}
READ_PTYPES = (None, "read", "select", "report", "export", "print", "email")


def is_restricted_employee(user: str | None = None) -> bool:
    user = user or frappe.session.user
    if user in ("Administrator", "Guest"):
        return False
    roles = set(frappe.get_roles(user))
    return EMPLOYEE_ROLE in roles and not (ELEVATED_ROLES & roles)


def approved_employee_id(user: str | None = None) -> str | None:
    """The AIRA employee id of an Approved employee, else None."""
    user = user or frappe.session.user
    row = frappe.db.get_value(ACCESS_DOCTYPE, user, ["status", "aira_employee_id"], as_dict=True)
    if row and row.status == APPROVED and row.aira_employee_id:
        return row.aira_employee_id
    return None


def refuse_restricted_employee(user: str | None = None) -> None:
    """For endpoints that change shared data (Knowledge Base, Contacts) or reach external systems."""
    if is_restricted_employee(user):
        frappe.throw(frappe._("Not permitted"), frappe.PermissionError)


def read_only_for_employees(doc=None, ptype=None, user=None, debug=False) -> bool:
    """has_permission hook: an employee may read, never change. Everyone else is left to the usual rules."""
    if ptype in READ_PTYPES:
        return True
    return not is_restricted_employee(user)
