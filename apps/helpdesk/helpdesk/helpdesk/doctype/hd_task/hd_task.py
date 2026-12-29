import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, getdate, now_datetime, today

from helpdesk.employee_scope import READ_PTYPES, approved_employee_id, is_restricted_employee
from helpdesk.integrations.external import hrms, pbt
from helpdesk.integrations.external.client import ExternalAPIError
from helpdesk.integrations.external.mapping import map_aira_employee_to_user

# (from_status, to_status). Moving to "Cancelled" is allowed from any status.
ALLOWED_TRANSITIONS = {
    ("Planned", "In Progress"),
    ("In Progress", "In Review"),
    ("In Progress", "Blocked"),
    ("Blocked", "In Progress"),
    ("In Review", "Completed"),
    ("In Review", "In Progress"),
}
CLOSED_STATUSES = ("Completed", "Cancelled")
MANAGER_ROLES = {"System Manager", "Agent Manager"}
STATUSES = ("Planned", "In Progress", "In Review", "Completed", "Blocked", "Cancelled")
PBT_SOURCE = "Project Budgeting"
LOCAL_SOURCE = "Helpdesk"


def is_valid_transition(old: str, new: str) -> bool:
    """The workflow rule alone. Used by HDTask.validate and by get_task's allowed_statuses."""
    return old != new and (new == "Cancelled" or (old, new) in ALLOWED_TRANSITIONS)


def reviewer_action_error(old, new, assigned_to, reviewer, user) -> str | None:
    """Why `user` may not approve or return a task that is in review, or None when they may.
    The one place this rule lives: HDTask.validate raises it, get_task uses it to hide options."""
    if old != "In Review" or new not in ("Completed", "In Progress"):
        return None
    if user == assigned_to and new == "Completed":
        return _("You cannot approve your own task")
    is_reviewer = bool(reviewer) and user == reviewer
    if not (is_reviewer or MANAGER_ROLES & set(frappe.get_roles(user))):
        return _("Only the reviewer or an Agent Manager can do this")
    return None


def allowed_statuses_for(doc, user: str | None = None) -> list[str]:
    """Statuses `user` may move this task to right now. Empty without write access.
    Mirrors HDTask.validate by calling the same helpers; the server still re-checks every change."""
    user = user or frappe.session.user
    if doc.get("pbt_task_id") or not frappe.has_permission("HD Task", "write", doc=doc, user=user):
        return []
    return [
        status
        for status in STATUSES
        if is_valid_transition(doc.status, status)
        and not reviewer_action_error(doc.status, status, doc.assigned_to, doc.reviewer, user)
    ]


