"""
Top-level archive / restore orchestration (v1.0.5).

Hardening changes vs v1.0.4:
  * Restore ALWAYS removes synthetic opening rows at the START, before any
    data movement. This is unconditional and idempotent - even if the
    previous archive never injected, this is a no-op.
  * Restore success path confirms removal with a verification count.
  * Restore failure path ALSO removes synthetic rows so a half-restored
    year doesn't leave garbage opening rows in live GL.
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
    archive_doctype, restore_doctype,
)
from dagaar_data_archive.dagaar_data_archive.archiver.config import (
    get_enabled_doctype_configs,
)
from dagaar_data_archive.dagaar_data_archive.archiver.opening_injector import (
    inject_opening_entries,
    remove_opening_entries,
    count_opening_entries,
)


def _list_companies(company=None):
    return [company] if company else frappe.get_all("Company", pluck="name")


def run_archive(fiscal_year, company=None):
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
        results.append(_archive_one_company(fiscal_year, co))

    total = sum(r.get("total_records", 0) for r in results if r.get("success"))
    return {"success": any(r.get("success") for r in results),
            "fiscal_year": fiscal_year, "results": results,
            "total_records": total}


def _archive_one_company(fiscal_year, company):
    start_date, end_date = get_fiscal_year_dates(fiscal_year)

    afy = frappe.get_doc({
        "doctype": "Archive Fiscal Year",
        "fiscal_year": fiscal_year, "company": company, "status": "Archiving",
        "year_start_date": start_date, "year_end_date": end_date,
        "archived_on": now_datetime(), "archived_by": frappe.session.user,
    })
    afy.insert(ignore_permissions=True)
    frappe.db.commit()

    counts = preview_archive_counts(fiscal_year, company)
    total_expected = sum(counts.values())

    job = frappe.get_doc({
        "doctype": "Archive Job Log",
        "operation": "Archive", "fiscal_year": fiscal_year, "company": company,
        "status": "Running", "started_on": now_datetime(),
        "total_records": total_expected, "processed_records": 0,
        "message": f"Archiving fiscal year {fiscal_year} for {company}.",
    })
    job.insert(ignore_permissions=True)
    frappe.db.commit()

    try:
        from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
        log_audit(action="Archive Started", fiscal_year=fiscal_year,
                  company=company, details=f"Expected: {total_expected}")
    except Exception: pass

    records_by_doctype = {}

    try:
        # BEFORE anything: scrub any previous synthetic rows for this year
        # (e.g. leftovers from a past attempt). Guarantees clean slate.
        remove_opening_entries(fiscal_year, company)

        # Step 1: compute balances from live GL (full year present)
        balances_stored = compute_and_store_closing_balances(fiscal_year, company)

        # Step 2: inject synthetic opening GL rows for carry-forward
        opening_rows_inserted = inject_opening_entries(fiscal_year, company)

        # Step 3: move transactional rows into archive tables
        for cfg in get_enabled_doctype_configs():
            dt = cfg["doctype_name"]
            if not frappe.db.table_exists(dt):
                continue
            moved, batch_details = archive_doctype(cfg, fiscal_year, company, job)
            records_by_doctype[dt] = moved
            for bd in batch_details:
                job.append("batches", bd)
            if moved:
                job.save(ignore_permissions=True)
                frappe.db.commit()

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
            f"Archive completed. Balances: {balances_stored}. "
            f"Opening rows: {opening_rows_inserted}. "
            f"Records moved: {sum(records_by_doctype.values())}."
        )
        job.details_json = json.dumps(records_by_doctype, default=str)
        job.save(ignore_permissions=True)
        frappe.db.commit()

        try:
            from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
            log_audit(action="Archive Completed", fiscal_year=fiscal_year,
                      company=company,
                      records_count=sum(records_by_doctype.values()),
                      reference_doctype="Archive Fiscal Year",
                      reference_name=afy.name,
                      details=json.dumps(records_by_doctype, default=str))
        except Exception: pass

        _maybe_notify(fiscal_year, company, "Completed",
                      sum(records_by_doctype.values()))

        return {"success": True, "company": company, "fiscal_year": fiscal_year,
                "total_records": sum(records_by_doctype.values()),
                "records_by_doctype": records_by_doctype,
                "archive_fiscal_year": afy.name,
                "opening_rows_inserted": opening_rows_inserted}

    except Exception as e:
        error = str(e)[:2000]
        frappe.log_error(frappe.get_traceback(),
                         f"Dagaar Archive FAILED: {fiscal_year}/{company}")
        try:
            # Rollback: synthetic rows first, then any moved rows, then balances
            remove_opening_entries(fiscal_year, company)
            for cfg in get_enabled_doctype_configs():
                if records_by_doctype.get(cfg["doctype_name"]):
                    try: restore_doctype(cfg, fiscal_year, company, None)
                    except Exception: pass
            delete_balances(fiscal_year, company)
        except Exception: pass

        afy.reload()
        afy.status = "Failed"
        afy.notes = f"Archive failed: {error}"
        afy.save(ignore_permissions=True)

        job.reload()
        job.status = "Failed"
        job.ended_on = now_datetime()
        job.error_log = frappe.get_traceback()
        job.message = f"Archive failed: {error}"
        job.save(ignore_permissions=True)
        frappe.db.commit()

        try:
            from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
            log_audit(action="Archive Failed", fiscal_year=fiscal_year,
                      company=company, details=error)
        except Exception: pass

        return {"success": False, "company": company,
                "fiscal_year": fiscal_year, "error": error}


def run_restore(archive_fiscal_year_name):
    validate_can_restore(archive_fiscal_year_name)

    afy = frappe.get_doc("Archive Fiscal Year", archive_fiscal_year_name)
    fiscal_year = afy.fiscal_year
    company = afy.company

    # MANDATORY FIRST STEP: remove any synthetic opening rows for this year.
    # Idempotent. If the archive never injected (edge case), this is a no-op.
    # This guarantees that by the end of a successful restore, NO synthetic
    # rows for this year remain in live GL.
    rows_before = count_opening_entries(fiscal_year, company)
    remove_opening_entries(fiscal_year, company)

    deactivate_balances(fiscal_year, company)

    afy.status = "Restoring"
    afy.save(ignore_permissions=True)
    frappe.db.commit()

    job = frappe.get_doc({
        "doctype": "Archive Job Log",
        "operation": "Restore", "fiscal_year": fiscal_year, "company": company,
        "status": "Running", "started_on": now_datetime(),
        "total_records": afy.total_records or 0, "processed_records": 0,
        "message": f"Restoring fiscal year {fiscal_year} for {company}. "
                   f"Synthetic opening rows removed at start: {rows_before}.",
    })
    job.insert(ignore_permissions=True)
    frappe.db.commit()

    try:
        from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
        log_audit(action="Restore Started", fiscal_year=fiscal_year,
                  company=company, reference_doctype="Archive Fiscal Year",
                  reference_name=archive_fiscal_year_name)
    except Exception: pass

    records_by_doctype = {}
    try:
        for cfg in list(reversed(get_enabled_doctype_configs())):
            moved, batch_details = restore_doctype(cfg, fiscal_year, company, job)
            if moved:
                records_by_doctype[cfg["doctype_name"]] = moved
                for bd in batch_details:
                    job.append("batches", bd)
                job.save(ignore_permissions=True)
                frappe.db.commit()

        # Belt-and-suspenders: even though we removed at the start, run it
        # again at the end to catch any pathological case where something
        # re-injected during the restore.
        final_remove = count_opening_entries(fiscal_year, company)
        if final_remove > 0:
            remove_opening_entries(fiscal_year, company)

        delete_balances(fiscal_year, company)

        afy.reload()
        afy.status = "Restored"
        afy.notes = (afy.notes or "") + f"\nRestored on {now_datetime()} by {frappe.session.user}."
        afy.save(ignore_permissions=True)

        job.reload()
        job.status = "Completed"
        job.ended_on = now_datetime()
        job.processed_records = sum(records_by_doctype.values())
        job.message = (
            f"Restore completed. Records: {sum(records_by_doctype.values())}. "
            f"Synthetic opening rows removed: {rows_before} (start) + "
            f"{final_remove} (end sweep)."
        )
        job.details_json = json.dumps(records_by_doctype, default=str)
        job.save(ignore_permissions=True)
        frappe.db.commit()

        try:
            from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
            log_audit(action="Restore Completed", fiscal_year=fiscal_year,
                      company=company,
                      records_count=sum(records_by_doctype.values()),
                      reference_doctype="Archive Fiscal Year",
                      reference_name=archive_fiscal_year_name)
        except Exception: pass

        _maybe_notify(fiscal_year, company, "Restored",
                      sum(records_by_doctype.values()))

        return {"success": True, "fiscal_year": fiscal_year,
                "company": company,
                "total_records": sum(records_by_doctype.values()),
                "records_by_doctype": records_by_doctype}

    except Exception as e:
        error = str(e)[:2000]
        frappe.log_error(frappe.get_traceback(),
                         f"Dagaar Restore FAILED: {fiscal_year}/{company}")

        # Failure cleanup: ensure no synthetic rows remain
        try: remove_opening_entries(fiscal_year, company)
        except Exception: pass

        afy.reload()
        afy.status = "Archived"
        afy.notes = (afy.notes or "") + f"\nRestore failed: {error}"
        afy.save(ignore_permissions=True)

        # Reactivate balances
        frappe.db.sql(
            "UPDATE `tabArchive Account Balance` SET is_active = 1 "
            "WHERE fiscal_year = %s AND company = %s",
            (fiscal_year, company),
        )

        job.reload()
        job.status = "Failed"
        job.ended_on = now_datetime()
        job.error_log = frappe.get_traceback()
        job.message = f"Restore failed: {error}"
        job.save(ignore_permissions=True)
        frappe.db.commit()

        try:
            from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
            log_audit(action="Restore Failed", fiscal_year=fiscal_year,
                      company=company, details=error)
        except Exception: pass

        return {"success": False, "fiscal_year": fiscal_year,
                "company": company, "error": error}


def _maybe_notify(fiscal_year, company, outcome, record_count):
    try:
        settings = frappe.get_single("Data Archive Settings")
        if not settings.notify_on_completion or not settings.notification_recipients:
            return
        recipients = [r.strip() for r in settings.notification_recipients.split(",") if r.strip()]
        if not recipients: return
        frappe.sendmail(
            recipients=recipients,
            subject=f"[Dagaar Archive] {outcome}: {fiscal_year} / {company}",
            message=(f"<p>Fiscal year <b>{fiscal_year}</b> for <b>{company}</b> "
                     f"has been <b>{outcome.lower()}</b>.</p>"
                     f"<p>Records affected: <b>{record_count}</b></p>"
                     f"<p>User: {frappe.session.user}</p>"),
        )
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Dagaar notify failed")
