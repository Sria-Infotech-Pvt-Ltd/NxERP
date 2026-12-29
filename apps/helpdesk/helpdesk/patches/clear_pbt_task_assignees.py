import frappe


def execute():
    """Project Budgeting tasks are managed by Helpdesk administrators only (2026-12-28): none is given to an agent
    any more. Clear `assigned_to` on synced tasks that still have one; the PBT assignee stays in pbt_assignee_* and
    hrms_employee_*, and comments, files and the version history are kept. Saved through the sync's own path, so
    the read-only guard is respected. Tasks already unassigned are skipped, so running this again changes nothing."""
    if not frappe.db.table_exists("HD Task") or not frappe.db.has_column("HD Task", "pbt_task_id"):
        return
    names = frappe.get_all(
        "HD Task", filters={"pbt_task_id": ["is", "set"], "assigned_to": ["is", "set"]}, pluck="name"
    )
    for name in names:
        doc = frappe.get_doc("HD Task", name)
        doc.flags.from_pbt_sync = True
        doc.flags.ignore_permissions = True
        doc.save(ignore_version=False)  # HDTask.set_default_assignee empties assigned_to; keep it in the history
