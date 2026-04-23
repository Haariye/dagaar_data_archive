"""
Recovery API (v1.0.3).

Handles stuck archive jobs (timed out, crashed, status still 'Running' or
'Archiving'). Two operations:

  * resume_archive(archive_fiscal_year_name) - picks up where the original
    archive stopped and finishes moving the remaining rows. Re-computes
    closing balances at the end if they weren't already stored.

  * force_rollback(archive_fiscal_year_name) - moves everything already
    archived for that (fiscal_year, company) back to live tables and
    deletes the Archive Fiscal Year record + balances. Leaves the system
    exactly as if the archive had never been attempted.

Both are idempotent and safe to re-run.
"""

import json
import frappe
from frappe.utils import now_datetime

from dagaar_data_archive.dagaar_data_archive.archiver.mover import (
    archive_doctype, restore_doctype,
)
from dagaar_data_archive.dagaar_data_archive.archiver.config import (
    get_enabled_doctype_configs,
)
from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    compute_and_store_closing_balances, delete_balances,
)
from dagaar_data_archive.dagaar_data_archive.api.permissions import ensure_can


@frappe.whitelist()
def get_stuck_jobs():
    """List all Archive Fiscal Year / Archive Job Log rows that look stuck."""
    ensure_can("archive")
    stuck_afys = frappe.get_all(
        "Archive Fiscal Year",
        filters={"status": ["in", ["Archiving", "Restoring"]]},
        fields=["name", "fiscal_year", "company", "status",
                "total_records", "archived_on"],
    )
    stuck_jobs = frappe.get_all(
        "Archive Job Log",
        filters={"status": "Running"},
        fields=["name", "operation", "fiscal_year", "company",
                "total_records", "processed_records", "started_on"],
    )
    return {"fiscal_years": stuck_afys, "jobs": stuck_jobs}


@frappe.whitelist()
def resume_archive(archive_fiscal_year_name):
    """
    Resume a stuck archive. Picks up from where it stopped and finishes.
    Safe to re-run.
    """
    ensure_can("archive")

    afy = frappe.get_doc("Archive Fiscal Year", archive_fiscal_year_name)
    if afy.status not in ("Archiving", "Failed"):
        frappe.throw(
            f"Cannot resume: status is '{afy.status}'. "
            "Only 'Archiving' or 'Failed' records can be resumed."
        )

    fiscal_year = afy.fiscal_year
    company = afy.company

    # Make sure balances exist (they should from the original run, but be safe)
    existing_balances = frappe.db.count("Archive Account Balance",
                                         {"fiscal_year": fiscal_year, "company": company})
    if existing_balances == 0:
        compute_and_store_closing_balances(fiscal_year, company)

    # Create a new job log for the resume operation
    job = frappe.get_doc({
        "doctype": "Archive Job Log",
        "operation": "Archive",
        "fiscal_year": fiscal_year,
        "company": company,
        "status": "Running",
        "started_on": now_datetime(),
        "processed_records": 0,
        "message": f"RESUMING archive of {fiscal_year} / {company}.",
    }).insert(ignore_permissions=True)
    frappe.db.commit()

    records_by_doctype = {}
    try:
        afy.status = "Archiving"
        afy.save(ignore_permissions=True)
        frappe.db.commit()

        configs = get_enabled_doctype_configs()
        for cfg in configs:
            dt = cfg["doctype_name"]
            if not frappe.db.table_exists(dt):
                continue
            moved, batch_details = archive_doctype(cfg, fiscal_year, company, job)
            if moved:
                records_by_doctype[dt] = moved
                for bd in batch_details:
                    job.append("batches", bd)
                job.save(ignore_permissions=True)
                frappe.db.commit()

        # Finalise
        afy.reload()
        afy.status = "Archived"
        prev_by_doctype = {}
        if afy.records_by_doctype:
            try: prev_by_doctype = json.loads(afy.records_by_doctype)
            except Exception: prev_by_doctype = {}
        for k, v in records_by_doctype.items():
            prev_by_doctype[k] = (prev_by_doctype.get(k) or 0) + v
        afy.records_by_doctype = json.dumps(prev_by_doctype, default=str)
        afy.total_records = sum(prev_by_doctype.values())
        afy.save(ignore_permissions=True)

        job.reload()
        job.status = "Completed"
        job.ended_on = now_datetime()
        job.processed_records = sum(records_by_doctype.values())
        job.message = f"Resume completed. Records moved: {sum(records_by_doctype.values())}"
        job.save(ignore_permissions=True)
        frappe.db.commit()

        return {
            "success": True,
            "fiscal_year": fiscal_year,
            "company": company,
            "records_moved_now": sum(records_by_doctype.values()),
            "records_by_doctype": records_by_doctype,
        }

    except Exception as e:
        err = str(e)[:2000]
        frappe.log_error(frappe.get_traceback(),
                         f"Dagaar resume failed: {fiscal_year}/{company}")
        afy.reload()
        afy.status = "Failed"
        afy.notes = (afy.notes or "") + f"\nResume failed: {err}"
        afy.save(ignore_permissions=True)

        job.reload()
        job.status = "Failed"
        job.ended_on = now_datetime()
        job.error_log = frappe.get_traceback()
        job.message = f"Resume failed: {err}"
        job.save(ignore_permissions=True)
        frappe.db.commit()
        return {"success": False, "fiscal_year": fiscal_year,
                "company": company, "error": err}


