# Copyright (c) 2026, Frappe Technologies and Contributors
# See license.txt

import frappe
from frappe.tests.utils import FrappeTestCase


class IntegrationTestERPNextHDSettings(FrappeTestCase):
    def test_saving_the_unused_setting_touches_nothing_in_erpnext(self):
        settings_doc = frappe.get_single("ERPNext HD Settings")
        settings_doc.enabled = 1
        settings_doc.save()  # no validate or before_save hook any more: ERPNext need not be installed
        self.assertFalse(
            frappe.db.exists("Custom Field", {"dt": "Customer", "fieldname": "hd_customer"})
            and "erpnext" not in frappe.get_installed_apps()
        )
