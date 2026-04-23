"""
Shared helpers for financial-report overrides.

Strategy: call the original ERPNext report, then adjust its numbers by adding
the archived closing balances (for dates before from_date) as opening
balance injections.

We temporarily inject synthetic GL Entry rows by adding to the report's
internal opening calculations rather than touching the SQL of each report.
Because each report has its own internal shape, we post-process by account.

Core idea:
    For Balance Sheet and Trial Balance, the "opening debit/credit" as of
    from_date must include all closing balances from archived years that end
    before from_date. We obtain that sum from Archive Account Balance.

For reports that work off GL Entry directly (General Ledger), we instead
prepend synthetic opening rows at the top of the result set.
"""

import frappe
from frappe.utils import getdate

from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    get_all_archived_account_balances,
)


def has_any_archived_years(company=None):
    """Return True if there is ANY Archive Fiscal Year in status=Archived."""
    filters = {"status": "Archived"}
    if company:
        filters["company"] = company
    return bool(frappe.db.exists("Archive Fiscal Year", filters))


def get_filters_dict(filters):
    """Normalise report filters into a plain dict."""
    if isinstance(filters, dict):
        return dict(filters)
    if isinstance(filters, str):
        import json as _j
        try:
            return _j.loads(filters)
        except Exception:
            return {}
    if hasattr(filters, "__dict__"):
        return dict(filters.__dict__)
    return {}


def safe_execute_original(report_path, filters):
    """
    Call the original ERPNext report's execute() function.

    report_path example: 'erpnext.accounts.report.balance_sheet.balance_sheet'
    """
    try:
        module = frappe.get_module(report_path)
    except Exception as e:
        frappe.throw(f"Original report module not found: {report_path} ({e})")
    execute = getattr(module, "execute", None)
    if not execute:
        frappe.throw(f"Original report has no execute(): {report_path}")
    return execute(filters)


def archived_opening_map(company, as_of_date, cost_center=None, project=None):
    """
    Return {account: (debit_sum, credit_sum)} for injection as opening.
    """
    if not company or not as_of_date:
        return {}
    return get_all_archived_account_balances(
        company=company,
        as_of_date=as_of_date,
        cost_center=cost_center,
        project=project,
    )