class HDTask(Document):
    def before_validate(self):
        self.set_default_assignee()

    def validate(self):
        self.protect_pbt_task()
        self.set_source()
        self.validate_assignee_type()
        self.validate_pbt_project()
        self.validate_hrms_employee()
        self.validate_milestone()
        self.validate_dates()
        self.validate_status_transition()
        self.validate_blocked_reason()
        self.validate_users_enabled()
        self.protect_system_fields()
        self.update_completion()
        self.update_progress()

    def after_insert(self):
        self.notify_assignment()

    def on_update(self):
        self.record_status_reason()
        self.notify_assignment_change()
        self.notify_returned_from_review()

    def on_trash(self):
        self.protect_pbt_task_deletion()

    def set_default_assignee(self):
        # A Project Budgeting task is managed by Helpdesk administrators only (owner decision, 2026-12-28): it is
        # never given to an agent, whatever AIRA links exist. Its PBT assignee stays recorded in pbt_assignee_*
        # and hrms_employee_*. Set here, after Frappe has filled in the field's "current user" default on insert.
        if self.pbt_task_id:
            self.assigned_to = None
            return
        # A freelancer has no user account, so the creator must not be recorded as the assignee.
        # An HRMS employee is mapped to a user (or to nobody) in validate_hrms_employee.
        if (
            self.is_new()
            and not self.assigned_to
            and self.assignee_type != "Freelancer"
            and not self.hrms_employee_id
        ):
            self.assigned_to = frappe.session.user

    def protect_pbt_task(self):
        """Project Budgeting owns its tasks: only the sync may create one or change it."""
        if self.flags.from_pbt_sync:
            return
        previous = self.get_doc_before_save()
        if self.pbt_task_id or (previous and previous.pbt_task_id):
            frappe.throw(_("This task comes from Project Budgeting. Change it there."))

    def protect_pbt_task_deletion(self):
        """A task deleted here would come back only when PBT next changes it; a task deleted in PBT is cancelled
        by the daily check instead, so its comments and files stay."""
        if self.pbt_task_id and not self.flags.from_pbt_sync:
            frappe.throw(_("This task comes from Project Budgeting and cannot be deleted here."))

    def set_source(self):
        self.source = PBT_SOURCE if self.pbt_task_id else LOCAL_SOURCE

    def validate_assignee_type(self):
        if self.assignee_type == "Freelancer":
            # A Project Budgeting freelancer has no HD Task Freelancer record; the name is in pbt_assignee_name.
            if not self.freelancer and not self.pbt_task_id:
                frappe.throw(_("Select a freelancer for this task"))
            self.assigned_to = None
            self.department = None
            self.designation = None
            self.hrms_employee_id = None
        else:
            self.freelancer = None

    def validate_pbt_project(self):
        """The id is the reference; name and status are re-read from PBT so a client cannot spoof them.
        A synced task takes its project from the task feed, so nothing is looked up."""
        if self.pbt_task_id:
            return
        if not self.pbt_project_id:
            self.pbt_project_name = None
            self.pbt_project_status = None
            return
        if self.project:
            frappe.throw(_("Choose either a PBT project or a local project, not both"))
        if self.pbt_reference_unchanged():
            return

        project = self.fetch_external(pbt.get_project, self.pbt_project_id)
        if not project:
            frappe.throw(_("Project {0} was not found in PBT").format(self.pbt_project_id))
        self.pbt_project_name = project["project_name"]
        self.pbt_project_status = project["status"]

    def validate_hrms_employee(self):
        """Verify the employee in HRMS (AIRA) and assign the task to the agent with a Confirmed AIRA link to that
        employee id. An email never links an employee to a user, so an employee without a confirmed link leaves
        `assigned_to` empty. A synced task is mapped by the sync the same way, through `pbt_assignee_code`."""
        if self.pbt_task_id:
            return
        previous = self.get_doc_before_save()
        if (
            self.hrms_employee_id
            and previous
            and previous.hrms_employee_id == self.hrms_employee_id
            and previous.assigned_to != self.assigned_to
        ):
            # Handed to a Help Desk user directly: the HRMS employee no longer describes the assignee.
            self.hrms_employee_id = None

        if not self.hrms_employee_id:
            self.hrms_employee_name = None
            self.hrms_department = None
            self.hrms_designation = None
            return
        if previous and previous.hrms_employee_id == self.hrms_employee_id:
            return

        employee = self.fetch_external(hrms.get_employee, self.hrms_employee_id)
        if not employee:
            frappe.throw(_("Employee {0} was not found in HRMS").format(self.hrms_employee_id))
        self.hrms_employee_name = employee["employee_name"]
        self.hrms_department = employee["department"]
        self.hrms_designation = employee["designation"]
        self.assigned_to = map_aira_employee_to_user(employee["employee_id"])

    def pbt_reference_unchanged(self):
        previous = self.get_doc_before_save()
        return bool(previous and previous.pbt_project_id == self.pbt_project_id)

    @staticmethod
    def fetch_external(fn, *args):
        try:
            return fn(*args)
        except ExternalAPIError as e:
            frappe.throw(e.message, title=_("External service error"))

    def validate_milestone(self):
        if not self.milestone:
            return
        milestone_project = frappe.db.get_value("HD Task Milestone", self.milestone, "project")
        if milestone_project != self.project:
            frappe.throw(_("Milestone {0} does not belong to the selected project").format(self.milestone))

    def validate_dates(self):
        # Dates of a synced task are Project Budgeting's; refusing them would stop the sync.
        if self.start_date and self.due_date and not self.pbt_task_id:
            if getdate(self.due_date) < getdate(self.start_date):
                frappe.throw(_("Due Date cannot be earlier than Start Date"))

    def validate_status_transition(self):
        """The workflow is Helpdesk's; a synced task takes whatever status Project Budgeting has."""
        previous = self.get_doc_before_save()
        if not previous or self.pbt_task_id:
            return

        old, new = previous.status, self.status
        if old == new:
            return

        if not is_valid_transition(old, new):
            frappe.throw(
                _("Status cannot change from {0} to {1}").format(old, new),
                title=_("Invalid Status Change"),
            )

        if old == "In Review" and new in ("Completed", "In Progress"):
            self.validate_reviewer_action(new)

        if old == "In Review" and new == "In Progress":
            if not (self.flags.status_reason or "").strip():
                frappe.throw(_("A comment is required to return a task from review"))

    def validate_reviewer_action(self, new_status):
        """Approving or returning a task is limited to its reviewer or an Agent Manager."""
        error = reviewer_action_error(
            "In Review", new_status, self.assigned_to, self.reviewer, frappe.session.user
        )
        if error:
            frappe.throw(error, frappe.PermissionError)

    def validate_blocked_reason(self):
        if self.status != "Blocked":
            self.blocked_reason = None
        elif not (self.blocked_reason or "").strip():
            frappe.throw(_("Blocked Reason is required when a task is Blocked"))

    def validate_users_enabled(self):
        for fieldname in ("assigned_to", "reviewer"):
            user = self.get(fieldname)
            if user and not frappe.db.get_value("User", user, "enabled"):
                frappe.throw(_("{0} is disabled").format(user))

    def protect_system_fields(self):
        """completed_on / completed_by are server-owned; discard anything sent by the client."""
        previous = self.get_doc_before_save()
        self.completed_on = previous.completed_on if previous else None
        self.completed_by = previous.completed_by if previous else None

    def update_completion(self):
        if self.status == "Completed":
            if not self.completed_on:
                self.completed_on = now_datetime()
                self.completed_by = frappe.session.user
        else:
            self.completed_on = None
            self.completed_by = None

    def update_progress(self):
        if self.status == "Completed":
            self.progress = 100
            return

        total = len(self.checklist)
        done = sum(1 for row in self.checklist if row.done)
        # Half-up, so 1 of 8 (12.5%) always shows 13% rather than banker's 12%.
        self.progress = int(done * 100 / total + 0.5) if total else 0

    def record_status_reason(self):
        reason = (self.flags.status_reason or "").strip()
        if not reason:
            return
        previous = self.get_doc_before_save()
        if previous and previous.status != self.status:
            self.add_comment("Comment", reason)

    def is_overdue(self):
        return bool(
            self.due_date
            and getdate(self.due_date) < getdate(today())
            and self.status not in CLOSED_STATUSES
        )

    def notify_assignment(self):
        self.send_notification(
            self.assigned_to,
            _("{0} assigned you the task {1}").format(self.actor_name(), self.name),
            self.subject,
        )

    def notify_assignment_change(self):
        previous = self.get_doc_before_save()
        if previous and previous.assigned_to != self.assigned_to:
            self.notify_assignment()

    def notify_returned_from_review(self):
        previous = self.get_doc_before_save()
        if not previous:
            return
        if previous.status == "In Review" and self.status == "In Progress":
            self.send_notification(
                self.assigned_to,
                _("{0} returned task {1} from review").format(
                    self.actor_name(), self.name
                ),
                self.flags.status_reason,
            )

    def notify_overdue(self):
        subject = _("Task {0} is overdue (due {1})").format(self.name, self.due_date)
        already_sent = frappe.db.exists(
            "Notification Log",
            {
                "document_type": "HD Task",
                "document_name": self.name,
                "subject": subject,
            },
        )
        if already_sent:
            return
        self.send_notification(self.assigned_to, subject, self.subject)

    def actor_name(self):
        return frappe.utils.get_fullname(frappe.session.user)

    def send_notification(self, recipient, subject, content=None):
        """Best effort: a failed notification must never fail the task operation. The sync sends none."""
        if not recipient or recipient == frappe.session.user or self.flags.from_pbt_sync:
            return
        try:
            frappe.get_doc(
                {
                    "doctype": "Notification Log",
                    "type": "Alert",
                    "for_user": recipient,
                    "from_user": frappe.session.user,
                    "subject": subject,
                    "email_content": content or "",
                    "document_type": self.doctype,
                    "document_name": self.name,
                    "link": frappe.utils.get_url(f"/helpdesk/tasks/{self.name}"),
                }
            ).insert(ignore_permissions=True)
        except Exception:
            frappe.log_error(title="HD Task notification failed")

    @staticmethod
    def default_list_data():
        """Columns and fields the generic list view (helpdesk.api.doc.get_list_data) loads by default."""
        columns = [
            {"label": "ID", "type": "Data", "key": "name", "width": "minmax(0, 1.2fr)"},
            {"label": "Subject", "type": "Data", "key": "subject", "width": "minmax(0, 3fr)"},
            {"label": "Status", "type": "Select", "key": "status", "width": "minmax(0, 1.6fr)"},
            {"label": "Priority", "type": "Select", "key": "priority", "width": "minmax(0, 1.2fr)"},
            {
                "label": "Assigned To",
                "type": "Link",
                "options": "User",
                "key": "assigned_to",
                "width": "minmax(0, 2fr)",
            },
            {"label": "Due Date", "type": "Date", "key": "due_date", "width": "minmax(0, 1.4fr)"},
            {
                "label": "Project",
                "type": "Link",
                "options": "HD Task Project",
                "key": "project",
                "width": "minmax(0, 1.8fr)",
            },
            {"label": "PBT Project", "type": "Data", "key": "pbt_project_name", "width": "minmax(0, 1.8fr)"},
            {"label": "Employee", "type": "Data", "key": "hrms_employee_name", "width": "minmax(0, 1.8fr)"},
            {"label": "Source", "type": "Select", "key": "source", "width": "minmax(0, 1.4fr)"},
        ]
        rows = [
            "name",
            "subject",
            "status",
            "priority",
            "assigned_to",
            "due_date",
            "project",
            "pbt_project_name",
            "hrms_employee_name",
            "source",
            "modified",
            "creation",
        ]
        return {"columns": columns, "rows": rows}

    @staticmethod
    def assignee_filter_options():
        """Choices for the list's Assigned To quick filter: enabled users who hold the Agent role.
        Nothing for anyone who cannot list tasks, so the user list is not handed out."""
        user = frappe.session.user
        roles = set(frappe.get_roles(user))
        if not (user == "Administrator" or MANAGER_ROLES & roles or "Agent" in roles):
            return []
        agents = frappe.get_all(
            "Has Role", filters={"role": "Agent", "parenttype": "User"}, pluck="parent"
        )
        if not agents:
            return []
        return frappe.get_all(
            "User",
            filters={"name": ["in", agents], "enabled": 1, "user_type": "System User"},
            fields=["name", "full_name"],
            order_by="full_name asc",
        )

    @staticmethod
    def add_freelancer_names(rows):
        """Give list rows the freelancer's display name, which the generic list query cannot join."""
        ids = {row.get("freelancer") for row in rows if row.get("freelancer")}
        if not ids:
            return rows
        names = dict(
            frappe.get_all(
                "HD Task Freelancer",
                filters={"name": ["in", list(ids)]},
                fields=["name", "freelancer_name"],
                as_list=True,
            )
        )
        for row in rows:
            if row.get("freelancer"):
                row["freelancer_name"] = names.get(row["freelancer"]) or row["freelancer"]
        return rows


