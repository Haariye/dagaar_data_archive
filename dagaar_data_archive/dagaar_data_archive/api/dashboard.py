"""
Dashboard data for the Data Archive Settings page.
"""

import frappe


@frappe.whitelist()
def get_dashboard_data():
    total_years = frappe.db.count("Archive Fiscal Year", {"status": "Archived"})
    total_records = (
        frappe.db.sql(
            "SELECT COALESCE(SUM(total_records), 0) FROM `tabArchive Fiscal Year` "
            "WHERE status = 'Archived'"
        )[0][0] or 0
    )
    total_companies = frappe.db.sql(
        "SELECT COUNT(DISTINCT company) FROM `tabArchive Fiscal Year` "
        "WHERE status = 'Archived'"
    )[0][0] or 0
    # Rough estimate: 2 KB per archived row
    space_saved_mb = round((int(total_records) * 2) / 1024, 2)
    return {
        "total_archived_years": int(total_years),
        "total_archived_records": int(total_records),
        "total_companies": int(total_companies),
        "space_saved_mb": space_saved_mb,
    }


@frappe.whitelist()
def get_archived_years():
    rows = frappe.get_all(
        "Archive Fiscal Year",
        fields=["name", "fiscal_year", "company", "total_records",
                "archived_on", "status"],
        order_by="archived_on desc",
        limit=100,
    )
    return rows
