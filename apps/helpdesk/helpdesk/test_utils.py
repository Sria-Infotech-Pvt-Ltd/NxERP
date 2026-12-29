import json
import os
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from unittest.mock import MagicMock, patch

import frappe
from frappe.cache_manager import clear_doctype_map
from frappe.core.doctype.communication.test_communication import create_email_account
from frappe.tests.classes.context_managers import freeze_time
from frappe.utils import add_to_date, getdate, now_datetime

from helpdesk.api.banners import BANNERS, dismiss_banner
from helpdesk.api.dashboard import HelpdeskDashboard
from helpdesk.api.settings.field_dependency import create_update_field_dependency
from helpdesk.consts import DEFAULT_SLA, DEFAULT_TICKET_TEMPLATE
from helpdesk.integrations.erpnext.utils import create_customer_field
from helpdesk.utils import get_customers, is_frappe_version

if is_frappe_version("16", above=True):
    from frappe.tests.utils import make_test_objects
else:
    from frappe.test_runner import make_test_objects


SLA_PRIORITY_NAME = "SLA Priority"
TEST_HOLIDAY_LIST_NAME = "Test Holiday List"


def before_tests():
    frappe.db.set_single_value("HD Settings", "skip_email_workflow", 0)  # nosemgrep
    frappe.db.set_single_value(
        "HD Settings", "enable_email_ticket_feedback", 0
    )  # nosemgrep
    frappe.db.set_single_value("HD Settings", "default_priority", None)
    # frappe.flags.mute_emails = True
    make_holiday_list()
    make_new_sla()
    make_test_objects("Email Domain", reset=True)
    create_email_account()
    create_customer_field()
    frappe.db.commit()  # nosemgrep


def make_new_sla():
    condition = "doc.priority in ['High', 'Urgent', 'Low']"
    sla_doc = make_sla(SLA_PRIORITY_NAME, condition)
    sla_doc = sla_doc.reload()
    sla_doc.holiday_list = TEST_HOLIDAY_LIST_NAME

    sla_doc.support_and_resolution = []
    for day in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]:
        service_day = frappe.get_doc(
            {
                "doctype": "HD Service Day",
                "workday": day,
                "start_time": "10:00:00",
                "end_time": "18:00:00",
            }
        )
        sla_doc.append("support_and_resolution", service_day)

    low_priority = frappe.get_doc(
        {
            "doctype": "HD Service Level Priority",
            "default_priority": 0,
            "priority": "Low",
            "response_time": 60 * 60 * 24,
            "resolution_time": 60 * 60 * 72,
        }
    )

    medium_priority = frappe.get_doc(
        {
            "doctype": "HD Service Level Priority",
            "default_priority": 1,
            "priority": "Medium",
            "response_time": 60 * 60 * 8,
            "resolution_time": 60 * 60 * 24,
        }
    )

    high_priority = frappe.get_doc(
        {
            "doctype": "HD Service Level Priority",
            "default_priority": 0,
            "priority": "High",
            "response_time": 60 * 60 * 1,
            "resolution_time": 60 * 60 * 4,
        }
    )

    urgent_priority = frappe.get_doc(
        {
            "doctype": "HD Service Level Priority",
            "default_priority": 0,
            "priority": "Urgent",
            "response_time": 60 * 30,
            "resolution_time": 60 * 60 * 2,
        }
    )
    sla_doc.priorities = []
    sla_doc.append("priorities", low_priority)
    sla_doc.append("priorities", medium_priority)
    sla_doc.append("priorities", high_priority)
    sla_doc.append("priorities", urgent_priority)

    sla_doc.save()


def make_holiday_list():
    if not frappe.db.exists("HD Service Holiday List", TEST_HOLIDAY_LIST_NAME):
        # from_date = first date of current year
        from_date = datetime(datetime.today().year, 1, 1).date()
        to_date = datetime(datetime.today().year + 1, 1, 15).date()
        frappe.get_doc(
            {
                "doctype": "HD Service Holiday List",
                "holiday_list_name": TEST_HOLIDAY_LIST_NAME,
                "from_date": from_date,
                "to_date": to_date,
            }
        ).insert()


def make_sla(
    sla_name: str = "Test SLA",
    condition: str = "",
    rank: int = 0,
    priorities: list[str] | None = None,
):
    """Copy the seeded SLA. `priorities` replaces its priority rows, the
    first becoming the default priority, each row slower than the one before."""
    def_sla = frappe.get_doc("HD Service Level Agreement", DEFAULT_SLA)
    sla_doc = frappe.copy_doc(def_sla)
    sla_doc.service_level = sla_name
    sla_doc.condition = condition
    sla_doc.default_sla = 0
    sla_doc.rank = rank
    if priorities:
        sla_doc.priorities = []
        for index, priority in enumerate(priorities):
            sla_doc.append(
                "priorities",
                {
                    "priority": priority,
                    "default_priority": index == 0,
                    "response_time": 60 * 60 * (index + 1),
                    "resolution_time": 60 * 60 * 4 * (index + 1),
                },
            )
    sla_doc.insert(ignore_if_duplicate=True, ignore_permissions=True)
    return sla_doc


def make_priority(name: str):
    """Create an HD Ticket Priority. It is not added to any SLA."""
    if frappe.db.exists("HD Ticket Priority", name):
        return frappe.get_doc("HD Ticket Priority", name)
    return frappe.get_doc({"doctype": "HD Ticket Priority", "name": name}).insert(
        ignore_permissions=True
    )


def make_ticket(
    subject: str = "Test Ticket",
    description: str = "This is a test ticket.",
    save: bool = True,
    **args,
):
    """
    Creates a test HD Ticket with the given subject, description, priority, and ticket type.
    """
    ticket = frappe.get_doc(
        {"doctype": "HD Ticket", "subject": subject, "description": description, **args}
    )
    if save:
        ticket.insert(ignore_if_duplicate=True, ignore_permissions=True)
    return ticket


