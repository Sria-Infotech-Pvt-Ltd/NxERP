"""Confirming an agent's AIRA link (Phase 2 of the AIRA identity linking, 2026-12-23).

AIRA employee ids are not permanent and emails can change, so a link is made only by an Agent Manager, here, after
reading AIRA afresh: the id must be listed exactly once, active, with a usable email that no other active employee
shares, and AIRA's detail record must agree. The AIRA email is then kept only as a keyed one-way fingerprint
(`email_fingerprint`), so a later email change can be noticed without storing the email. Nothing here returns,
logs or stores the email itself, and the fingerprint never leaves the server.
"""

import hashlib
import hmac
import re
import unicodedata

import frappe
from frappe import _
from frappe.utils import cint, now_datetime
from frappe.utils.password import get_encryption_key

from helpdesk.integrations.external import hrms
from helpdesk.integrations.external.client import ExternalAPIError
from helpdesk.utils import is_agent_manager

CONFIRMED = "Confirmed"
PAUSED = "Paused"
NOT_LINKED = "Not linked"
FINGERPRINT_VERSION = "v1"
# Kept apart from every other use of the site's encryption key.
FINGERPRINT_CONTEXT = b"helpdesk:aira-email-fingerprint:v1"
FINGERPRINT_PATTERN = re.compile(r"^v1:[0-9a-f]{64}$")
# Manager checks read AIRA's whole list (one request per 100 employees) plus one detail record. AIRA allows 600
# requests an hour per key; the hourly job needs at most two full reads, so manager checks may use this many per
# clock hour, site-wide. A check that would go over is refused before or during its read and stores nothing.
MANUAL_REQUEST_LIMIT = 300
# Checks plus confirmations per manager per clock hour.
USER_ACTION_LIMIT = 20


# --- fingerprint ---------------------------------------------------------------------------------------------------


def normalize_email(email) -> str | None:
    """The one form every email is hashed in: Unicode NFKC, surrounding spaces removed, lower case. None for anything
    that is not a single plain address (no inner spaces, exactly one @ with text on both sides)."""
    if not isinstance(email, str):
        return None
    value = unicodedata.normalize("NFKC", email).strip().lower()
    local, _sep, domain = value.partition("@")
    if value.count("@") != 1 or not local or not domain or any(c.isspace() for c in value):
        return None
    return value


def fingerprint_key() -> bytes:
    """The HMAC key for fingerprints, derived from this site's encryption key. If that key changes, every stored
    fingerprint stops matching, and the hourly check pauses those links (it never grants anything)."""
    return hmac.new(get_encryption_key().encode(), FINGERPRINT_CONTEXT, hashlib.sha256).digest()


def email_fingerprint(email, key: bytes | None = None) -> str:
    """`v1:` + HMAC-SHA256 of the normalised email, keyed from this site's encryption key. One-way, and without the
    site key a list of guessed emails cannot be hashed and compared. Raises ValueError for an unusable email."""
    normalized = normalize_email(email)
    if not normalized:
        raise ValueError("not a usable email")
    key = key or fingerprint_key()
    return f"{FINGERPRINT_VERSION}:" + hmac.new(key, normalized.encode(), hashlib.sha256).hexdigest()


def fingerprint_matches(fingerprint: str | None, email) -> bool:
    """Whether `email` is the email `fingerprint` was taken from. False for a missing fingerprint or unusable email."""
    if not is_fingerprint(fingerprint) or not normalize_email(email):
        return False
    return hmac.compare_digest(fingerprint, email_fingerprint(email))


def is_fingerprint(value) -> bool:
    return isinstance(value, str) and bool(FINGERPRINT_PATTERN.match(value))


# --- checking a candidate in AIRA ----------------------------------------------------------------------------------


# --- limits on manager checks --------------------------------------------------------------------------------------


def count_this_hour(name: str) -> int:
    """Add one to a per-clock-hour counter in Redis and return the new value."""
    key = frappe.cache.make_key(f"{name}:{now_datetime().strftime('%Y%m%d%H')}")
    value = frappe.cache.incr(key)
    frappe.cache.expire(key, 2 * 60 * 60)
    return int(value)


def take_user_action() -> None:
    if count_this_hour(f"hd_aira_link_actions:{frappe.session.user}") > USER_ACTION_LIMIT:
        frappe.throw(
            _("Too many AIRA checks this hour. Try again later."),
            frappe.RateLimitExceededError,
            title=_("Please wait"),
        )


def reserve_aira_request() -> None:
    """Runs before every AIRA request of a manager check (see hrms.read_directory_rows)."""
    if count_this_hour("hd_aira_link_requests") > MANUAL_REQUEST_LIMIT:
        raise ExternalAPIError(_("Too many AIRA checks this hour. Try again later."), status=429)


