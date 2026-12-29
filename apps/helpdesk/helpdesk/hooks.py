app_name = "helpdesk"
app_title = "Helpdesk"
app_publisher = "Frappe Technologies"
app_description = "Customer Service Software"
app_icon = "octicon octicon-file-directory"
app_color = "grey"
app_email = "hello@frappe.io"
app_license = "AGPLv3"
required_apps = ["telephony"]
require_type_annotated_api_methods = True

add_to_apps_screen = [
    {
        "name": "helpdesk",
        "logo": "/assets/helpdesk/nxerp_login/images/nxerp-mark.png",
        "title": "Helpdesk",
        "route": "/helpdesk",
        "has_permission": "helpdesk.api.permission.has_app_permission",
    }
]

get_site_info = "helpdesk.activation.get_site_info"

after_install = "helpdesk.setup.install.after_install"
# Employees: the first-login AIRA email check (helpdesk.integrations.external.employee_access).
on_session_creation = ["helpdesk.integrations.external.employee_access.on_login"]
after_migrate = [
    "helpdesk.search.build_index_in_background",
    "helpdesk.search.download_corpus",
]


# Full Text Search
# ------------------

sqlite_search = ["helpdesk.search_sqlite.HelpdeskSearch"]

scheduler_events = {
    "all": [
        "helpdesk.search.build_index_if_not_exists",
        "helpdesk.search.download_corpus",
    ],
    "daily": [
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.close_tickets_after_n_days",
        "helpdesk.helpdesk.doctype.hd_task.hd_task.notify_overdue_tasks",
    ],
    "hourly_long": [
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.update_sla_status_in_ticket"
    ],
    # Long queue: up to 300 Project Budgeting requests. Does nothing unless PBT_TASK_SYNC is 1.
    "daily_long": ["helpdesk.integrations.external.pbt_task_sync.reconcile_tasks"],
    "cron": {
        # The Project Budgeting jobs do nothing unless the site setting PBT_TASK_SYNC is 1.
        "*/5 * * * *": ["helpdesk.integrations.external.pbt_task_sync.sync_tasks"],
        "15 * * * *": ["helpdesk.integrations.external.aira_mapping.sync_aira_employee_ids"],
    },
}


website_route_rules = [
    {
        "from_route": "/helpdesk/<path:app_path>",
        "to_route": "helpdesk",
    },
]

user_invitation = {
    "allowed_roles": {
        "Agent Manager": [
            "Agent",
            "Agent Manager",
            "HD Customer",
            "HD Customer Manager",
        ],
        "System Manager": [
            "Agent",
            "Agent Manager",
            "System Manager",
            "HD Customer",
            "HD Customer Manager",
        ],
    },
    "after_accept": "helpdesk.helpdesk.hooks.user_invitation.after_accept",
    "extra_invite_params": ["customer", "contact"],
}

doc_events = {
    "Assignment Rule": {
        "on_trash": "helpdesk.extends.assignment_rule.on_assignment_rule_trash",
        "validate": "helpdesk.extends.assignment_rule.on_assignment_rule_validate",
    },
    "Customer": {
        "after_insert": "helpdesk.integrations.erpnext.customer.after_insert",
        "on_update": "helpdesk.integrations.erpnext.customer.on_update",
        "before_rename": "helpdesk.integrations.erpnext.customer.before_rename",
        "after_rename": "helpdesk.integrations.erpnext.customer.after_rename",
        "on_trash": "helpdesk.integrations.erpnext.customer.on_trash",
    },
    "User Permission": {
        "before_validate": "helpdesk.integrations.erpnext.user_permission.before_validate",
        "after_insert": "helpdesk.integrations.erpnext.user_permission.after_insert",
        "on_update": "helpdesk.integrations.erpnext.user_permission.on_update",
        "on_trash": "helpdesk.integrations.erpnext.user_permission.on_trash",
    },
    "DocShare": {
        "before_validate": "helpdesk.integrations.erpnext.doc_share.before_validate",
        "after_insert": "helpdesk.integrations.erpnext.doc_share.after_insert",
        "on_update": "helpdesk.integrations.erpnext.doc_share.on_update",
        "on_trash": "helpdesk.integrations.erpnext.doc_share.on_trash",
        "validate": "helpdesk.helpdesk.doctype.hd_task.hd_task.refuse_pbt_task_share",
    },
    "ToDo": {
        "before_insert": "helpdesk.helpdesk.doctype.hd_task.hd_task.refuse_pbt_task_assignment",
    },
    "Notification Log": {
        "before_insert": "helpdesk.extends.notification_log.before_insert",
    },
    "Comment": {
        "before_insert": "helpdesk.extends.comment.before_insert",
        "validate": "helpdesk.extends.comment.validate",
        "on_trash": "helpdesk.extends.comment.on_trash",
    },
}

