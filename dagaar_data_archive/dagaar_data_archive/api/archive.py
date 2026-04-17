"""
Whitelisted methods for archiving, called from JS.
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.archiver.engine import run_archive
from dagaar_data_archive.dagaar_data_archive.archiver.validator import (
    preview_archive_counts,
    validate_can_archive,
    ArchiveValidationError,
)
from dagaar_data_archive.dagaar_data_archive.api.permissions import ensure_can


@frappe.whitelist()
def start_archive(fiscal_year, company=None):
    """Start an archive operation synchronously.

    For very large datasets, consider running as a background job via
    frappe.enqueue; here we call directly so the UI can wait via its
    freeze_message.
    """
    ensure_can("archive", company=company)
    if not fiscal_year:
        frappe.throw("Fiscal year is required.")
    return run_archive(fiscal_year, company or None)


@frappe.whitelist()
def enqueue_archive(fiscal_year, company=None):
    """Enqueue an archive as a background job. Returns job id."""
    ensure_can("archive", company=company)
    if not fiscal_year:
        frappe.throw("Fiscal year is required.")
    job = frappe.enqueue(
        "dagaar_data_archive.dagaar_data_archive.archiver.engine.run_archive",
        queue="long",
        timeout=36000,
        fiscal_year=fiscal_year,
        company=company or None,
        is_async=True,
    )
    return {"success": True, "job_id": getattr(job, "id", None)}


@frappe.whitelist()
def preview_archive(fiscal_year, company=None):
    """Preview archive: counts per doctype + validation summary."""
    ensure_can("archive", company=company)
    try:
        validate_can_archive(fiscal_year, company or None)
    except ArchiveValidationError as e:
        return {"error": str(e), "counts": {}, "total": 0}
    counts = preview_archive_counts(fiscal_year, company or None)
    return {
        "counts": counts,
        "total": sum(counts.values()),
    }