def verify_candidate(agent: str, employee_id: str) -> dict:
    """Read AIRA afresh and return the candidate {employee_id, employee_name, department, designation, email} if it can
    be linked to `agent`; otherwise throw a ValidationError saying why (never naming the email). Every AIRA page must
    be read and the detail record must agree, so no link is ever made from an incomplete or changing answer."""
    employee_id = (employee_id or "").strip()
    if not employee_id:
        frappe.throw(_("Enter the AIRA employee ID"))
    doc = frappe.get_doc("HD Agent", agent)
    if frappe.db.exists("HD Agent", {"aira_employee_id": employee_id, "name": ["!=", doc.name]}):
        frappe.throw(_("This AIRA employee ID is already linked to another agent"))
    try:
        rows = hrms.read_directory_rows(before_attempt=reserve_aira_request)
        if not rows:
            frappe.throw(_("AIRA listed no employees, so nothing can be confirmed. Try again later."))
        records = [r for r in rows if r["employee_id"] == employee_id]
        if not records:
            frappe.throw(_("AIRA does not list this employee ID"))
        if len({(normalize_email(r["email"]), r["is_active"]) for r in records}) > 1:
            frappe.throw(_("AIRA listed this employee ID more than once with different details. Try again later."))
        record = records[0]
        if not record["is_active"]:
            frappe.throw(_("AIRA lists this employee as inactive"))
        email = normalize_email(record["email"])
        if not email:
            frappe.throw(_("AIRA has no usable email for this employee, so the link could not be checked later"))
        if any(
            r["is_active"] and r["employee_id"] != employee_id and normalize_email(r["email"]) == email for r in rows
        ):
            frappe.throw(_("Another active AIRA employee has the same email, so this link would be ambiguous"))
        detail = hrms.get_employee(employee_id, before_attempt=reserve_aira_request)
    except ExternalAPIError as e:
        frappe.throw(e.message, title=_("AIRA could not be checked"))
    if not detail or normalize_email(detail.get("email")) != email:
        frappe.throw(_("AIRA's record for this employee changed while it was being checked. Try again."))
    return {
        "employee_id": employee_id,
        "employee_name": detail.get("employee_name"),
        "department": detail.get("department"),
        "designation": detail.get("designation"),
        "email": email,
    }


def require_manager() -> None:
    if not is_agent_manager():
        frappe.throw(_("Only an Agent Manager can change an AIRA link"), frappe.PermissionError)


def describe_candidate(agent: str, employee_id: str) -> dict:
    """What a manager sees before confirming: who AIRA says the employee is and whether AIRA's email is the agent's
    Help Desk email. Neither the email nor a fingerprint is returned."""
    require_manager()
    take_user_action()
    candidate = verify_candidate(agent, employee_id)
    doc = frappe.get_doc("HD Agent", agent)
    user_email = frappe.db.get_value("User", doc.user, "email")
    return {
        "employee_id": candidate["employee_id"],
        "employee_name": candidate["employee_name"],
        "department": candidate["department"],
        "designation": candidate["designation"],
        "email_matches_agent": normalize_email(user_email) == candidate["email"],
        "is_suggestion": candidate["employee_id"] == doc.aira_suggested_employee_id,
    }


def confirm(agent: str, employee_id: str, verified) -> dict:
    """Link `agent` to `employee_id` after the manager has checked it is the same person (`verified`) and AIRA backs it
    (`verify_candidate`). Records the manager, the time and the AIRA email's fingerprint."""
    require_manager()
    if not cint(verified):
        frappe.throw(_("Confirm that you have checked this AIRA employee is the same person as this agent"))
    take_user_action()
    candidate = verify_candidate(agent, employee_id)
    doc = frappe.get_doc("HD Agent", agent)
    doc.aira_link_status = CONFIRMED
    doc.aira_employee_id = candidate["employee_id"]
    doc.aira_email_fingerprint = email_fingerprint(candidate["email"])
    doc.aira_confirmed_by = frappe.session.user
    doc.aira_confirmed_on = now_datetime()
    doc.aira_suggested_employee_id = None
    doc.aira_pause_reason = None
    doc.flags.from_aira_confirmation = True
    # The manager was checked above and is checked again on save; the fingerprint field is not theirs to write.
    doc.save(ignore_permissions=True)
    return link_state(doc)


def pause(agent: str, reason: str) -> dict:
    require_manager()
    reason = (reason or "").strip()
    if not reason:
        frappe.throw(_("Give a reason for pausing the AIRA link"))
    doc = frappe.get_doc("HD Agent", agent)
    doc.aira_link_status = PAUSED
    doc.aira_pause_reason = reason
    doc.save()
    return link_state(doc)


def remove(agent: str) -> dict:
    require_manager()
    doc = frappe.get_doc("HD Agent", agent)
    doc.aira_link_status = NOT_LINKED
    doc.save()
    return link_state(doc)


def link_state(doc) -> dict:
    return {
        "aira_link_status": doc.aira_link_status,
        "aira_employee_id": doc.aira_employee_id,
        "aira_suggested_employee_id": doc.aira_suggested_employee_id,
        "aira_confirmed_by": doc.aira_confirmed_by,
        "aira_confirmed_on": doc.aira_confirmed_on,
    }
