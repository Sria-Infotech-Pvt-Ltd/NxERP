from helpdesk.setup.install import setup_employee_role


def execute():
    """Idempotent: creates or refreshes the HD Employee portal role."""
    setup_employee_role()
