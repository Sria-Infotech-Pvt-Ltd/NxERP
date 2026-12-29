from frappe.model.document import Document


class HDEmployeeAccess(Document):
    """Written only by helpdesk.integrations.external.employee_access (the sign-up, the first-login AIRA check and a
    Super Admin's decision); no role may create, change or delete it through Desk or /api/resource."""

    pass
