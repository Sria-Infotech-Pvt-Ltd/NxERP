"""Suggest an AIRA employee ID for Help Desk agents from AIRA HRMS by matching emails (case-insensitive), hourly.

Project Budgeting names a task's assignee by AIRA employee id only. AIRA confirmed (2026-12-23) that an employee
id is not permanent (an AIRA administrator can correct it and an old id can be given to someone else later) and
that an email can change, so neither alone may link a person: an Agent Manager confirms every link on the
HD Agent, and only a Confirmed link of an active agent receives tasks. Since 2026-12-24 the same hourly job first
checks every Confirmed link against the same AIRA read and pauses any that AIRA no longer backs
(aira_verification). This match only suggests:
- only an active agent whose AIRA Link Status is Not linked gets a suggestion, and only when exactly one active
  AIRA employee has the user's email; it never writes `aira_employee_id` and never touches a Suggested,
  Confirmed or Paused link (a suggestion already shown to a manager, for example one kept from an earlier
  hand-set id, is theirs to accept or reject);
- two active AIRA employees sharing an email suggest nobody (ambiguous), and an id already confirmed for another
  agent is never suggested (conflict);
- nothing changes unless the whole employee list was read, and nothing changes when AIRA answers with an empty
  list (logged for an administrator instead);
- the review log holds counts only, never emails, names or ids: agents awaiting confirmation, confirmed links
  AIRA no longer backs (same id, active, same email), ambiguous and conflicting matches, and active agents
  with no link and no suggestion.
"""

import json

import frappe
from frappe.utils.file_lock import LockTimeoutError
from frappe.utils.synchronization import filelock

from helpdesk.integrations.external import aira_verification, hrms, pbt_task_sync
from helpdesk.integrations.external.client import ExternalAPIError

NOT_LINKED = "Not linked"
SUGGESTED = "Suggested"
CONFIRMED = "Confirmed"
PAUSED = "Paused"
REVIEW_KEY = "hd_aira_review_counts"
# One hourly run at a time; a run that finds another one still going does nothing.
LOCK_NAME = "helpdesk_aira_hourly"
REVIEW_COUNTS = ("awaiting_confirmation", "confirmed_review", "ambiguous", "conflicts", "unmatched_active")


def sync_aira_employee_ids():
    """The hourly job registered in hooks.py. Deliberately does nothing and never contacts AIRA (owner decision
    2026-12-28: Helpdesk administrators manage Project Budgeting tasks, without employee agents or AIRA links). It
    stays registered so `bench migrate` keeps its Scheduled Job Type record; starting the scheduler changes nothing."""
    return None


def run_hourly_job():
    """The former hourly job, no longer scheduled. Does nothing unless the Project Budgeting task sync is switched on,
    and nothing while a previous run still holds the lock. Reads AIRA's whole list once, checks every Confirmed link
    against it (aira_verification), then suggests ids to unlinked agents from the same read."""
    if not pbt_task_sync.is_enabled():
        return
    try:
        with filelock(LOCK_NAME, timeout=1):
            run_hourly()
    except LockTimeoutError:
        return


def run_hourly() -> dict | None:
    try:
        rows = hrms.read_directory_rows()
    except ExternalAPIError as e:
        frappe.log_error(title="AIRA employee matching failed", message=e.message)
        return None
    if not rows:
        frappe.log_error(
            title="AIRA employee matching skipped: empty employee list",
            message="AIRA answered successfully but listed no employees, so no AIRA link was checked, paused or "
            "suggested. Check the AIRA employee API and its key before the next hourly run.",
        )
        return None
    verification = aira_verification.verify_confirmed_links(rows, hrms.read_directory_rows)
    aira_verification.report(verification)
    stats = run_matching(directory=dedupe(rows))
    report_review_counts(stats)
    return {"verification": verification, "matching": stats}


def dedupe(rows: list[dict]) -> list[dict]:
    """One row per employee id, the last one listed winning, as hrms.get_employee_directory returns them."""
    return list({row["employee_id"]: row for row in rows}.values())


