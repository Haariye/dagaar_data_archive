"""
Top-level archive / restore orchestration.
Called by api.archive and api.restore.
"""

import json
import frappe
from frappe.utils import now_datetime

from dagaar_data_archive.dagaar_data_archive.archiver.validator import (
    validate_can_archive,
    validate_can_restore,
    get_fiscal_year_dates,
    preview_archive_counts,
    ArchiveValidationError,
)
from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    compute_and_store_closing_balances,
    deactivate_balances,
    delete_balances,
)
from dagaar_data_archive.dagaar_data_archive.archiver.mover import (
    archive_doctype,
    restore_doctype,
)
from dagaar_data_archive.dagaar_data_archive.archiver.config import (
    get_enabled_doctype_configs,
)


def _list_companies(company=None):
    """If company is given, return [company]. Else return all companies."""
    if company:
        return [company]
    return frappe.get_all("Company", pluck="name")


def run_archive(fiscal_year, company=None):
    """
    Main entry point. Archives a fiscal year for one company, or all companies.
    Returns summary dict.
    """
    if not frappe.db.get_single_value("Data Archive Settings", "enable_archiving"):
        frappe.throw("Archiving is disabled in Data Archive Settings.")

    companies = _list_companies(company)
    results = []
    for co in companies:
        try:
            validate_can_archive(fiscal_year, co)
        except ArchiveValidationError as e:
            results.append({"company": co, "success": False, "error": str(e)})
            continue
        result = _archive_one_company(fiscal_year, co)
        results.append(result)

    total_records = sum(r.get("total_records", 0) for r in results if r.get("success"))
    any_success = any(r.get("success") for r in results)

    return {
        "success": any_success,
        "fiscal_year": fiscal_year,
        "results": results,
        "total_records": total_records,
    }


