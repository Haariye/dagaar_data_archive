"""
Scheduled job: auto-archive the year before last when a new fiscal year starts.
Runs daily from cron (02:00).
"""

import frappe
from frappe.utils import getdate, today

from dagaar_data_archive.dagaar_data_archive.archiver.validator import (
    get_current_fiscal_year,
)


def run_auto_archive_check():
    """
    If auto_archive_previous_year is enabled in settings:
    - Find the current fiscal year
    - Find the fiscal year whose year_end_date is one year before current's
      year_end_date (i.e. the year that ended most recently)
    - If that year is fully ended and not yet archived, archive it
    """
    try:
        settings = frappe.get_single("Data Archive Settings")
    except Exception:
        return

    if not settings.enable_archiving:
        return
    if not settings.auto_archive_previous_year:
        return

    current_fy = get_current_fiscal_year()
    if not current_fy:
        return

    current_start = frappe.db.get_value("Fiscal Year", current_fy, "year_start_date")
    if not current_start:
        return

    # Find fiscal year that ended just before current fiscal year started
    prior = frappe.db.sql(
        """
        SELECT name FROM `tabFiscal Year`
        WHERE year_end_date < %s
        ORDER BY year_end_date DESC
        LIMIT 1
        """,
        (current_start,),
    )
    if not prior:
        return

    target_fy = prior[0][0]

    # For each company, check if not yet archived
    companies = frappe.get_all("Company", pluck="name")
    for company in companies:
        if frappe.db.exists("Archive Fiscal Year", {
            "fiscal_year": target_fy,
            "company": company,
            "status": ["in", ["Archived", "Archiving"]],
        }):
            continue
        # Trigger archive
        try:
            from dagaar_data_archive.dagaar_data_archive.archiver.engine import run_archive
            frappe.enqueue(
                "dagaar_data_archive.dagaar_data_archive.archiver.engine.run_archive",
                queue="long",
                timeout=36000,
                fiscal_year=target_fy,
                company=company,
                is_async=True,
            )
            frappe.log_error(
                f"Auto-archive enqueued: {target_fy} / {company}",
                "Dagaar Archive: auto-archive",
            )
        except Exception:
            frappe.log_error(frappe.get_traceback(),
                             "Dagaar Archive: auto-archive enqueue failed")
