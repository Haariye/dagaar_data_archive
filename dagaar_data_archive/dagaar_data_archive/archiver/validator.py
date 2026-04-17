"""
Validator: checks whether a fiscal year is safe to archive.
"""

import frappe
from frappe.utils import getdate, today, nowdate

from dagaar_data_archive.dagaar_data_archive.archiver.config import (
    get_enabled_doctype_configs,
)


class ArchiveValidationError(Exception):
    pass


def get_fiscal_year_dates(fiscal_year):
    """Return (start_date, end_date) for a fiscal year record."""
    row = frappe.db.get_value(
        "Fiscal Year",
        fiscal_year,
        ["year_start_date", "year_end_date"],
        as_dict=True,
    )
    if not row:
        raise ArchiveValidationError(f"Fiscal Year '{fiscal_year}' does not exist.")
    return row.year_start_date, row.year_end_date


def get_current_fiscal_year(reference_date=None):
    """
    Return the Fiscal Year record that contains the reference date.
    Defaults to today.
    """
    d = getdate(reference_date or today())
    rows = frappe.db.sql(
        "SELECT name, year_start_date, year_end_date FROM `tabFiscal Year` "
        "WHERE %s BETWEEN year_start_date AND year_end_date "
        "ORDER BY year_start_date DESC LIMIT 1",
        (d,),
        as_dict=True,
    )
    if rows:
        return rows[0].name
    return None


def validate_can_archive(fiscal_year, company=None):
    """
    Run all pre-archive validations. Raises ArchiveValidationError on failure.
    """
    # 1. Fiscal year must exist
    start_date, end_date = get_fiscal_year_dates(fiscal_year)

    # 2. Must be in the past (end_date < today)
    if getdate(end_date) >= getdate(today()):
        raise ArchiveValidationError(
            f"Fiscal year '{fiscal_year}' ends on {end_date} which is not in "
            f"the past. Only fiscal years that have fully ended can be archived."
        )

    # 3. Must not be the current fiscal year
    current = get_current_fiscal_year()
    if current == fiscal_year:
        raise ArchiveValidationError(
            f"Fiscal year '{fiscal_year}' is the current fiscal year. "
            "The current fiscal year cannot be archived."
        )

    # 4. Must not already be archived for the same company (unless company is None)
    filters = {"fiscal_year": fiscal_year, "status": ["in", ["Archived", "Archiving"]]}
    if company:
        filters["company"] = company
    if frappe.db.exists("Archive Fiscal Year", filters):
        raise ArchiveValidationError(
            f"Fiscal year '{fiscal_year}'"
            + (f" for company '{company}'" if company else "")
            + " is already archived (or an archive job is in progress)."
        )

    # 5. No draft/pending documents in archivable doctypes for this fiscal year
    configs = get_enabled_doctype_configs()
    drafts_found = []
    for cfg in configs:
        if not cfg.get("is_submittable_doctype"):
            continue
        dt = cfg["doctype_name"]
        date_field = cfg["date_field"]
        if not frappe.db.has_column(dt, date_field):
            continue
        where_company = ""
        params = [start_date, end_date]
        if company and frappe.db.has_column(dt, "company"):
            where_company = " AND `company` = %s"
            params.append(company)
        count = frappe.db.sql(
            f"SELECT COUNT(*) FROM `tab{dt}` "
            f"WHERE `{date_field}` BETWEEN %s AND %s "
            f"AND docstatus = 0{where_company}",
            tuple(params),
        )[0][0]
        if count:
            drafts_found.append(f"{dt}: {count}")
    if drafts_found:
        raise ArchiveValidationError(
            "Draft documents found in the fiscal year. Please submit or "
            "delete them before archiving:\n" + "\n".join(drafts_found)
        )

    return True


def validate_can_restore(archive_fiscal_year_name):
    """Validate a restore can proceed."""
    row = frappe.db.get_value(
        "Archive Fiscal Year",
        archive_fiscal_year_name,
        ["fiscal_year", "company", "status"],
        as_dict=True,
    )
    if not row:
        raise ArchiveValidationError(
            f"Archive record '{archive_fiscal_year_name}' does not exist."
        )
    if row.status != "Archived":
        raise ArchiveValidationError(
            f"Cannot restore: status is '{row.status}', expected 'Archived'."
        )
    return True


def preview_archive_counts(fiscal_year, company=None):
    """
    Return dict of {doctype: row_count} for the upcoming archive.
    Used by the UI to preview before confirming.
    """
    start_date, end_date = get_fiscal_year_dates(fiscal_year)
    configs = get_enabled_doctype_configs()
    counts = {}
    for cfg in configs:
        dt = cfg["doctype_name"]
        date_field = cfg["date_field"]
        if not frappe.db.table_exists(dt):
            continue
        if not frappe.db.has_column(dt, date_field):
            continue

        where_parts = [f"`{date_field}` BETWEEN %s AND %s"]
        params = [start_date, end_date]

        if cfg.get("is_submittable_doctype"):
            if cfg.get("archive_cancelled"):
                where_parts.append("docstatus IN (1, 2)")
            else:
                where_parts.append("docstatus = 1")

        if company and frappe.db.has_column(dt, "company"):
            where_parts.append("`company` = %s")
            params.append(company)

        additional = cfg.get("additional_filters") or ""
        if additional.strip():
            where_parts.append("(" + additional.strip() + ")")

        where_sql = " AND ".join(where_parts)
        cnt = frappe.db.sql(
            f"SELECT COUNT(*) FROM `tab{dt}` WHERE {where_sql}",
            tuple(params),
        )[0][0]
        if cnt:
            counts[dt] = int(cnt)
    return counts
