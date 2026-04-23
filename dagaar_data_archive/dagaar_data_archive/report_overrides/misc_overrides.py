"""
Misc report overrides: Gross and Net Profit Report, Budget Variance Report.

Both are column-aware P&L-style reports - same treatment.
"""

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original, get_filters_dict, has_any_archived_years,
    detect_column_periods, inject_column_values_from_archive,
)


def execute_gross_net_profit(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    result = safe_execute_original(
        "erpnext.accounts.report.gross_and_net_profit_report.gross_and_net_profit_report",
        filters,
    )
    if not has_any_archived_years(company):
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    columns_info = detect_column_periods(result[0], filters)
    if columns_info:
        inject_column_values_from_archive(
            result[1], columns_info, company, mode="period",
        )
    return tuple(result)


def execute_budget_variance(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    result = safe_execute_original(
        "erpnext.accounts.report.budget_variance_report.budget_variance_report",
        filters,
    )
    if not has_any_archived_years(company):
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    columns_info = detect_column_periods(result[0], filters)
    if columns_info:
        inject_column_values_from_archive(
            result[1], columns_info, company, mode="period",
        )
    return tuple(result)
