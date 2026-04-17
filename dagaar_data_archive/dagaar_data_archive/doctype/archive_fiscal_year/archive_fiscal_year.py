import frappe
from frappe.model.document import Document


class ArchiveFiscalYear(Document):
    def before_insert(self):
        if self.company and not self.company_code:
            self.company_code = frappe.db.get_value("Company", self.company, "abbr") or "X"

    def validate(self):
        if not self.company_code:
            self.company_code = frappe.db.get_value("Company", self.company, "abbr") or "X"

    def on_trash(self):
        # Prevent deletion if status is Archived - user must restore first
        if self.status == "Archived":
            frappe.throw(
                "Cannot delete an archived fiscal year. Please restore it first. "
                "Deleting this record would leave the archive tables orphaned."
            )
