import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime, time_diff_in_seconds


class ArchiveJobLog(Document):
    def before_save(self):
        if self.started_on and self.ended_on:
            try:
                self.duration_seconds = time_diff_in_seconds(self.ended_on, self.started_on)
            except Exception:
                self.duration_seconds = 0

        if self.total_records and self.total_records > 0:
            self.progress_percent = round(
                (self.processed_records or 0) * 100.0 / self.total_records, 2
            )
        else:
            self.progress_percent = 0
