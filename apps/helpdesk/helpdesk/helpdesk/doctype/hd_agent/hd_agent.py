# Copyright (c) 2022, Frappe Technologies and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from helpdesk.helpdesk.doctype.hd_agent_status.hd_agent_status import (
    get_default_agent_status,
)
from helpdesk.utils import capture_event, is_agent_manager, publish_event

NOT_LINKED = "Not linked"
SUGGESTED = "Suggested"
CONFIRMED = "Confirmed"
PAUSED = "Paused"
# An Agent Manager sets these by hand (Paused, Suggested or Not linked only); Helpdesk records the rest and nobody
# types them in. The employee id and Confirmed come only from integrations.external.aira_link.confirm.
AIRA_MANAGER_FIELDS = ("aira_link_status", "aira_pause_reason")
AIRA_SYSTEM_FIELDS = (
    "aira_employee_id",
    "aira_suggested_employee_id",
    "aira_confirmed_by",
    "aira_confirmed_on",
    "aira_email_fingerprint",
    "aira_record_id",
    "aira_mapping_source",
    "aira_mapped_on",
)
AIRA_LINK_FIELDS = AIRA_MANAGER_FIELDS + AIRA_SYSTEM_FIELDS
AIRA_DATETIME_FIELDS = ("aira_confirmed_on", "aira_mapped_on")
AIRA_CONFIRMATION_FIELDS = {
    "aira_link_status",
    "aira_employee_id",
    "aira_suggested_employee_id",
    "aira_pause_reason",
    "aira_email_fingerprint",
    "aira_confirmed_by",
    "aira_confirmed_on",
}


