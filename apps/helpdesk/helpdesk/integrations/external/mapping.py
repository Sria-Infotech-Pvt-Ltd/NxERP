import frappe


def map_aira_employees_to_users(employee_ids: list[str]) -> dict[str, str]:
    """{AIRA employee id: user} for each id that an Agent Manager confirmed on an active Help Desk agent whose user
    is enabled.

    This is the only link between an AIRA (HRMS) employee and a Help Desk user. It is never guessed from an
    email or a name, and a suggested, paused or unconfirmed id links nobody."""
    employee_ids = list({e for e in employee_ids if e})
    if not employee_ids:
        return {}
    agents = frappe.get_all(
        "HD Agent",
        filters={"aira_employee_id": ["in", employee_ids], "aira_link_status": "Confirmed", "is_active": 1},
        fields=["aira_employee_id", "user"],
    )
    enabled = set(
        frappe.get_all("User", filters={"name": ["in", [a.user for a in agents] or [""]], "enabled": 1}, pluck="name")
    )
    return {a.aira_employee_id: a.user for a in agents if a.user in enabled}


def map_aira_employee_to_user(employee_id: str | None) -> str | None:
    """The user of the active agent with a Confirmed AIRA link to `employee_id`, else None."""
    return map_aira_employees_to_users([employee_id]).get(employee_id) if employee_id else None