def close_emailed_ticket(raised_by: str) -> str:
    """Only a ticket that arrived by email is ever sent a feedback link."""
    ticket = make_ticket(subject="Feedback flow", raised_by=raised_by)
    frappe.db.set_value("HD Ticket", ticket.name, "via_customer_portal", 0)

    doc = frappe.get_doc("HD Ticket", ticket.name)
    doc.status = "Closed"
    doc.save()
    return doc.name


def make_customer_ticket(case, raised_by: str, **values):
    """A ticket raised by a customer, removed when the test ends."""
    ticket = make_ticket(raised_by=raised_by, **values)
    case.addCleanup(frappe.delete_doc, "HD Ticket", ticket.name, force=True)
    return ticket


def make_form_script(
    case,
    name: str,
    body: str,
    apply_to_customer_portal: bool = False,
    apply_on_new_page: bool = False,
):
    """An enabled HD Ticket form script whose source carries `body`; removed when the test ends."""
    frappe.delete_doc("HD Form Script", name, force=True, ignore_missing=True)
    frappe.get_doc(
        {
            "doctype": "HD Form Script",
            "name": name,
            "dt": "HD Ticket",
            "apply_to": "Form",
            "enabled": 1,
            "apply_to_customer_portal": int(apply_to_customer_portal),
            "apply_on_new_page": int(apply_on_new_page),
            "script": f"function setupForm() {{ return {{}} }} // {body}",
        }
    ).insert()
    case.addCleanup(
        frappe.delete_doc, "HD Form Script", name, force=True, ignore_missing=True
    )


def reply_from_the_portal(case, raised_by: str, status: str) -> str:
    """The customer answers a ticket left at `status`; returns where it lands."""
    ticket = make_customer_ticket(case, raised_by)
    frappe.db.set_value("HD Ticket", ticket.name, "status", status)
    frappe.set_user(raised_by)
    frappe.get_doc("HD Ticket", ticket.name).create_communication_via_contact(
        "it is happening again"
    )
    frappe.set_user("Administrator")
    return frappe.db.get_value("HD Ticket", ticket.name, "status")


def make_template(name: str, fields: list[dict]):
    """Create an HD Ticket Template, replacing any leftover with the name."""
    if frappe.db.exists("HD Ticket Template", name):
        frappe.db.delete("HD Ticket", {"template": name})
        frappe.delete_doc("HD Ticket Template", name, force=True)
    return frappe.get_doc(
        {"doctype": "HD Ticket Template", "template_name": name, "fields": fields}
    ).insert()


def other_priority(current: str) -> str:
    """A priority different from `current`."""
    return "Urgent" if current != "Urgent" else "Low"


def default_template_rows() -> list[dict]:
    """The Default template's rows as plain dicts, for restoring later."""
    template = frappe.get_doc("HD Ticket Template", DEFAULT_TICKET_TEMPLATE)
    # every column, so a column added later is restored too
    return [
        f.as_dict(no_default_fields=True, no_child_table_fields=True)
        for f in template.fields
    ]


def set_default_template_rows(rows: list[dict]):
    """Replace every row of the Default template; returns the saved template."""
    template = frappe.get_doc("HD Ticket Template", DEFAULT_TICKET_TEMPLATE)
    template.fields = []
    for row in rows:
        template.append("fields", row)
    template.save()
    return template


def set_custom_field_permlevel(fieldname: str, permlevel: int):
    frappe.db.set_value(
        "Custom Field",
        frappe.db.get_value(
            "Custom Field", {"dt": "HD Ticket", "fieldname": fieldname}
        ),
        "permlevel",
        permlevel,
    )
    frappe.clear_cache(doctype="HD Ticket")


def get_custom_field_permlevel(fieldname: str) -> int:
    return frappe.db.get_value(
        "Custom Field", {"dt": "HD Ticket", "fieldname": fieldname}, "permlevel"
    )


def ticket_field_permlevel(fieldname: str) -> int:
    """The live level, Customize Form overrides included."""
    return frappe.get_meta("HD Ticket").get_field(fieldname).permlevel


def set_default_template_visibility(fieldname: str, visible_to: str):
    """Set who sees a field on the Default template; returns an undo for addCleanup."""
    template = frappe.get_doc("HD Ticket Template", "Default")
    row_keys = (
        "fieldname",
        "visible_to",
        "editable_after_creation",
        "required",
        "placeholder",
        "url_method",
    )
    original_rows = [{k: row.get(k) for k in row_keys} for row in template.fields]

    row = next((r for r in template.fields if r.fieldname == fieldname), None)
    if row:
        row.visible_to = visible_to
    else:
        template.append("fields", {"fieldname": fieldname, "visible_to": visible_to})
    template.save(ignore_permissions=True)

    def undo():
        doc = frappe.get_doc("HD Ticket Template", "Default")
        doc.fields = []
        for original in original_rows:
            doc.append("fields", original)
        doc.save(ignore_permissions=True)

    return undo


def get_customer_ticket(email: str):
    """Make a ticket and return it as the customer `email` sees it."""
    ticket = make_ticket(raised_by=email)
    frappe.set_user(email)
    return frappe.get_doc("HD Ticket", ticket.name)


def create_agent(
    email: str, first_name: str | None = None, last_name: str | None = None
):
    """
    Creates a test agent user with the Agent role.
    """
    if not frappe.db.exists("User", email):
        user = frappe.get_doc(
            {
                "doctype": "User",
                "email": email,
                "first_name": first_name or email.split("@")[0],
                "last_name": last_name or "Agent",
                "send_welcome_email": 0,
            }
        )
        user.insert(ignore_permissions=True)
    else:
        user = frappe.get_doc("User", email)

    if "Agent" not in frappe.get_roles(email):
        user.add_roles("Agent")

    agent_name = f"{user.first_name} {user.last_name or ''}".strip()
    existing_agent = frappe.db.exists("HD Agent", {"user": email})
    if not existing_agent:
        frappe.get_doc(
            {
                "doctype": "HD Agent",
                "user": email,
                "agent_name": agent_name or email,
                "is_active": 1,
            }
        ).insert(ignore_permissions=True)

    return user