# For List View
permission_query_conditions = {
    "HD Ticket": "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.permission_query",
    "HD Saved Reply": "helpdesk.helpdesk.doctype.hd_saved_reply.hd_saved_reply.permission_query",
    "HD Customer": "helpdesk.helpdesk.doctype.hd_customer.hd_customer.permission_query",
    "HD Task": "helpdesk.helpdesk.doctype.hd_task.hd_task.permission_query",
    "Comment": "helpdesk.helpdesk.doctype.hd_task.hd_task.comment_permission_query",
    "File": "helpdesk.helpdesk.doctype.hd_task.hd_task.file_permission_query",
}


has_permission = {
    "HD Task": "helpdesk.helpdesk.doctype.hd_task.hd_task.has_permission",
    "HD Agent": "helpdesk.helpdesk.doctype.hd_agent.hd_agent.has_permission",
    "HD Ticket": "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.has_permission",
    "HD Saved Reply": "helpdesk.helpdesk.doctype.hd_saved_reply.hd_saved_reply.has_permission",
    "HD Customer": [
        "helpdesk.helpdesk.doctype.hd_customer.hd_customer.has_permission",
        "helpdesk.employee_scope.read_only_for_employees",
    ],
    "Comment": "helpdesk.extends.comment.has_permission",
    # Employees read the Knowledge Base and Contacts but never change them (owner decision, 2026-12-29).
    "HD Article": "helpdesk.employee_scope.read_only_for_employees",
    "HD Article Category": "helpdesk.employee_scope.read_only_for_employees",
    "Contact": "helpdesk.employee_scope.read_only_for_employees",
    "File": "helpdesk.helpdesk.doctype.hd_task.hd_task.file_has_permission",
}

override_whitelisted_methods = {
    "frappe.realtime.has_permission": "helpdesk.overrides.realtime.has_permission",
    # the login page's "Sign up" registers the new account as an employee request (helpdesk.api.employee_access)
    "frappe.core.doctype.user.user.sign_up": "helpdesk.api.employee_access.sign_up",
}


notification_skip_email_types = [
    "Reaction",
    "Ticket Reopened",
]


# DocType Class
# ---------------
# Override standard doctype classes
override_doctype_class = {
    "Email Account": "helpdesk.overrides.email_account.CustomEmailAccount",
    "Assignment Rule": "helpdesk.overrides.assignment_rule.HelpdeskAssignmentRule",
    "User Invitation": "helpdesk.overrides.user_invitation.HelpdeskUserInvitation",
    "File": "helpdesk.overrides.file.HelpdeskFile",
}

ignore_links_on_delete = [
    "HD Notification",
    "HD Ticket Comment",
]

# setup wizard
# setup_wizard_requires = "assets/helpdesk/js/setup_wizard.js"
# setup_wizard_stages = "helpdesk.setup.setup_wizard.get_setup_stages"
setup_wizard_complete = "helpdesk.setup.setup_wizard.setup_complete"


# Testing
# ---------------

before_tests = "helpdesk.test_utils.before_tests"
auth_hooks = ["helpdesk.auth.authenticate"]