# Project Budgeting tasks are for super administrators only (owner decision, 2026-12-28): the Administrator user
# or a System Manager. The Agent Manager role alone never reaches them, nor do their comments, files,
# assignments or shares. One exception (owner decisions, 2026-12-29): an approved employee reads the Project
# Budgeting tasks of their own AIRA employee id, never changes them, and may add and see comments and files on them
# (Helpdesk-only notes; Project Budgeting never sees them).
PBT_TASK_ROLES = {"System Manager"}
NOT_A_PBT_TASK = "IFNULL(`tabHD Task`.`pbt_task_id`, '') = ''"
PBT_TASK_NAMES = "SELECT `name` FROM `tabHD Task` WHERE IFNULL(`pbt_task_id`, '') != ''"


def can_access_pbt_tasks(user: str | None = None) -> bool:
    user = user or frappe.session.user
    return user == "Administrator" or bool(PBT_TASK_ROLES & set(frappe.get_roles(user)))


def is_pbt_task(doc_or_name) -> bool:
    """Judged by the stored row as well as the document, so clearing the id in memory grants nothing."""
    if isinstance(doc_or_name, str):
        name, in_memory = doc_or_name, None
    else:
        name, in_memory = doc_or_name.get("name"), doc_or_name.get("pbt_task_id")
    return bool(in_memory or (name and frappe.db.get_value("HD Task", name, "pbt_task_id")))


