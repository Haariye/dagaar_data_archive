import frappe
from frappe.model.document import Document


class DataArchiveSettings(Document):
    """Singleton master control panel for archiving."""

    def validate(self):
        if self.batch_size is None or self.batch_size < 1:
            self.batch_size = 500
        if self.batch_size > 50000:
            frappe.throw("Batch size cannot exceed 50,000 rows.")

    def on_update(self):
        # Audit trail entry - settings changed
        try:
            from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
            log_audit(
                action="Settings Updated",
                details="Data Archive Settings were updated.",
            )
        except Exception:
            # Never block saving on audit failure
            frappe.log_error(frappe.get_traceback(), "Dagaar Archive: audit failure")
