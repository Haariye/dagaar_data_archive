"""
General utility whitelisted methods.
"""

import frappe


@frappe.whitelist()
def autofill_child_tables(config_name):
    """Auto-detect child tables on an Archive Doctype Config."""
    doc = frappe.get_doc("Archive Doctype Config", config_name)
    before = len(doc.child_tables or [])
    doc.autofill_child_tables()
    doc.save()
    after = len(doc.child_tables or [])
    return {"added": after - before, "total": after}


@frappe.whitelist()
def get_archive_summary():
    """Jinja-exposed: quick summary of archived state."""
    years = frappe.db.count("Archive Fiscal Year", {"status": "Archived"}) or 0
    records = frappe.db.sql(
        "SELECT COALESCE(SUM(total_records), 0) FROM `tabArchive Fiscal Year` "
        "WHERE status = 'Archived'"
    )[0][0] or 0
    return {"years": int(years), "records": int(records)}


@frappe.whitelist()
def get_archived_fiscal_years_for_doctype(doctype):
    """Return list of (fiscal_year, company) for which this doctype has archived rows."""
    from dagaar_data_archive.dagaar_data_archive.archiver.schema import (
        archive_table_exists, archive_table_name,
    )
    from dagaar_data_archive.dagaar_data_archive.archiver.constants import (
        ARCHIVE_META_FY_COL,
    )
    if not archive_table_exists(doctype):
        return []
    table = archive_table_name(doctype)
    has_company = frappe.db.sql(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema=DATABASE() AND table_name=%s AND column_name='company'",
        (table,),
    )[0][0]
    if has_company:
        rows = frappe.db.sql(
            f"SELECT DISTINCT `{ARCHIVE_META_FY_COL}` AS fiscal_year, company "
            f"FROM `{table}` ORDER BY `{ARCHIVE_META_FY_COL}` DESC",
            as_dict=True,
        )
    else:
        rows = frappe.db.sql(
            f"SELECT DISTINCT `{ARCHIVE_META_FY_COL}` AS fiscal_year, '' AS company "
            f"FROM `{table}` ORDER BY `{ARCHIVE_META_FY_COL}` DESC",
            as_dict=True,
        )
    return [dict(r) for r in rows]