def get_current_week_monday(hours: int = 11):
    """
    Returns the current week's Monday date
    """

    current_date = getdate()
    # Get the current week's Monday
    monday = add_to_date(current_date, days=-current_date.weekday(), hours=hours)
    return monday


def get_priority_response_resolution_time(
    sla: str, priority: str, date=None, add_to_time: bool = True
):
    """
    Returns the expected response or resolution time for a given priority.
    """
    sla = frappe.get_doc("HD Service Level Agreement", sla)
    priorities = sla.get_priorities()
    high_priority = priorities[priority]
    first_response = high_priority.response_time
    resolution_time = high_priority.resolution_time
    if not add_to_time:
        return first_response, resolution_time

    date = date or get_current_week_monday()
    expected_response_by = add_to_date(date, seconds=first_response)

    expected_resolution_by = add_to_date(date, seconds=resolution_time)
    return expected_response_by, expected_resolution_by


def add_holiday(holiday_date, description="_Test Holiday"):
    """
    Adds a holiday to the system.
    """

    holiday_list_doc = frappe.get_doc("HD Service Holiday List", "Test Holiday List")
    holiday_list_doc.append(
        "holidays",
        {
            "holiday_date": holiday_date,
            "description": description,
        },
    )
    holiday_list_doc.save()


def remove_holidays():
    """
    Removes a holiday from the system.
    """
    holiday_list = frappe.get_doc("HD Service Holiday List", TEST_HOLIDAY_LIST_NAME)
    holiday_list.holidays = []
    holiday_list.save()


def create_field_dependency():
    parent_field = "ticket_type"
    child_field = "priority"
    mapping = '{"Unspecified":["Urgent","High"],"Question":["Medium","High"],"Bug":["Medium"],"Incident":["Urgent","High","Medium","Low"]}'
    enabled = 1
    fields_criteria = '{"display":{"enabled":true,"value":[{"label":"Any","value":"Any"}]},"mandatory":{"enabled":true,"value":[{"label":"Question","value":"Question"},{"label":"Bug","value":"Bug"}]}}'

    create_update_field_dependency(
        parent_field, child_field, mapping, enabled, fields_criteria
    )


def make_status(name: str = "Test Status", category: str = "Open"):
    if frappe.db.exists("HD Ticket Status", name):
        return frappe.get_doc("HD Ticket Status", name)

    doc = frappe.get_doc(
        {
            "doctype": "HD Ticket Status",
            "label_agent": name,
            "category": category,
            "is_default": 0,
        }
    )
    return doc.insert(ignore_if_duplicate=True)


def make_agent_status(agent_status: str, category="Away", enabled=1, status_order=None):
    return frappe.get_doc(
        {
            "doctype": "HD Agent Status",
            "agent_status": agent_status,
            "category": category,
            "enabled": enabled,
            "status_order": status_order,
        }
    ).insert()


def make_agent(email: str, first_name: str = "Test Agent"):
    """
    Creates a test user and HD Agent if they don't exist.
    Returns the user email.
    """
    if not frappe.db.exists("User", email):
        frappe.get_doc(
            {"doctype": "User", "first_name": first_name, "email": email}
        ).insert(ignore_permissions=True)

    if not frappe.db.exists("HD Agent", {"user": email}):
        frappe.get_doc(
            {"doctype": "HD Agent", "user": email, "agent_name": first_name}
        ).insert(ignore_permissions=True)

    return email


def set_agent_status_enabled(status: str, enabled: bool | int):
    """Toggle a status directly in db, skips the controller checks and the
    agent reset."""
    frappe.db.set_value("HD Agent Status", status, "enabled", int(enabled))


def set_default_agent_status(status: str | None):
    """Set the default agent status directly in db."""
    frappe.db.set_single_value("HD Settings", "default_agent_status", status)


def set_agent_availability(user: str, availability: str | None):
    """Set an agent's availability through the document lifecycle."""
    agent = frappe.get_doc("HD Agent", {"user": user})
    agent.availability = availability
    agent.save(ignore_permissions=True)
    return agent


def get_latest_ticket_communication(ticket_name: str):
    """
    Returns the latest Communication doc linked to the given HD Ticket.
    """
    name = frappe.get_all(
        "Communication",
        filters={
            "reference_doctype": "HD Ticket",
            "reference_name": ticket_name,
        },
        pluck="name",
        limit=1,
    )
    if not name:
        return None
    return frappe.get_doc("Communication", name[0])


def add_message(
    ticket: str, direction: str, sender: str, subject: str = "Test message"
) -> None:
    """Insert a Communication on a ticket at the current (possibly frozen) time."""
    frappe.get_doc(
        {
            "doctype": "Communication",
            "communication_type": "Communication",
            "communication_medium": "Email",
            "sent_or_received": direction,
            "sender": sender,
            "subject": subject,
            "content": subject,
            "reference_doctype": "HD Ticket",
            "reference_name": ticket,
        }
    ).insert(ignore_permissions=True)


def timeline_node(result: dict, key: str) -> dict | None:
    """The milestone with the given key from a ticket analytics response."""
    return next((n for n in result["timeline"] if n["key"] == key), None)


def add_comment(
    ticket: str,
    content: str = "This is a test comment.",
    comment_by: str | None = None,
    save: bool = True,
):
    """
    Creates a test agent comment (core Comment) for a given ticket.
    """
    comment = frappe.get_doc(
        {
            "doctype": "Comment",
            "comment_type": "Comment",
            "reference_doctype": "HD Ticket",
            "reference_name": ticket,
            "content": content,
            "comment_email": comment_by,
        }
    )
    if save:
        return comment.insert(ignore_permissions=True)
    return comment


