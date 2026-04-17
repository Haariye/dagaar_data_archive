import frappe
from frappe.model.document import Document


class ArchivePermissionRule(Document):
    def validate(self):
        if self.applies_to_type == "Role" and not self.role:
            frappe.throw("Role is required when rule applies to a role.")
        if self.applies_to_type == "User" and not self.user:
            frappe.throw("User is required when rule applies to a user.")
        if self.applies_to_type == "Multiple Users" and not self.users:
            frappe.throw("At least one user is required.")
        if not self.apply_to_all_companies and not self.company:
            frappe.throw("Select a company, or enable 'Apply to all companies'.")
