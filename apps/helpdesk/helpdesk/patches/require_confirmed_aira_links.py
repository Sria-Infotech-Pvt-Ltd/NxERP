import frappe

from helpdesk.integrations.external.pbt_task_sync import reassign_tasks

OLD_MISSING_RUNS_KEY = "hd_aira_missing_runs"


def execute():
    """AIRA links now grant access only once an Agent Manager confirms them. An AIRA Employee ID set before (by
    the hourly email match or by hand) was never confirmed: keep it as the agent's suggestion, so a manager can
    confirm it, and take away the tasks it granted. Who set it and when stay in `aira_mapping_source` and
    `aira_mapped_on`, and the change is recorded in the agent's version history. No confirmation and no email
    fingerprint is filled in. Confirmed and Paused links are left alone, so running this again changes nothing."""
    if not frappe.db.table_exists("HD Agent") or not frappe.db.has_column("HD Agent", "aira_link_status"):
        return
    agents = frappe.get_all(
        "HD Agent",
        filters={"aira_employee_id": ["is", "set"], "aira_link_status": ["not in", ["Confirmed", "Paused"]]},
        pluck="name",
    )
    for name in agents:
        doc = frappe.get_doc("HD Agent", name)
        old_id = doc.aira_employee_id
        doc.aira_suggested_employee_id = doc.aira_suggested_employee_id or old_id
        doc.aira_employee_id = None
        doc.aira_link_status = "Suggested"
        doc.flags.from_aira_link_upgrade = True
        doc.flags.skip_pbt_reassign = True
        doc.save(ignore_permissions=True, ignore_version=False)  # keep the change in the version history
        reassign_tasks(employee_ids=[old_id], user=doc.user)

    frappe.db.sql(
        "update `tabHD Agent` set aira_link_status = 'Not linked' "
        "where ifnull(aira_link_status, '') = '' and ifnull(aira_employee_id, '') = ''"
    )
    # Kept only by the earlier matching, which cleared an id after it was missing for several runs.
    frappe.db.delete("DefaultValue", {"parent": "__default", "defkey": OLD_MISSING_RUNS_KEY})