def set_ticket_status_and_communication_date(ticket_name, status, communication_date):
    """Force a ticket's status and the date of all its communications directly in the
    database, bypassing controller side effects. Useful for testing scheduled jobs that
    key off communication_date (auto close, SLA escalation, reminders)."""
    frappe.db.set_value(
        "HD Ticket", ticket_name, "status", status, update_modified=False
    )
    for comm_name in frappe.get_all(
        "Communication",
        filters={"reference_doctype": "HD Ticket", "reference_name": ticket_name},
        pluck="name",
    ):
        frappe.db.set_value(
            "Communication",
            comm_name,
            "communication_date",
            communication_date,
            update_modified=False,
        )


def create_contact(name, email, user=True, role="HD Customer"):
    result = {}

    # Delete any existing contacts with this email so we always start clean
    existing = frappe.db.get_all("Contact", filters={"email_id": email}, pluck="name")
    for c in existing:
        frappe.delete_doc("Contact", c, force=True)

    contact = frappe.get_doc(
        {
            "doctype": "Contact",
            "first_name": name,
            # top-level email_id is what set_contact() queries via
            # frappe.db.get_value("Contact", {"email_id": email_id})
            "email_id": email,
        }
    )
    contact.append("email_ids", {"email_id": email, "is_primary": 1})
    contact.insert()

    result["contact"] = contact.name
    if not user:
        return result

    if frappe.db.exists("User", email):
        # User may have linked docs (tickets) — just strip roles and reuse
        _user = frappe.get_doc("User", email)
        _user.roles = []
        _user.save(ignore_permissions=True)
    else:
        _user = frappe.get_doc({"doctype": "User", "first_name": name, "email": email})
        _user.insert(ignore_permissions=True)

    _user.add_roles(role)

    # link the user to the contact so get_customers(user=email) resolves correctly
    frappe.db.set_value("Contact", contact.name, "user", _user.name)

    result["user"] = _user.name
    return result


def create_customer(name, contacts=[]):
    if frappe.db.exists("HD Customer", name):
        frappe.delete_doc("HD Customer", name, force=True)

    customer = frappe.get_doc({"doctype": "HD Customer", "customer_name": name})

    for c in contacts:
        customer.append("contacts", c)
    return customer.insert()


def create_user(email: str):
    """Create (or fetch) a plain User with no helpdesk roles."""
    if frappe.db.exists("User", email):
        return frappe.get_doc("User", email)
    return frappe.get_doc(
        doctype="User",
        email=email,
        first_name=email.split("@")[0],
        send_welcome_email=0,
    ).insert(ignore_permissions=True)


def get_invitation(email: str):
    """Return the helpdesk User Invitation raised for an email, if any."""
    return frappe.db.get_value(
        "User Invitation",
        {"email": email, "app_name": "helpdesk"},
        ["name", "customer", "contact"],
        as_dict=True,
    )


def update_role_in_customer(customer, contact, role="HD Customer", is_primary=False):
    frappe.set_user("Administrator")
    is_manager = True if role == "HD Customer Manager" else False

    for c in customer.get("contacts", []):
        if c.get("contact_name") != contact:
            continue
        c.is_manager = is_manager

    if is_primary:
        customer.primary_contact = contact

    customer.save()


def add_contact_in_customer(customer, contact, is_manager=False, is_primary=False):
    frappe.set_user("Administrator")
    customer.append(
        "contacts",
        {"contact_name": contact, "is_manager": is_manager},
    )
    if is_primary:
        customer.primary_contact = contact

    customer.save()


def cleanup_contact_users(contacts, customers=[]):
    frappe.set_user("Administrator")
    for contact in contacts:
        contact_name = contact.get("contact")
        user_email = contact.get("user")

        # remove from any customer
        linked_customers = get_customers(contact=contact_name)
        for customer in linked_customers:
            customer_doc = frappe.get_doc("HD Customer", customer)
            customer_doc.contacts = [
                c
                for c in customer_doc.contacts
                if c.get("contact_name") != contact_name
            ]
            customer_doc.save()

        if user_email and frappe.db.exists("User", user_email):
            frappe.delete_doc("User", user_email, force=True)

        existing = (
            frappe.db.get_all("Contact", filters={"email_id": user_email}, pluck="name")
            if user_email
            else []
        )
        for c in existing:
            frappe.delete_doc("Contact", c, force=True)

    for c in customers:
        if frappe.db.exists("HD Customer", c):
            frappe.delete_doc("HD Customer", c, force=True)
        if frappe.db.exists("HD Customer", c):
            frappe.delete_doc("HD Customer", c, force=True)
            frappe.delete_doc("HD Customer", c, force=True)
            frappe.delete_doc("HD Customer", c, force=True)
            frappe.delete_doc("HD Customer", c, force=True)
            frappe.delete_doc("HD Customer", c, force=True)


def make_team(team_name, members=[], disabled=False):
    """Create an HD Team with optional members. A default agent is created if no members are provided."""
    if not members:
        members = [make_agent("default_team_agent@example.com")]

    # The team's auto-created Assignment Rule lands in the cached doctype map,
    # which a test rollback cannot undo; re-sync the cache when that happens.
    frappe.db.after_rollback.add(
        lambda: clear_doctype_map("Assignment Rule", "HD Ticket")
    )

    if frappe.db.exists("HD Team", team_name):
        team = frappe.get_doc("HD Team", team_name)
        team.disabled = disabled
        team.users = []
        for member in members:
            team.append("users", {"user": member})
        team.save(ignore_permissions=True)
        return team

    # Create new team - this will trigger after_insert which creates assignment rule
    team = frappe.get_doc(
        {
            "doctype": "HD Team",
            "team_name": team_name,
        }
    )
    for member in members:
        team.append("users", {"user": member})
    team.disabled = disabled
    team.insert(ignore_permissions=True)
    return team


def upload_test_file(file_name: str) -> str:
    """Upload an image from hd-frontend/src/assets/images/ as a standalone private File, returning its name."""
    # not get_app_path("helpdesk", "..", "hd-frontend", ...): it scrubs every part, turning the hyphen into an underscore
    file_path = os.path.join(
        frappe.get_app_path("helpdesk", ".."), "hd-frontend", "src", "assets", "images", file_name
    )
    with open(file_path, "rb") as f:
        content = f.read()
    file_doc = frappe.get_doc(
        {
            "doctype": "File",
            "file_name": file_name,
            "is_private": 1,
            "content": content,
        }
    ).insert(ignore_permissions=True)
    return file_doc.name