def report_review_counts(stats: dict) -> None:
    """Log the agents that need a manager's attention, as counts only (never names, emails or ids). The same counts
    are logged once, not every hour; a change in any count logs again."""
    counts = {key: stats[key] for key in REVIEW_COUNTS}
    if json.dumps(counts, sort_keys=True) == pbt_task_sync.read_state(REVIEW_KEY):
        return
    pbt_task_sync.write_state(REVIEW_KEY, json.dumps(counts, sort_keys=True))
    if not any(counts.values()):
        return
    frappe.log_error(
        title="AIRA employee matching: agents need review",
        message=f"{counts['awaiting_confirmation']} agents with a suggested AIRA employee ID awaiting an Agent "
        f"Manager's confirmation, "
        f"{counts['confirmed_review']} with a confirmed AIRA link that AIRA no longer lists as active with their "
        f"email, "
        f"{counts['unmatched_active']} active agents with no link and no AIRA employee for their email, "
        f"{counts['ambiguous']} with an email shared by several AIRA employees, "
        f"{counts['conflicts']} whose matching AIRA ID is confirmed for another agent.",
    )


def run_matching(directory: list[dict] | None = None) -> dict:
    """Suggest ids to unlinked agents, from `directory` (one row per id) or a fresh read. Returns counts;
    `empty_list` means nothing was changed."""
    stats = {
        "suggested": 0,
        "unchanged": 0,
        "awaiting_confirmation": 0,
        "confirmed": 0,
        "confirmed_review": 0,
        "paused": 0,
        "unmatched": 0,
        "ambiguous": 0,
        "conflicts": 0,
        "unmatched_active": 0,
        "empty_list": False,
    }
    if directory is None:
        directory = hrms.get_employee_directory()
    if not directory:
        return {**stats, "empty_list": True}
    by_email = employees_by_email(directory)
    by_id = {e["employee_id"]: e for e in directory}
    agents = frappe.get_all(
        "HD Agent", fields=["name", "user", "is_active", "aira_employee_id", "aira_link_status"]
    )
    emails = user_emails([a.user for a in agents])
    held_ids = {a.aira_employee_id for a in agents if a.aira_employee_id}
    for agent in agents:
        status = agent.aira_link_status or NOT_LINKED
        email = emails.get(agent.user)
        if status == CONFIRMED:
            stats["confirmed"] += 1
            record = by_id.get(agent.aira_employee_id)
            if not (record and record["is_active"] and (record["email"] or "").strip().lower() == email):
                stats["confirmed_review"] += 1
            continue
        if status == PAUSED:
            stats["paused"] += 1
            continue
        if status == SUGGESTED:
            stats["awaiting_confirmation"] += 1
            continue
        if not agent.is_active:
            continue
        matches = by_email.get(email, [])
        if len(matches) > 1:
            stats["ambiguous"] += 1
        elif matches and matches[0] in held_ids:
            stats["conflicts"] += 1
        elif matches:
            suggest(agent.name, matches[0])
            stats["suggested"] += 1
            stats["awaiting_confirmation"] += 1
            continue
        else:
            stats["unmatched"] += 1
            stats["unmatched_active"] += 1
        stats["unchanged"] += 1
    return stats


def employees_by_email(directory: list[dict]) -> dict[str, list[str]]:
    """{lowercased email: [ids of active employees with it]}. Inactive employees are left out."""
    by_email = {}
    for employee in directory:
        if employee["is_active"] and employee["email"]:
            ids = by_email.setdefault(employee["email"].strip().lower(), [])
            if employee["employee_id"] not in ids:
                ids.append(employee["employee_id"])
    return by_email


def user_emails(users: list[str]) -> dict[str, str]:
    rows = frappe.get_all("User", filters={"name": ["in", users or [""]]}, fields=["name", "email"])
    return {row.name: (row.email or "").strip().lower() for row in rows if row.email}


def suggest(agent: str, employee_id: str) -> None:
    """Show `employee_id` to an Agent Manager as a candidate. Grants nothing until a manager confirms it."""
    doc = frappe.get_doc("HD Agent", agent)
    doc.aira_suggested_employee_id = employee_id
    doc.aira_link_status = SUGGESTED
    doc.flags.from_aira_matching = True
    doc.save(ignore_permissions=True)
