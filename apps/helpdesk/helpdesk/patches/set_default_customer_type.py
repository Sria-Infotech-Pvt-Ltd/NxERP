import frappe


def execute():
    """Backfill customer_type for existing customers created before the field existed.

    Phase 8D: the branch that copied the type from a linked ERPNext Customer is gone with the in-process sync. The patch has already run on
    every existing site, and a new site starts with the default.
    """
    set_default_customer_type()


def set_default_customer_type():
    """Default any remaining customers without a customer_type to "Company"."""
    frappe.db.set_value(
        "HD Customer",
        {"customer_type": ["is", "not set"]},
        "customer_type",
        "Company",
        update_modified=False,
    )
