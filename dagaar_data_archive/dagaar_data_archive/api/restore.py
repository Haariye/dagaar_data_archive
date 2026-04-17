"""
Whitelisted methods for restoring archived fiscal years.
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.archiver.engine import run_restore
from dagaar_data_archive.dagaar_data_archive.api.permissions import ensure_can


@frappe.whitelist()
def start_restore(fiscal_year_name):
    """Restore an archived fiscal year synchronously."""
    if not fiscal_year_name:
        frappe.throw("fiscal_year_name is required.")
    company = frappe.db.get_value("Archive Fiscal Year", fiscal_year_name, "company")
    ensure_can("restore", company=company)
    return run_restore(fiscal_year_name)


@frappe.whitelist()
def enqueue_restore(fiscal_year_name):
    """Enqueue restore as background job."""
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
    return {"success": True, "job_id": getattr(job, "id", None)}
