"""
Stock Ledger & Stock Balance overrides (v1.0.2).

Stock archiving works differently from GL - we don't currently compute
closing stock quantities into Archive Account Balance. For now, these
overrides pass through to the original report; if the user filters for an
archived-only period, they get a warning row pointing them to
/archived-data/stock-ledger-entry.

Future: extend Archive Account Balance (or introduce Archive Stock Balance)
to store per-item/warehouse closing quantities per fiscal year, then inject
the same way we do for GL accounts.
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original, get_filters_dict, has_any_archived_years,
)
from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    find_archived_year_containing_period,
)


def _warning_row(fiscal_year):
    return {
        "_dagaar_archived": 1,
        "item_code": "ARCHIVED",
        "item_name": f"Stock data for {fiscal_year} is archived",
        "warehouse": "",
        "posting_date": None,
        "remarks": (f"This period is in archived fiscal year {fiscal_year}. "
                    "Live report shows current stock only. "
                    "Browse /archived-data/stock-ledger-entry for archived transactions."),
    }


def execute_stock_ledger(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    from_date = fdict.get("from_date")
    to_date = fdict.get("to_date")

    result = safe_execute_original(
        "erpnext.stock.report.stock_ledger.stock_ledger", filters,
    )

    if not has_any_archived_years(company):
        return result
    if not (company and from_date and to_date):
        return result

    archived_fy = find_archived_year_containing_period(company, from_date, to_date)
    if not archived_fy:
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)
    data = result[1]
    data.insert(0, _warning_row(archived_fy))
    result[1] = data
    return tuple(result)


def execute_stock_balance(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    from_date = fdict.get("from_date")
    to_date = fdict.get("to_date")

    result = safe_execute_original(
        "erpnext.stock.report.stock_balance.stock_balance", filters,
    )

    if not has_any_archived_years(company):
        return result
    if not (company and from_date and to_date):
        return result

    archived_fy = find_archived_year_containing_period(company, from_date, to_date)
    if not archived_fy:
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)
    data = result[1]
    data.insert(0, _warning_row(archived_fy))
    result[1] = data
    return tuple(result)
