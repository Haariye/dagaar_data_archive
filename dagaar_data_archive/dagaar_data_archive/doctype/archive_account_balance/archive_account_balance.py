import frappe
from frappe.model.document import Document


class ArchiveAccountBalance(Document):
    def before_save(self):
        # Compute net balance
        self.net_balance = (self.closing_debit or 0) - (self.closing_credit or 0)
