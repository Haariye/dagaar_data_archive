"""
Restore endpoints (v1.0.3). Now enqueues as background job by default.
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.archiver.engine import run_restore
from dagaar_data_archive.dagaar_data_archive.api.permissions import ensure_can


@frappe.whitelist()
def start_restore(fiscal_year_name):
    """Enqueue a restore as a background job."""
    if not fiscal_year_name:
        frappe.throw("fiscal_year_name is required.")
    company = frappe.db.get_value("Archive Fiscal Year", fiscal_year_name, "company")
    ensure_can("restore", company=company)

    job = frappe.enqueue(
        "dagaar_data_archive.dagaar_data_archive.archiver.engine.run_restore",
        queue="long",
        timeout=36000,
        archive_fiscal_year_name=fiscal_year_name,
        is_async=True,
    )
    return {
        "success": True,
        "enqueued": True,
        "job_id": getattr(job, "id", None),
        "message": (
            f"Restore of {fiscal_year_name} has been queued as a background "
            "job. Watch progress at Archive Job Log."
        ),
    }


@frappe.whitelist()
def run_restore_sync(fiscal_year_name):
    """Synchronous version - for scripts only."""
    if not fiscal_year_name:
        frappe.throw("fiscal_year_name is required.")
    company = frappe.db.get_value("Archive Fiscal Year", fiscal_year_name, "company")
    ensure_can("restore", company=company)
    return run_restore(fiscal_year_name)


enqueue_restore = start_restore