def make_notification_log(name: str, ticket: str, user: str, **values) -> None:
    """Write a Notification Log row straight to the table under a fixed name.

    Inserted rather than raised through the real producers so a test can state
    the exact type, app and read flag it needs.
    """
    frappe.db.delete("Notification Log", {"name": name})
    doc = frappe.new_doc("Notification Log")
    doc.name = name
    doc.update(
        {
            "for_user": user,
            "from_user": user,
            "document_type": "HD Ticket",
            "document_name": ticket,
            "subject": "seeded notification",
            "read": 0,
            **values,
        }
    )
    doc.db_insert()


def unique_name(prefix: str) -> str:
    """`prefix` plus a random suffix, for records that must not clash across tests."""
    return f"{prefix}-{frappe.generate_hash(length=8)}"


def unique_email(prefix: str) -> str:
    """A random example.com address starting with `prefix`."""
    return f"{unique_name(prefix)}@example.com"


def make_agent_manager(prefix: str = "agent-manager") -> str:
    """Create an agent with a unique email and the Agent Manager role, returning the user name."""
    manager = create_agent(unique_email(prefix)).name
    frappe.get_doc("User", manager).add_roles("Agent Manager")
    return manager


def make_system_manager(prefix: str = "system-manager") -> str:
    """Create a plain user, with no HD Agent record, holding only the System Manager role."""
    user = create_user(unique_email(prefix))
    user.add_roles("System Manager")
    return user.name


def make_article(
    title: str | None = None,
    status: str = "Published",
    category: str | None = None,
) -> str:
    """Insert an HD Article, titled uniquely unless `title` is given, and return its name."""
    return (
        frappe.get_doc(
            {
                "doctype": "HD Article",
                "title": title or unique_name("Test Article"),
                "content": "<p>Open settings and click reset.</p>",
                "status": status,
                "category": category,
            }
        )
        .insert(ignore_permissions=True)
        .name
    )


def make_article_feedback(article: str, feedback: int) -> None:
    """Record Administrator's feedback on an article (1 like, 2 dislike)."""
    frappe.get_doc(
        {
            "doctype": "HD Article Feedback",
            "user": "Administrator",
            "article": article,
            "feedback": feedback,
        }
    ).insert(ignore_permissions=True)


def make_search_hit(article: str, section: str = "intro") -> frappe._dict:
    """A search index hit shaped like helpdesk.search.search items."""
    name = f"{article}#{section}"
    return frappe._dict(id=f"HD Article:{name}", name=name, subject=article)


def make_search_page(*hits: frappe._dict) -> list[dict]:
    """A helpdesk.search.search result holding the given article hits."""
    return [{"title": "Articles", "items": list(hits)}]


def make_assignment_rule(
    name: str, document_type: str, users: list[str] | None = None
) -> str:
    """A disabled rule, so it never enters the live assignment rule cache."""
    rule = frappe.get_doc(
        {
            "doctype": "Assignment Rule",
            "name": name,
            "assignment_rule_name": name,
            "document_type": document_type,
            "description": "Test assignment rule",
            "assign_condition": "status == 'Open'",
            "rule": "Round Robin",
            "priority": 2,
            "disabled": 1,
            "assignment_days": [{"day": "Monday"}],
            "users": [{"user": user} for user in users or []],
        }
    ).insert(ignore_permissions=True)
    return rule.name


def make_todo(ticket: str, user: str, creation: str | None = None) -> str:
    """Open a ToDo for `user` on `ticket`, optionally backdated to `creation`."""
    todo = frappe.get_doc(
        {
            "doctype": "ToDo",
            "allocated_to": user,
            "reference_type": "HD Ticket",
            "reference_name": ticket,
            "description": "Assigned in test",
        }
    ).insert(ignore_permissions=True)
    if creation:
        frappe.db.set_value(
            "ToDo", todo.name, "creation", creation, update_modified=False
        )
    return todo.name


def make_default_view(
    user: str, columns: list | None = None, rows: list | None = None
) -> None:
    """Replace `user`'s default HD Ticket list view with one of the given columns and rows."""
    delete_default_views(user)
    frappe.get_doc(
        {
            "doctype": "HD View",
            "dt": "HD Ticket",
            "user": user,
            "is_default": 1,
            "columns": frappe.as_json(columns or []),
            "rows": frappe.as_json(rows or []),
        }
    ).insert(ignore_permissions=True)


def delete_default_views(user: str) -> None:
    """Delete `user`'s default HD Ticket list views."""
    frappe.db.delete("HD View", {"user": user, "dt": "HD Ticket", "is_default": 1})


def make_tagged_ticket(team: str, created_on: str, *tags: str):
    """A ticket for `team` created at `created_on`, carrying the given tags."""
    with freeze_time(created_on):
        ticket = make_ticket(subject="Tag chart", agent_group=team)
    for tag in tags:
        ticket.add_tag(tag)
    return ticket


def make_email_account_data(service: str | None, **overrides: Any) -> dict[str, Any]:
    """The payload EmailAdd.vue sends, with a unique name and address."""
    suffix = frappe.generate_hash(length=6)
    return {
        "email_account_name": f"Support {suffix}",
        "email_id": f"support-{suffix}@example.com",
        "service": service,
        "password": "app-password",
        "enable_incoming": 1,
        "enable_outgoing": 1,
        "default_incoming": 0,
        "default_outgoing": 0,
        **overrides,
    }


def make_email_account(service: str, **overrides: Any) -> str:
    """An Email Account saved through the helpdesk settings API.

    Patch EmailServer first, or it tries to log in to the provider.
    """
    from helpdesk.api.settings.email import create_email_account

    return create_email_account(make_email_account_data(service, **overrides))


def get_linked_email_accounts(user: str) -> set[str]:
    """The Email Accounts linked to a user through their User Emails table."""
    return set(
        frappe.get_all("User Email", filters={"parent": user}, pluck="email_account")
    )