def _archive_one_company(fiscal_year, company):
    """Archive a single (fiscal_year, company)."""
    start_date, end_date = get_fiscal_year_dates(fiscal_year)

    # Create Archive Fiscal Year tracking record
    afy = frappe.get_doc({
        "doctype": "Archive Fiscal Year",
        "fiscal_year": fiscal_year,
        "company": company,
        "status": "Archiving",
        "year_start_date": start_date,
        "year_end_date": end_date,
        "archived_on": now_datetime(),
        "archived_by": frappe.session.user,
    })
    afy.insert(ignore_permissions=True)
    frappe.db.commit()

    # Create job log
    counts = preview_archive_counts(fiscal_year, company)
    total_expected = sum(counts.values())

    job = frappe.get_doc({
        "doctype": "Archive Job Log",
        "operation": "Archive",
        "fiscal_year": fiscal_year,
        "company": company,
        "status": "Running",
        "started_on": now_datetime(),
        "total_records": total_expected,
        "processed_records": 0,
        "message": f"Archiving fiscal year {fiscal_year} for {company}.",
    })
    job.insert(ignore_permissions=True)
    frappe.db.commit()

    # Audit
    try:
        from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
        log_audit(
            action="Archive Started",
            fiscal_year=fiscal_year,
            company=company,
            details=f"Archive started. Expected records: {total_expected}",
        )
    except Exception:
        pass

    records_by_doctype = {}

    try:
        # Step 1: Compute closing balances BEFORE moving GL entries
        balances_stored = compute_and_store_closing_balances(fiscal_year, company)

        # Step 2: Move records, doctype by doctype, in order
        configs = get_enabled_doctype_configs()
        for cfg in configs:
            dt = cfg["doctype_name"]
            if not frappe.db.table_exists(dt):
                continue
            try:
                moved, batch_details = archive_doctype(cfg, fiscal_year, company, job)
                records_by_doctype[dt] = moved
                # append batch details to job log
                for bd in batch_details:
                    job.append("batches", bd)
                if moved:
                    job.save(ignore_permissions=True)
                    frappe.db.commit()
            except Exception as e:
                frappe.log_error(frappe.get_traceback(), f"Dagaar Archive: failed at {dt}")
                raise

        # Step 3: Mark success
        afy.reload()
        afy.status = "Archived"
        afy.total_records = sum(records_by_doctype.values())
        afy.records_by_doctype = json.dumps(records_by_doctype, default=str)
        afy.save(ignore_permissions=True)

        job.reload()
        job.status = "Completed"
        job.ended_on = now_datetime()
        job.processed_records = sum(records_by_doctype.values())
        job.message = (
            f"Archive completed. Balances computed: {balances_stored}. "
            f"Records moved: {sum(records_by_doctype.values())}."
        )
        job.details_json = json.dumps(records_by_doctype, default=str)
        job.save(ignore_permissions=True)
        frappe.db.commit()

        try:
            from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
            log_audit(
                action="Archive Completed",
                fiscal_year=fiscal_year,
                company=company,
                records_count=sum(records_by_doctype.values()),
                reference_doctype="Archive Fiscal Year",
                reference_name=afy.name,
                details=json.dumps(records_by_doctype, default=str),
            )
        except Exception:
            pass

        _maybe_notify(fiscal_year, company, "Completed",
                      sum(records_by_doctype.values()))

        return {
            "success": True,
            "company": company,
            "fiscal_year": fiscal_year,
            "total_records": sum(records_by_doctype.values()),
            "records_by_doctype": records_by_doctype,
            "archive_fiscal_year": afy.name,
        }

    except Exception as e:
        # Rollback: attempt to restore anything that may have been moved
        error_message = str(e)[:2000]
        frappe.log_error(frappe.get_traceback(),
                         f"Dagaar Archive: archive FAILED for {fiscal_year}/{company}")
        try:
            # Try best-effort rollback by restoring already-moved rows
            configs = get_enabled_doctype_configs()
            for cfg in configs:
                if records_by_doctype.get(cfg["doctype_name"]):
                    try:
                        restore_doctype(cfg, fiscal_year, company, None)
                    except Exception:
                        frappe.log_error(frappe.get_traceback(),
                                         "Dagaar Archive: rollback failed")
            # Remove the balances we stored
            delete_balances(fiscal_year, company)
        except Exception:
            pass

        afy.reload()
        afy.status = "Failed"
        afy.notes = f"Archive failed: {error_message}"
        afy.save(ignore_permissions=True)

        job.reload()
        job.status = "Failed"
        job.ended_on = now_datetime()
        job.error_log = frappe.get_traceback()
        job.message = f"Archive failed: {error_message}"
        job.save(ignore_permissions=True)
        frappe.db.commit()

        try:
            from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
            log_audit(
                action="Archive Failed",
                fiscal_year=fiscal_year,
                company=company,
                details=error_message,
            )
        except Exception:
            pass

        return {
            "success": False,
            "company": company,
            "fiscal_year": fiscal_year,
            "error": error_message,
        }