def permission_query(user):
    if not user:
        user = frappe.session.user

    roles = set(frappe.get_roles(user))
    if can_access_pbt_tasks(user):
        return ""
    if MANAGER_ROLES & roles:
        return NOT_A_PBT_TASK

    escaped = frappe.db.escape(user)
    own_tasks = (
        f"({NOT_A_PBT_TASK} AND (`tabHD Task`.owner = {escaped} OR `tabHD Task`.assigned_to = {escaped}"
        f" OR `tabHD Task`.reviewer = {escaped}))"
    )
    if is_restricted_employee(user):
        parts = [own_tasks] if "Agent" in roles else []
        if employee_id := approved_employee_id(user):
            parts.append(
                f"(IFNULL(`tabHD Task`.`pbt_task_id`, '') != ''"
                f" AND `tabHD Task`.`hrms_employee_id` = {frappe.db.escape(employee_id)})"
            )
        return f"({' OR '.join(parts)})" if parts else "1=0"
    if "Agent" not in roles:
        return "1=0"
    return own_tasks


def has_permission(doc, user=None, ptype=None):
    if not user:
        user = frappe.session.user

    if can_access_pbt_tasks(user):
        return True
    if is_pbt_task(doc):
        return ptype in READ_PTYPES and is_employees_own_pbt_task(doc, user)
    roles = set(frappe.get_roles(user))
    if MANAGER_ROLES & roles:
        return True
    if "Agent" not in roles:
        return False
    # A new document has no owner yet; the role-level create check already passed. Employees do not create tasks.
    if ptype == "create":
        return not is_restricted_employee(user)

    # Judge access by what is stored: a pending reassignment in memory must not
    # revoke the current assignee's right to hand the task over.
    name = doc.get("name")
    stored = name and frappe.db.get_value(
        "HD Task", name, ["owner", "assigned_to", "reviewer"], as_dict=True
    )
    people = stored or doc
    return user in (people.owner, people.assigned_to, people.reviewer)