def get_user_roles(user: str) -> list[str]:
    """A user's Has Role rows, duplicates included (unlike frappe.get_roles)."""
    return frappe.get_all(
        "Has Role", filters={"parent": user, "parenttype": "User"}, pluck="role"
    )


def show_only_banners(*banners: str):
    """Turn on exactly `banners` in HD Settings and turn every other banner off."""
    for banner, flag in BANNERS.items():
        frappe.db.set_single_value("HD Settings", flag, int(banner in banners))


def dismiss_banner_as(user: str, banner: str) -> MagicMock:
    """Dismiss `banner` as `user`, returning the realtime publisher mock."""
    previous_user = frappe.session.user
    frappe.set_user(user)
    try:
        with patch("frappe.publish_realtime") as publish_realtime:
            dismiss_banner(banner)
    finally:
        frappe.set_user(previous_user)
    return publish_realtime


def make_assigned_ticket(agent: str, subject: str, status: str | None = None):
    """A ticket that has been responded to and is assigned to `agent`, so dashboard
    queries filtered by that agent only see the tickets a test creates."""
    ticket = make_ticket(subject=subject)
    ticket.reload()
    ticket.first_responded_on = now_datetime()
    if status:
        ticket.status = status
    ticket.save()
    frappe.db.set_value("HD Ticket", ticket.name, "_assign", json.dumps([agent]))
    return ticket


def get_number_cards(agent: str, from_date: str, to_date: str) -> dict[str, dict]:
    """dashboard number cards for tickets assigned to `agent`, keyed by title"""
    filters = frappe._dict(from_date=from_date, to_date=to_date, agent=agent)
    cards = HelpdeskDashboard(filters).get_number_card_data()
    return {card["title"]: card for card in cards}


def create_agent_manager(email: str):
    """Create (or fetch) an agent that also has the Agent Manager role."""
    create_agent(email)
    user = frappe.get_doc("User", email)
    if "Agent Manager" not in frappe.get_roles(email):
        user.add_roles("Agent Manager")
    return user


def make_task_project(project_name: str = "Test Task Project"):
    """Create (or fetch) an HD Task Project and return its name."""
    if frappe.db.exists("HD Task Project", project_name):
        return project_name
    return (
        frappe.get_doc({"doctype": "HD Task Project", "project_name": project_name})
        .insert(ignore_permissions=True)
        .name
    )


def make_task(subject: str = "Test Task", **kwargs):
    """Insert an HD Task as the current user, bypassing permission checks.
    Pass checklist=[{"item": ..., "done": ...}] for checklist rows."""
    return frappe.get_doc({"doctype": "HD Task", "subject": subject, **kwargs}).insert(
        ignore_permissions=True
    )


def make_task_milestone(project: str, milestone_name: str = "Test Milestone"):
    """Create an HD Task Milestone under `project` and return its name."""
    return (
        frappe.get_doc(
            {
                "doctype": "HD Task Milestone",
                "milestone_name": milestone_name,
                "project": project,
            }
        )
        .insert(ignore_permissions=True)
        .name
    )


def make_task_freelancer(freelancer_name: str = "Test Freelancer"):
    """Create (or fetch) an HD Task Freelancer and return its name."""
    if frappe.db.exists("HD Task Freelancer", freelancer_name):
        return freelancer_name
    return (
        frappe.get_doc({"doctype": "HD Task Freelancer", "freelancer_name": freelancer_name})
        .insert(ignore_permissions=True)
        .name
    )


def make_plain_user(email: str):
    """Create (or fetch) an enabled user with no Helpdesk role, to test that task APIs reject non-agents."""
    if not frappe.db.exists("User", email):
        frappe.get_doc(
            {
                "doctype": "User",
                "email": email,
                "first_name": email.split("@")[0],
                "send_welcome_email": 0,
            }
        ).insert(ignore_permissions=True)
    return frappe.get_doc("User", email)


class FakeResponse:
    """Minimal stand-in for requests.Response, used by mock_external_api."""

    def __init__(self, body=None, status_code: int = 200, headers: dict | None = None):
        self.body = body
        self.status_code = status_code
        self.headers = headers or {}

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        if self.body is _INVALID_JSON:
            raise ValueError("not json")
        return self.body


_INVALID_JSON = object()


INVALID_JSON = FakeResponse(_INVALID_JSON)


FAKE_EXTERNAL_CONFIG = {
    "HRMS_API_BASE_URL": "http://hrms.invalid",
    "HRMS_API_KEY": "test-hrms-key",
    "PBT_API_BASE_URL": "http://pbt.invalid",
    "PBT_API_KEY": "test-pbt-key",
    "PBT_TASK_SYNC": "1",
    "PBT_WEB_URL": "https://pbt-web.invalid",
}


@contextmanager
def mock_external_api(handler, config: dict | None = None):
    """Route every HRMS / PBT request to `handler(url, params, headers)` instead of the network.

    The handler returns a FakeResponse or raises a requests exception. Yields the list of
    (url, params, headers) calls made. `config` replaces the dummy API settings, e.g. {} for
    an unconfigured integration. Retry sleeps are skipped. The cached AIRA employee list and the hourly limits on
    managers' AIRA checks are cleared on entry and exit, so no test sees another test's list or counts."""
    from helpdesk.integrations.external import hrms

    calls = []

    def fake_get(url, params=None, headers=None, **kwargs):
        calls.append((url, params or {}, headers or {}))
        return handler(url, params or {}, headers or {})

    settings = FAKE_EXTERNAL_CONFIG if config is None else config
    cleared = {k: "" for k in FAKE_EXTERNAL_CONFIG}
    with (
        patch.dict(os.environ, {**cleared, **settings}),
        patch("helpdesk.integrations.external.client.requests.get", fake_get),
        patch("helpdesk.integrations.external.client.time.sleep"),
    ):
        hrms.clear_employee_cache()
        reset_aira_check_limits()
        try:
            yield calls
        finally:
            hrms.clear_employee_cache()
            reset_aira_check_limits()