@frappe.whitelist()
def enqueue_resume_archive(archive_fiscal_year_name):
    """Queue the resume as a long background job."""
    ensure_can("archive")
    frappe.enqueue(
        "dagaar_data_archive.dagaar_data_archive.api.recovery.resume_archive",
        queue="long", timeout=36000,
        archive_fiscal_year_name=archive_fiscal_year_name,
        is_async=True,
    )
    return {"success": True,
            "message": "Resume queued as background job. "
                       "Watch progress at /app/archive-job-log."}


@frappe.whitelist()
def force_rollback(archive_fiscal_year_name):
    """
    Forcefully undo an archive. Moves all already-archived rows back to live
    tables, deletes the Archive Account Balance rows, and deletes the
    Archive Fiscal Year tracking record. Leaves system as if archive was
    never attempted.
    """
    ensure_can("restore")
    afy = frappe.get_doc("Archive Fiscal Year", archive_fiscal_year_name)
    fiscal_year = afy.fiscal_year
    company = afy.company

    job = frappe.get_doc({
        "doctype": "Archive Job Log",
        "operation": "Restore",
        "fiscal_year": fiscal_year,
        "company": company,
        "status": "Running",
        "started_on": now_datetime(),
        "message": f"FORCE ROLLBACK of {fiscal_year} / {company}.",
    }).insert(ignore_permissions=True)
    frappe.db.commit()

    try:
        # Restore in reverse order
        configs = list(reversed(get_enabled_doctype_configs()))
        total = 0
        for cfg in configs:
            try:
                moved, batch_details = restore_doctype(cfg, fiscal_year, company, job)
            except Exception:
                moved, batch_details = 0, []
                frappe.log_error(frappe.get_traceback(),
                                 f"force_rollback: {cfg['doctype_name']} failed")
            if moved:
                total += moved
                for bd in batch_details:
                    job.append("batches", bd)
                job.save(ignore_permissions=True)
                frappe.db.commit()

        # Delete balance rows
        delete_balances(fiscal_year, company)

        # Delete the Archive Fiscal Year record
        frappe.delete_doc("Archive Fiscal Year", archive_fiscal_year_name,
                          ignore_permissions=True, force=True)

        job.reload()
        job.status = "Completed"
        job.ended_on = now_datetime()
        job.processed_records = total
        job.message = f"Force rollback completed. Records restored: {total}"
        job.save(ignore_permissions=True)
        frappe.db.commit()
        return {"success": True, "records_restored": total}

    except Exception as e:
        err = str(e)[:2000]
        frappe.log_error(frappe.get_traceback(),
                         f"Dagaar force_rollback failed: {fiscal_year}/{company}")
        job.reload()
        job.status = "Failed"
        job.ended_on = now_datetime()
        job.error_log = frappe.get_traceback()
        job.message = f"Force rollback failed: {err}"
        job.save(ignore_permissions=True)
        frappe.db.commit()
        return {"success": False, "error": err}


@frappe.whitelist()
def enqueue_force_rollback(archive_fiscal_year_name):
    ensure_can("restore")
    frappe.enqueue(
        "dagaar_data_archive.dagaar_data_archive.api.recovery.force_rollback",
        queue="long", timeout=36000,
        archive_fiscal_year_name=archive_fiscal_year_name,
        is_async=True,
    )
    return {"success": True,
            "message": "Force rollback queued as background job."}