def is_employees_own_pbt_task(doc_or_name, user: str | None = None) -> bool:
    """A Project Budgeting task carrying the approved employee's own AIRA id, judged by the stored row."""
    if not is_restricted_employee(user):
        return False
    employee_id = approved_employee_id(user)
    name = doc_or_name if isinstance(doc_or_name, str) else doc_or_name.get("name")
    return bool(employee_id and name and frappe.db.get_value("HD Task", name, "hrms_employee_id") == employee_id)


def _not_on_a_pbt_task(table: str, doctype_field: str, name_field: str, hidden: str = PBT_TASK_NAMES) -> str:
    return (
        f"NOT (IFNULL(`{table}`.`{doctype_field}`, '') = 'HD Task'"
        f" AND IFNULL(`{table}`.`{name_field}`, '') IN ({hidden}))"
    )


def _hidden_pbt_tasks(user=None) -> str:
    """Project Budgeting tasks whose notes `user` may not see: all of them, except an employee's own."""
    if is_restricted_employee(user) and (employee_id := approved_employee_id(user)):
        return f"{PBT_TASK_NAMES} AND IFNULL(`hrms_employee_id`, '') != {frappe.db.escape(employee_id)}"
    return PBT_TASK_NAMES


def comment_permission_query(user=None, doctype=None):
    """Frappe lists comments by readable doctype, not by document; this hides those on PBT tasks."""
    if can_access_pbt_tasks(user):
        return ""
    return _not_on_a_pbt_task("tabComment", "reference_doctype", "reference_name", _hidden_pbt_tasks(user))


