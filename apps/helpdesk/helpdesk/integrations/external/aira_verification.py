"""Hourly check of every Confirmed AIRA link (Phase 3 of the AIRA identity linking, 2026-12-24).

A Confirmed link stays Confirmed only while AIRA still lists, under the confirmed employee id, exactly one active
record whose email matches the stored fingerprint, and no other active employee has that email. Otherwise the link
is paused (the id, fingerprint and confirmation are kept, access stops, the agent's Project Budgeting tasks go back
to managers) until an Agent Manager confirms it again. Nothing here ever confirms, relinks or changes an id or a
fingerprint, and a paused link never comes back by itself.

Reasons, from the strongest evidence:
- id_changed: the confirmed email is now listed under another id (the id was corrected, and perhaps reused);
- conflict: the id is listed twice with different details, or another active employee has the same email;
- inactive: the id is listed as inactive;
- email_changed: the id's email no longer matches the fingerprint, or the fingerprint cannot be checked (missing, or
  taken with another site encryption key);
- missing: the id is absent from two complete reads in a row. The first complete read alone never pauses for
  absence, because a record can shift between pages while AIRA's list changes; exactly one more complete read is
  made, and an error, a redirect, a missing page or an empty list in it is not evidence of anything.
Logs hold counts only, never emails, fingerprints, names or employee ids.
"""

import frappe

from helpdesk.integrations.external.aira_link import (
    email_fingerprint,
    fingerprint_key,
    is_fingerprint,
    normalize_email,
)
from helpdesk.integrations.external.client import ExternalAPIError

CONFIRMED = "Confirmed"
PAUSED = "Paused"
REASON_PREFIX = "Paused automatically by the hourly AIRA check: "
REASONS = {
    "id_changed": "AIRA now lists this person under a different employee ID.",
    "conflict": "AIRA lists conflicting records for this employee.",
    "inactive": "AIRA lists this employee as inactive.",
    "email_changed": "the employee's email in AIRA no longer matches the confirmed email, or could not be verified.",
    "missing": "AIRA did not list this employee in two complete reads.",
}


class DirectoryIndex:
    """One complete AIRA read, indexed for the checks. Fingerprints are computed once per read."""

    def __init__(self, rows: list[dict], key: bytes):
        self.by_id = {}
        self.ids_by_fingerprint = {}
        self.active_ids_by_email = {}
        for row in rows:
            self.by_id.setdefault(row["employee_id"], []).append(row)
            email = normalize_email(row["email"])
            if not email:
                continue
            self.ids_by_fingerprint.setdefault(email_fingerprint(email, key), set()).add(row["employee_id"])
            if row["is_active"]:
                self.active_ids_by_email.setdefault(email, set()).add(row["employee_id"])


def check_link(employee_id: str, fingerprint: str | None, index: DirectoryIndex, key: bytes) -> str | None:
    """The reason to pause this link according to one complete read, "missing" when the id is absent and nothing
    else shows the person, or None when AIRA still backs it."""
    known = is_fingerprint(fingerprint)
    elsewhere = known and bool(index.ids_by_fingerprint.get(fingerprint, set()) - {employee_id})
    records = index.by_id.get(employee_id)
    if not records:
        return "id_changed" if elsewhere else "missing"
    if len({(normalize_email(r["email"]), r["is_active"]) for r in records}) > 1:
        return "conflict"
    record = records[0]
    if not record["is_active"]:
        return "inactive"
    email = normalize_email(record["email"])
    if not known or not email or email_fingerprint(email, key) != fingerprint:
        return "id_changed" if elsewhere else "email_changed"
    if index.active_ids_by_email.get(email, set()) - {employee_id}:
        return "conflict"
    return None


def verify_confirmed_links(rows: list[dict], read_again) -> dict:
    """Check every Confirmed link (active agent or not, so a reactivated agent is never let back in on stale data)
    against `rows`, one complete, non-empty read. `read_again()` is called at most once, only if a confirmed id is
    absent from `rows`. Returns counts."""
    stats = {"checked": 0, "kept": 0, "paused": 0, "missing_first_read": 0, "second_read": "not needed"}
    stats.update({reason: 0 for reason in REASONS})
    agents = frappe.get_all(
        "HD Agent",
        filters={"aira_link_status": CONFIRMED},
        fields=["name", "aira_employee_id", "aira_email_fingerprint"],
    )
    stats["checked"] = len(agents)
    if not agents:
        return stats
    key = fingerprint_key()
    first = DirectoryIndex(rows, key)
    decisions = {a.name: check_link(a.aira_employee_id, a.aira_email_fingerprint, first, key) for a in agents}
    missing = [a for a in agents if decisions[a.name] == "missing"]
    stats["missing_first_read"] = len(missing)
    if missing:
        second_rows = None
        try:
            second_rows = read_again()
        except ExternalAPIError:
            pass
        if second_rows:
            stats["second_read"] = "complete"
            second = DirectoryIndex(second_rows, key)
            for agent in missing:
                decisions[agent.name] = check_link(agent.aira_employee_id, agent.aira_email_fingerprint, second, key)
        else:
            # No evidence either way: keep them as they are until the next hourly check.
            stats["second_read"] = "failed"
            for agent in missing:
                decisions[agent.name] = None
    for agent in agents:
        reason = decisions[agent.name]
        if reason and pause_link(agent, reason):
            stats["paused"] += 1
            stats[reason] += 1
        elif not reason:
            stats["kept"] += 1
    return stats


def pause_link(agent, reason: str) -> bool:
    """Pause one link, unless a manager changed it since it was read. Keeps the id, fingerprint and confirmation."""
    doc = frappe.get_doc("HD Agent", agent.name)
    if (
        doc.aira_link_status != CONFIRMED
        or doc.aira_employee_id != agent.aira_employee_id
        or (doc.aira_email_fingerprint or None) != (agent.aira_email_fingerprint or None)
    ):
        return False
    doc.aira_link_status = PAUSED
    doc.aira_pause_reason = REASON_PREFIX + REASONS[reason]
    doc.flags.from_aira_verification = True
    doc.save(ignore_permissions=True)
    return True


def report(stats: dict) -> None:
    """One counts-only Error Log when a link was paused or the second read failed."""
    if not stats["paused"] and stats["second_read"] != "failed":
        return
    second = {
        "not needed": "no second read was needed",
        "complete": "a second complete read was made",
        "failed": "the second read failed, so links missing from the first read were kept until the next check",
    }[stats["second_read"]]
    frappe.log_error(
        title="AIRA link check: links paused" if stats["paused"] else "AIRA link check: second read failed",
        message=f"{stats['checked']} confirmed AIRA links checked, {stats['paused']} paused "
        f"({stats['id_changed']} employee ID changed, {stats['email_changed']} email changed or could not be "
        f"verified, {stats['inactive']} inactive, {stats['conflict']} conflicting records, {stats['missing']} missing "
        f"from two complete reads). {stats['missing_first_read']} were missing from the first read; {second}. "
        "Paused links grant nothing until an Agent Manager confirms them again.",
    )
