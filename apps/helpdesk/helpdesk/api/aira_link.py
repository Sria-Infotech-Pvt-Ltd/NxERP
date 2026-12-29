"""Agent Manager actions on an agent's AIRA link, used by the HD Agent form. Each one checks the manager again in
helpdesk.integrations.external.aira_link and in HDAgent.protect_aira_mapping."""

import frappe

from helpdesk.integrations.external import aira_link
from helpdesk.utils import agent_manager_only


@frappe.whitelist(methods=["POST"])
@agent_manager_only
def check_aira_candidate(agent: str, employee_id: str) -> dict:
    """Read AIRA and describe the employee a manager is about to confirm. Returns no email."""
    return aira_link.describe_candidate(agent, employee_id)


@frappe.whitelist(methods=["POST"])
@agent_manager_only
def confirm_aira_link(agent: str, employee_id: str, verified: int = 0) -> dict:
    return aira_link.confirm(agent, employee_id, verified)


@frappe.whitelist(methods=["POST"])
@agent_manager_only
def pause_aira_link(agent: str, reason: str) -> dict:
    return aira_link.pause(agent, reason)


@frappe.whitelist(methods=["POST"])
@agent_manager_only
def remove_aira_link(agent: str) -> dict:
    return aira_link.remove(agent)