def run_restore(archive_fiscal_year_name):
    """Restore an archived fiscal year. Returns summary dict."""
    validate_can_restore(archive_fiscal_year_name)

    afy = frappe.get_doc("Archive Fiscal Year", archive_fiscal_year_name)
    fiscal_year = afy.fiscal_year
    company = afy.company

    # Deactivate balances immediately so reports switch back to live GL
    deactivate_balances(fiscal_year, company)

    afy.status = "Restoring"
    afy.save(ignore_permissions=True)
    frappe.db.commit()

    job = frappe.get_doc({
        "doctype": "Archive Job Log",
        "operation": "Restore",
        "fiscal_year": fiscal_year,
        "company": company,
        "status": "Running",
        "started_on": now_datetime(),
        "total_records": afy.total_records or 0,
        "processed_records": 0,
        "message": f"Restoring fiscal year {fiscal_year} for {company}.",
    })
    job.insert(ignore_permissions=True)
    frappe.db.commit()

    try:
        from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
        log_audit(
            action="Restore Started",
            fiscal_year=fiscal_year,
            company=company,
            reference_doctype="Archive Fiscal Year",
            reference_name=archive_fiscal_year_name,
        )
    except Exception:
        pass

    records_by_doctype = {}
    try:
        # Restore in REVERSE order of archive (children of dependencies first)
        configs = list(reversed(get_enabled_doctype_configs()))
        for cfg in configs:
            dt = cfg["doctype_name"]
            moved, batch_details = restore_doctype(cfg, fiscal_year, company, job)
            if moved:
                records_by_doctype[dt] = moved
                for bd in batch_details:
                    job.append("batches", bd)
                job.save(ignore_permissions=True)
                frappe.db.commit()

        # Final cleanup: delete the balance rows (not just deactivate)
        delete_balances(fiscal_year, company)

        afy.reload()
        afy.status = "Restored"
        afy.notes = (afy.notes or "") + f"\nRestored on {now_datetime()} by {frappe.session.user}."
        afy.save(ignore_permissions=True)

        job.reload()
        job.status = "Completed"
        job.ended_on = now_datetime()
        job.processed_records = sum(records_by_doctype.values())
        job.message = f"Restore completed. Records: {sum(records_by_doctype.values())}."
        job.details_json = json.dumps(records_by_doctype, default=str)
        job.save(ignore_permissions=True)
        frappe.db.commit()

        try:
            from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
            log_audit(
                action="Restore Completed",
                fiscal_year=fiscal_year,
                company=company,
                records_count=sum(records_by_doctype.values()),
                reference_doctype="Archive Fiscal Year",
                reference_name=archive_fiscal_year_name,
            )
        except Exception:
            pass

        _maybe_notify(fiscal_year, company, "Restored",
                      sum(records_by_doctype.values()))

        return {
            "success": True,
            "fiscal_year": fiscal_year,
            "company": company,
            "total_records": sum(records_by_doctype.values()),
            "records_by_doctype": records_by_doctype,
        }

    except Exception as e:
        error_message = str(e)[:2000]
        frappe.log_error(frappe.get_traceback(),
                         f"Dagaar Archive: restore FAILED for {fiscal_year}/{company}")

        afy.reload()
        afy.status = "Archived"  # back to Archived - user can try again
        afy.notes = (afy.notes or "") + f"\nRestore failed: {error_message}"
        afy.save(ignore_permissions=True)

        # Reactivate balances since we didn't complete
        from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
            compute_and_store_closing_balances,
        )
        # Rather than recompute, just flip is_active back on
        frappe.db.sql(
            "UPDATE `tabArchive Account Balance` SET is_active = 1 "
            "WHERE fiscal_year = %s AND company = %s",
            (fiscal_year, company),
        )

        job.reload()
        job.status = "Failed"
        job.ended_on = now_datetime()
        job.error_log = frappe.get_traceback()
        job.message = f"Restore failed: {error_message}"
        job.save(ignore_permissions=True)
        frappe.db.commit()

        try:
            from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
            log_audit(
                action="Restore Failed",
                fiscal_year=fiscal_year,
                company=company,
                details=error_message,
            )
        except Exception:
            pass

        return {
            "success": False,
            "fiscal_year": fiscal_year,
            "company": company,
            "error": error_message,
        }


def _maybe_notify(fiscal_year, company, outcome, record_count):
    """Send completion email if notifications are enabled."""
    try:
        settings = frappe.get_single("Data Archive Settings")
        if not settings.notify_on_completion:
            return
        if not settings.notification_recipients:
            return
        recipients = [r.strip() for r in settings.notification_recipients.split(",") if r.strip()]
        if not recipients:
            return
        subject = f"[Dagaar Archive] {outcome}: {fiscal_year} / {company}"
        body = (
            f"<p>Fiscal year <b>{fiscal_year}</b> for company <b>{company}</b> "
            f"has been <b>{outcome.lower()}</b>.</p>"
            f"<p>Records affected: <b>{record_count}</b></p>"
            f"<p>User: {frappe.session.user}</p>"
        )
        frappe.sendmail(recipients=recipients, subject=subject, message=body)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Dagaar Archive: notification failed")
