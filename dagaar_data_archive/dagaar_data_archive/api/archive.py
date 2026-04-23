"""
Archive endpoints.

v1.0.3: start_archive now enqueues as a LONG BACKGROUND JOB by default.
This eliminates HTTP request timeouts that were leaving archives in a
half-completed state. The UI will show "Archive queued" and the user can
watch progress at /app/archive-job-log.

The old synchronous behaviour is still available via run_archive_sync()
for scripts / tests.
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
    """
    Enqueue an archive as a background job. Returns immediately so the
    HTTP request never times out, no matter how many rows need moving.
    """
    ensure_can("archive", company=company)
    if not fiscal_year:
        frappe.throw("Fiscal year is required.")

    # Validate before queueing - so the user sees bad input immediately
    try:
        validate_can_archive(fiscal_year, company or None)
    except ArchiveValidationError as e:
        frappe.throw(str(e))

    job = frappe.enqueue(
        "dagaar_data_archive.dagaar_data_archive.archiver.engine.run_archive",
        queue="long",
        timeout=36000,
        fiscal_year=fiscal_year,
        company=company or None,
        is_async=True,
    )
    return {
        "success": True,
        "enqueued": True,
        "job_id": getattr(job, "id", None),
        "message": (
            f"Archive of fiscal year {fiscal_year} has been queued as a "
            "background job. It will continue running even if you close "
            "this browser tab. Watch progress at Archive Job Log."
        ),
    }


@frappe.whitelist()
def run_archive_sync(fiscal_year, company=None):
    """Synchronous version - for scripts only, NOT for UI (will time out)."""
    ensure_can("archive", company=company)
    if not fiscal_year:
        frappe.throw("Fiscal year is required.")
    return run_archive(fiscal_year, company or None)


# Backwards-compatible alias
enqueue_archive = start_archive


@frappe.whitelist()
def preview_archive(fiscal_year, company=None):
    ensure_can("archive", company=company)
    try:
        validate_can_archive(fiscal_year, company or None)
    except ArchiveValidationError as e:
        return {"error": str(e), "counts": {}, "total": 0}
    counts = preview_archive_counts(fiscal_year, company or None)
    return {"counts": counts, "total": sum(counts.values())}
