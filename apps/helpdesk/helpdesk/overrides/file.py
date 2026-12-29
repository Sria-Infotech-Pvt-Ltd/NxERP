from frappe.core.doctype.file.file import File

from helpdesk.helpdesk.doctype.hd_task.hd_task import file_has_permission


class HelpdeskFile(File):
    def is_downloadable(self):
        """Frappe's private-file download calls File's own check, which skips has_permission hooks and lets an
        uploader through; a file on a Project Budgeting task stays for super admins only."""
        return file_has_permission(self, "read") and super().is_downloadable()