def reset_aira_check_limits():
    frappe.cache.delete_keys("hd_aira_link_")


def pbt_project(project_id: str = "P-1", project_name: str = "Test PBT Project", **extra):
    """One PBT project row shaped like the documented API, with every field present."""
    return {
        "project_id": project_id,
        "project_name": project_name,
        "client_id": "C-1",
        "client_name": "Test Client",
        "status": "development",
        "status_display": "Development",
        "project_type": "web",
        "project_type_display": "Web",
        "engagement_type": "fixed",
        "engagement_type_display": "Fixed",
        "start_date": "2026-01-01",
        "end_date": None,
        "project_manager_name": None,
        **extra,
    }


def pbt_page(results: list, page: int = 1, total_pages: int = 1, count: int | None = None):
    """A PBT list response in the documented envelope."""
    return FakeResponse(
        {
            "status": "success",
            "message": "Projects retrieved.",
            "data": {
                "count": len(results) if count is None else count,
                "page": page,
                "page_size": len(results),
                "total_pages": total_pages,
                "results": results,
            },
        }
    )


def pbt_task(task_id=101, status: str = "in_progress", assignee: dict | None = None, **extra):
    """One task row of PBT's GET /tasks/ shaped like the documented API. `assignee=None` gives an
    employee E-1; pass {} for a task with no assignee."""
    return {
        "task_id": task_id,
        "title": "Test PBT Task",
        "description": "First line\nSecond <line>",
        "status": status,
        "status_display": status.replace("_", " ").title(),
        "project_id": 5,
        "project_name": "Test PBT Project",
        "milestone_id": 17,
        "milestone_name": "Test PBT Milestone",
        "assignee": {"resource_type": "employee", "resource_code": "E-1", "resource_name": "Test Employee"}
        if assignee is None
        else (assignee or None),
        "start_date": "2026-11-01",
        "end_date": "2026-11-30",
        "time_tracked": True,
        "allocated_hours": "40.00",
        "consumed_hours": "12.50",
        "created_by_name": "Test User",
        "created_at": "2026-10-28T10:15:00Z",
        "updated_at": "2026-11-18T09:00:00Z",
        **extra,
    }


AIRA_LINK_CLEARED = {
    "aira_link_status": "Not linked",
    "aira_employee_id": None,
    "aira_suggested_employee_id": None,
    "aira_pause_reason": None,
    "aira_confirmed_by": None,
    "aira_confirmed_on": None,
    "aira_email_fingerprint": None,
    "aira_record_id": None,
    "aira_mapping_source": None,
    "aira_mapped_on": None,
}


def set_agent_aira_employee_id(user: str, employee_id: str | None):
    """Test shortcut, straight to the database (no checks, no task reassignment): give the user's HD Agent a
    Confirmed AIRA link to `employee_id`, or no link at all for None. Create the agent with create_agent first."""
    agent = frappe.db.get_value("HD Agent", {"user": user})
    values = dict(AIRA_LINK_CLEARED)
    if employee_id:
        values.update(
            aira_link_status="Confirmed",
            aira_employee_id=employee_id,
            aira_confirmed_by="Administrator",
            aira_confirmed_on=frappe.utils.now_datetime(),
        )
    frappe.db.set_value("HD Agent", agent, values)


def hrms_employee(
    employee_id: str = "E-1",
    employee_name: str = "Test Employee",
    email: str | None = "test.employee@example.com",
    department: str | None = "Engineering",
    designation: str | None = "Developer",
):
    """One HRMS employee row in the older `employee_name` shape, still accepted by the HRMS client."""
    return {
        "employee_id": employee_id,
        "employee_name": employee_name,
        "email": email,
        "department": department,
        "designation": designation,
    }


def pbt_feed(*pages):
    """Handler for mock_external_api answering PBT's GET /tasks/ with `pages` in order (the last one repeats)."""
    answers = list(pages)

    def handler(url, params, headers):
        assert url == "http://pbt.invalid/api/v1/tasks/", url
        return answers.pop(0) if len(answers) > 1 else answers[0]

    return handler


def get_synced_task(task_id):
    """The HD Task copied from the PBT task `task_id`."""
    return frappe.get_doc("HD Task", {"pbt_task_id": str(task_id)})


