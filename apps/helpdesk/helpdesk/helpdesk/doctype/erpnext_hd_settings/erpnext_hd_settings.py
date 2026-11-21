# Copyright (c) 2026, Frappe Technologies and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class ERPNextHDSettings(Document):
    """Kept so existing sites keep their (now unused) value. Since Phase 8D Helpdesk no longer syncs with ERPNext inside the process:
    customers come from NXERP through the Read API and changes go through its command API (helpdesk/integrations/shared)."""