def file_permission_query(user=None, doctype=None):
    """Frappe lists files by readable doctype, not by document; this hides those on PBT tasks."""
    if can_access_pbt_tasks(user):
        return ""
    return _not_on_a_pbt_task("tabFile", "attached_to_doctype", "attached_to_name", _hidden_pbt_tasks(user))


def file_has_permission(doc, ptype=None, user=None, debug=False):
    """Frappe lets a file's uploader open it whatever the document; on a PBT task only super admins may, and the
    employee whose task it is."""
    if doc.get("attached_to_doctype") != "HD Task" or can_access_pbt_tasks(user):
        return True
    task = doc.get("attached_to_name") or ""
    return not is_pbt_task(task) or is_employees_own_pbt_task(task, user)


def can_add_notes(doc, user=None) -> bool:
    """Comments and files on a task: anyone who may edit it, a super admin, or (on a Project Budgeting task) the
    employee whose task it is. Notes never change the task itself."""
    if not doc.pbt_task_id:
        return bool(doc.has_permission("write", user=user))
    return can_access_pbt_tasks(user) or is_employees_own_pbt_task(doc, user)


def refuse_pbt_task_assignment(doc, method=None):
    """Desk's Assign To: a PBT task stays unassigned, whoever asks (Administrator included)."""
    if doc.reference_type == "HD Task" and doc.reference_name and is_pbt_task(doc.reference_name):
        frappe.throw(
            _("Tasks from Project Budgeting cannot be assigned in Helpdesk."), frappe.PermissionError
        )


def refuse_pbt_task_share(doc, method=None):
    """Sharing would hand a PBT task to someone who is not a super admin, whoever asks."""
    if doc.share_doctype == "HD Task" and doc.share_name and is_pbt_task(doc.share_name):
        frappe.throw(
            _("Tasks from Project Budgeting cannot be shared in Helpdesk."), frappe.PermissionError
        )


def notify_overdue_tasks():
    """Daily scheduler job; one notification per task per due date."""
    names = frappe.get_all(
        "HD Task",
        filters={
            "due_date": ["between", ["1900-01-01", add_days(today(), -1)]],
            "status": ["not in", CLOSED_STATUSES],
            "assigned_to": ["is", "set"],
            # Project Budgeting tracks its own deadlines; no reminder for synced tasks.
            "pbt_task_id": ["is", "not set"],
        },
        pluck="name",
    )
    for name in names:
        frappe.get_doc("HD Task", name).notify_overdue()