def _pbt_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class FakePBTServer:
    """In-memory PBT for mock_external_api, answering like the documented API.

    GET /tasks/ filters `updated_since` inclusively and orders by (updated_at, task_id); GET /projects/ lists
    `projects` ({id: name}, by default the projects of the tasks); GET /projects/{id}/tasks/ lists that
    project's tasks or answers 404 "Project not found.". `responses[path]` (a FakeResponse, or a callable
    taking (path, params)) replaces the answer for one path; `requests` records (path, params)."""

    def __init__(self, tasks=(), projects: dict | None = None):
        self.tasks = {str(t["task_id"]): dict(t) for t in tasks}
        self.projects = projects
        self.responses = {}
        self.requests = []

    def add(self, *tasks):
        for task in tasks:
            self.tasks[str(task["task_id"])] = dict(task)

    def delete(self, *task_ids):
        for task_id in task_ids:
            self.tasks.pop(str(task_id), None)

    def project_names(self) -> dict:
        if self.projects is not None:
            return {str(k): v for k, v in self.projects.items()}
        return {str(t["project_id"]): t["project_name"] for t in self.tasks.values()}

    def __call__(self, url, params, headers):
        assert url.startswith("http://pbt.invalid/"), url
        path = url.removeprefix("http://pbt.invalid")
        self.requests.append((path, dict(params)))
        if path in self.responses:
            answer = self.responses[path]
            return answer(path, params) if callable(answer) else answer
        page, size = int(params.get("page", 1)), int(params.get("page_size", 20))
        if path == "/api/v1/tasks/":
            since = params.get("updated_since")
            rows = [t for t in self.tasks.values() if not since or _pbt_time(t["updated_at"]) >= _pbt_time(since)]
            rows.sort(key=lambda t: (_pbt_time(t["updated_at"]), int(t["task_id"])))
            return self.page(rows, page, size)
        if path == "/api/v1/projects/":
            rows = [pbt_project(pid, name) for pid, name in sorted(self.project_names().items())]
            return self.page(rows, page, size)
        project_id = path.removeprefix("/api/v1/projects/").removesuffix("/tasks/")
        assert path == f"/api/v1/projects/{project_id}/tasks/", path
        if project_id not in self.project_names():
            return FakeResponse({"status": "error", "message": "Project not found.", "data": None}, 404)
        rows = sorted((t for t in self.tasks.values() if str(t["project_id"]) == project_id), key=lambda t: int(t["task_id"]))
        return self.page(rows, page, size)

    @staticmethod
    def page(rows: list, page: int, size: int) -> FakeResponse:
        total_pages = max(1, -(-len(rows) // size))
        response = pbt_page(rows[(page - 1) * size : page * size], page=page, total_pages=total_pages, count=len(rows))
        response.body["data"]["page_size"] = size
        return response


def reset_pbt_sync_state():
    """Clear the PBT sync's pause, failure count and the rolling-hour request log: they live in Redis, so a test's
    rollback does not undo them."""
    from helpdesk.integrations.external import pbt, pbt_task_sync

    frappe.cache.delete_value([pbt_task_sync.PAUSE_KEY, pbt_task_sync.FAILURES_KEY])
    frappe.cache.delete(frappe.cache.make_key(pbt.REQUEST_LOG_KEY))


def aira_employee(employee_id: str = "EMP1", email: str | None = "employee@example.com", is_active: bool = True):
    """One record of AIRA HRMS's GET /api/external/employees/ as in AIRA's fictional sample (2026-12-23), including
    the fields Helpdesk must not keep."""
    return {
        "employee_id": employee_id,
        "full_name": f"Employee {employee_id}",
        "first_name": "Employee",
        "last_name": employee_id,
        "email": email,
        "phone": "0000000000",
        "department": "Sample Department",
        "designation": "Sample Title",
        "role": "Sample Title",
        "branch": "Sample Branch",
        "reporting_manager_employee_id": None,
        "date_of_joining": "2026-01-01",
        "employment_type": "Permanent",
        "is_active": is_active,
        "exit_date": None if is_active else "2026-06-30",
        "updated_at": "2026-01-01T10:00:00+05:30",
    }


def aira_directory(rows: list, page_size: int = 100, fail_page: int | None = None, details: dict | None = None):
    """Handler for mock_external_api answering AIRA's employee list like the documented API: `page_size` per page,
    sorted by employee_id, inactive rows only with include_inactive=true, a page past the end repeating the last
    page. `fail_page` answers that page with HTTP 500. The detail endpoint answers with the first row of that id
    (or `details[id]`, to fake a record that changed in between), 404 for an unknown id."""
    list_url = "http://hrms.invalid/api/external/employees/"

    def handler(url, params, headers):
        assert url.startswith(list_url), url
        if url != list_url:
            employee_id = url[len(list_url) :].rstrip("/")
            record = (details or {}).get(employee_id) or next((r for r in rows if r["employee_id"] == employee_id), None)
            if not record:
                return FakeResponse({"status": "error", "message": "Employee not found.", "data": {}}, 404)
            return FakeResponse({"status": "success", "message": "Employee retrieved.", "data": record})
        page = int(params.get("page", 1))
        if page == fail_page:
            return FakeResponse({"status": "error", "message": "Server error", "data": {}}, 500)
        listed = [r for r in rows if r["is_active"] or params.get("include_inactive") == "true"]
        listed = sorted(listed, key=lambda r: str(r["employee_id"]))
        total_pages = max(1, -(-len(listed) // page_size))
        page = min(page, total_pages)
        results = listed[(page - 1) * page_size : page * page_size]
        return FakeResponse(
            {
                "status": "success",
                "message": "Employees retrieved.",
                "data": {"count": len(listed), "page": page, "page_size": page_size, "total_pages": total_pages, "results": results},
            }
        )

    return handler


def confirm_aira_link_as(user: str, agent_user: str, employee_id: str, email: str | None = None, rows=()):
    """Confirm `agent_user`'s AIRA link to `employee_id` through the HD Agent form's action, as `user`, with AIRA mocked
    to list that active employee with `email` (default: the agent's own email) plus `rows`. Returns the HD Agent."""
    from helpdesk.api.aira_link import confirm_aira_link

    listed = [aira_employee(employee_id.strip(), email or agent_user), *rows]
    frappe.set_user(user)
    try:
        with mock_external_api(aira_directory(listed)):
            confirm_aira_link(frappe.db.get_value("HD Agent", {"user": agent_user}), employee_id, verified=1)
    finally:
        frappe.set_user("Administrator")
    return frappe.get_doc("HD Agent", {"user": agent_user})


def set_agent_active(user: str, active: bool, as_user: str = "Administrator"):
    """Set the user's HD Agent active or inactive through a normal save (so its hooks and checks run), acting as
    `as_user`."""
    frappe.set_user(as_user)
    try:
        agent = frappe.get_doc("HD Agent", {"user": user})
        agent.is_active = int(active)
        agent.save()
    finally:
        frappe.set_user("Administrator")


UNCHANGED = object()


def set_agent_aira_link_as(user: str, agent_user: str, status=UNCHANGED, employee_id=UNCHANGED, **values):
    """Save `agent_user`'s AIRA link (status, employee id and any other `aira_*` fields given) as `user`, through
    the normal save with its permission checks and task reassignment. Returns the saved HD Agent."""
    frappe.set_user(user)
    try:
        agent = frappe.get_doc("HD Agent", {"user": agent_user})
        if status is not UNCHANGED:
            agent.aira_link_status = status
        if employee_id is not UNCHANGED:
            agent.aira_employee_id = employee_id
        agent.update(values)
        agent.save()
        return agent
    finally:
        frappe.set_user("Administrator")