class HDAgent(Document):
    def before_insert(self):
        if not self.availability:
            self.availability = get_default_agent_status()

    def validate(self):
        self.validate_availability()
        self.protect_active_flag()
        self.protect_aira_mapping()

    def before_save(self):
        old_doc = self.get_doc_before_save()
        if self.has_value_changed("availability"):
            self.availability_changed_on = frappe.utils.now()
            self.availability_changed_by = frappe.session.user
        if old_doc and old_doc.agent_name != self.agent_name:
            if self.agent_name:
                agent_name = self.agent_name.split()
                frappe.set_value(
                    "User",
                    self.user,
                    {
                        "first_name": agent_name[0],
                        "last_name": " ".join(agent_name[1:]),
                    },
                )
            else:
                self.agent_name = frappe.get_value("User", self.user, "full_name")

        if old_doc and old_doc.user_image != self.user_image:
            frappe.set_value("User", self.user, "user_image", self.user_image)

        if self.name == self.user:
            return

        self.name = self.user
        self.set_user_roles()

    def on_update(self):
        self.publish_availability_update()
        self.capture_availability_telemetry()
        self.record_aira_link_history()
        self.reassign_pbt_tasks()

    def validate_availability(self):
        """Only an enabled HD Agent Status may be set as availability.

        Guarded on the value actually changing so an agent whose status was
        disabled after the fact can still save unrelated fields.
        """
        if not self.availability or not self.has_value_changed("availability"):
            return

        if not frappe.db.exists(
            "HD Agent Status", {"name": self.availability, "enabled": 1}
        ):
            frappe.throw(_("Invalid availability"), frappe.ValidationError)

    def protect_active_flag(self):
        """Activating or deactivating an agent decides access (an inactive agent gets no Project Budgeting tasks), so
        only a manager may change it. A new agent may be created active by whoever may create one."""
        previous = self.get_doc_before_save()
        if not previous or bool(previous.is_active) == bool(self.is_active):
            return
        if not is_agent_manager():
            frappe.throw(_("Only an Agent Manager can activate or deactivate an agent"), frappe.PermissionError)

    def protect_aira_mapping(self):
        """An AIRA link decides whose Project Budgeting tasks an agent receives, so it grants access only once an
        Agent Manager has confirmed it after checking AIRA (aira_link.confirm). `aira_employee_id` holds a confirmed
        ID only (kept while Paused); a suggestion lives in `aira_suggested_employee_id` and grants nothing. By hand a
        manager may only pause, step back to the suggestion or unlink. Confirmation details and the email
        fingerprint are recorded by Helpdesk and never typed in."""
        self.aira_employee_id = (self.aira_employee_id or "").strip() or None
        self.aira_link_status = self.aira_link_status or NOT_LINKED
        previous = self.get_doc_before_save()

        def before(field):
            if previous:
                return previous.get(field) or None
            return NOT_LINKED if field == "aira_link_status" else None

        def same(field):
            old, new = before(field), self.get(field) or None
            if field in AIRA_DATETIME_FIELDS and old and new:
                # A form sends a datetime back as text.
                return frappe.utils.get_datetime(old) == frappe.utils.get_datetime(new)
            return old == new

        def changed(fields):
            return [f for f in fields if not same(f)]

        if self.flags.from_aira_link_upgrade:
            self.check_aira_link_consistent()
            return
        if self.flags.from_aira_confirmation:
            self.check_aira_confirmation(changed)
            if before("aira_employee_id") != self.aira_employee_id:
                self.aira_mapped_on = frappe.utils.now_datetime()
            return
        if self.flags.from_aira_verification:
            # The hourly AIRA check may only pause a confirmed link, keeping everything else.
            if (
                set(changed(AIRA_LINK_FIELDS)) - {"aira_link_status", "aira_pause_reason"}
                or before("aira_link_status") != CONFIRMED
                or self.aira_link_status != PAUSED
            ):
                frappe.throw(_("The AIRA check can only pause a confirmed link"), frappe.PermissionError)
            self.check_aira_link_consistent()
            return
        if self.flags.from_aira_matching:
            # The hourly match may only suggest: Not linked becomes Suggested, nothing else.
            unexpected = set(changed(AIRA_LINK_FIELDS)) - {"aira_link_status", "aira_suggested_employee_id"}
            if unexpected or self.aira_link_status not in (NOT_LINKED, SUGGESTED):
                frappe.throw(_("The AIRA match can only suggest an AIRA Employee ID"), frappe.PermissionError)
            self.check_aira_link_consistent()
            return

        if not changed(AIRA_LINK_FIELDS):
            return
        if not is_agent_manager():
            frappe.throw(_("Only an Agent Manager can change the AIRA link"), frappe.PermissionError)
        if "aira_employee_id" in changed(AIRA_SYSTEM_FIELDS):
            frappe.throw(_("Use Confirm AIRA Link to link an AIRA Employee ID: it is checked in AIRA first"))
        if changed(AIRA_SYSTEM_FIELDS):
            frappe.throw(_("AIRA link details are recorded by Helpdesk and cannot be set by hand"))

        status = self.aira_link_status
        old_status = before("aira_link_status")
        if status == CONFIRMED and old_status != CONFIRMED:
            frappe.throw(_("Use Confirm AIRA Link: a link is confirmed only after checking the employee in AIRA"))
        if status == PAUSED and old_status not in (CONFIRMED, PAUSED):
            frappe.throw(_("Only a confirmed AIRA link can be paused"))
        if status in (NOT_LINKED, SUGGESTED):
            if status == SUGGESTED and not self.aira_suggested_employee_id:
                frappe.throw(_("There is no suggested AIRA Employee ID"))
            if status == NOT_LINKED:
                self.aira_suggested_employee_id = None
            self.aira_employee_id = None
            self.aira_confirmed_by = None
            self.aira_confirmed_on = None
            self.aira_email_fingerprint = None
            self.aira_pause_reason = None
        if before("aira_employee_id") != self.aira_employee_id:
            self.aira_mapped_on = frappe.utils.now_datetime()
        self.check_aira_link_consistent()

    def check_aira_confirmation(self, changed):
        """A save from aira_link.confirm: a manager, Confirmed with an id, a real fingerprint and themselves as the
        confirming user, and nothing else changed."""
        from helpdesk.integrations.external.aira_link import is_fingerprint

        if not is_agent_manager():
            frappe.throw(_("Only an Agent Manager can change the AIRA link"), frappe.PermissionError)
        if (
            set(changed(AIRA_LINK_FIELDS)) - AIRA_CONFIRMATION_FIELDS
            or self.aira_link_status != CONFIRMED
            or not self.aira_employee_id
            or not is_fingerprint(self.aira_email_fingerprint)
            or self.aira_confirmed_by != frappe.session.user
            or not self.aira_confirmed_on
        ):
            frappe.throw(_("An AIRA link can only be confirmed through Confirm AIRA Link"))
        self.check_aira_link_consistent()

    def check_aira_link_consistent(self):
        linked = self.aira_link_status in (CONFIRMED, PAUSED)
        if linked != bool(self.aira_employee_id):
            frappe.throw(_("An AIRA Employee ID is kept only for a Confirmed or Paused AIRA link"))

    def record_aira_link_history(self):
        """A timeline note for every change of the link, so who confirmed, paused or unlinked which id, and when,
        stays readable after later changes. Never names an email or the fingerprint."""
        previous = self.get_doc_before_save()
        fields = ("aira_link_status", "aira_employee_id", "aira_suggested_employee_id")
        old = {f: (previous.get(f) if previous else None) or None for f in fields}
        status = self.aira_link_status or NOT_LINKED
        old_status = old["aira_link_status"] or NOT_LINKED
        employee_id = self.aira_employee_id
        if old_status == status and old["aira_employee_id"] == employee_id and (
            status != SUGGESTED or old["aira_suggested_employee_id"] == self.aira_suggested_employee_id
        ):
            return
        esc = frappe.utils.escape_html
        was = old["aira_employee_id"] or old["aira_suggested_employee_id"]
        if status == CONFIRMED:
            text = _("AIRA link confirmed for employee ID {0}").format(esc(employee_id))
            if old["aira_employee_id"] and old["aira_employee_id"] != employee_id:
                text += " " + _("(was {0})").format(esc(old["aira_employee_id"]))
        elif status == PAUSED:
            text = _("AIRA link paused for employee ID {0}. Reason: {1}").format(
                esc(employee_id), esc(self.aira_pause_reason or _("none given"))
            )
        elif status == SUGGESTED:
            text = _("AIRA employee ID {0} suggested; it grants nothing until an Agent Manager confirms it").format(
                esc(self.aira_suggested_employee_id)
            )
            if old["aira_employee_id"]:
                text += " " + _("(the unconfirmed ID {0} was removed)").format(esc(old["aira_employee_id"]))
        else:
            text = _("AIRA link removed") + (" " + _("(was employee ID {0})").format(esc(was)) if was else "")
        self.add_comment("Info", text)

    def reassign_pbt_tasks(self):
        """Project Budgeting tasks follow the confirmed AIRA link of an active agent: re-check them when the link,
        its status or the active flag changes, so a former holder, a paused link or an inactive agent keeps no
        access."""
        if self.flags.skip_pbt_reassign:
            return
        previous = self.get_doc_before_save()
        old_id = previous.aira_employee_id if previous else None
        was_active = previous.is_active if previous else None
        old_status = previous.aira_link_status if previous else None
        if old_id == self.aira_employee_id and was_active == self.is_active and old_status == self.aira_link_status:
            return
        frappe.enqueue(
            "helpdesk.integrations.external.pbt_task_sync.reassign_tasks",
            employee_ids=[old_id, self.aira_employee_id],
            user=self.user,
            enqueue_after_commit=True,
            now=frappe.in_test,
        )

    def availability_changed(self) -> bool:
        """Whether this save changes the availability of an existing agent.

        Inserts are excluded: has_value_changed is True when there is no doc
        before save, but a new agent seeded with a default has not changed
        anything. Note validate_availability deliberately does not use this —
        a new agent must still be validated.
        """
        return bool(self.get_doc_before_save()) and self.has_value_changed(
            "availability"
        )

    def publish_availability_update(self):
        """Broadcast an availability change to every connected client."""
        if not self.availability_changed():
            return

        publish_event(
            "agent_availability_updated",
            data={
                "agent": self.name,
                "availability": self.availability,
                "availability_changed_on": self.availability_changed_on,
                # so the client can tell if someone else changed their status
                "changed_by": frappe.session.user,
            },
        )

    def capture_availability_telemetry(self):
        if not self.availability_changed():
            return

        capture_event("agent_availability_updated")

    def set_user_roles(self):
        user = frappe.get_doc("User", self.user)
        for role in ["Agent"]:
            user.append("roles", {"role": role})
        user.save(ignore_permissions=True)


def has_permission(doc: Document, ptype: str, user: str) -> bool:
    """Per-record access for HD Agent.

    An agent may only modify their own record — the Agent role grants blanket
    write on the doctype, which is what let one agent edit another's. Reads stay
    open so presence dots and assignment pickers can still list every agent, and
    managers are unrestricted.
    """
    if ptype not in ("write", "delete"):
        return True

    return is_agent_manager(user) or doc.user == user


@frappe.whitelist()
def update_agent_role(user: str, new_role: str):
    """
    Update the role of the user to Agent
    """
    frappe.only_for(("Agent Manager", "System Manager"))

    user_doc = frappe.get_doc("User", user)

    if new_role == "Manager":
        user_doc.append_roles("Agent Manager", "System Manager")
    if new_role == "Agent":
        user_doc.append_roles("Agent")
        if "Agent Manager" in frappe.get_roles(user_doc.name):
            user_doc.remove_roles("Agent Manager", "System Manager")

    user_doc.save()
