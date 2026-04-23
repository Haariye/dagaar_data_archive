"""Cash Flow Statement override - same column-aware pattern as P&L."""

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original, get_filters_dict, has_any_archived_years,
    detect_column_periods, inject_column_values_from_archive,
)


def execute(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")

    result = safe_execute_original(
        "erpnext.accounts.report.cash_flow.cash_flow", filters,
    )
    if not has_any_archived_years(company):
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    columns = result[0] if len(result) > 0 else []
    data = result[1]

    columns_info = detect_column_periods(columns, filters)
    if columns_info:
        inject_column_values_from_archive(
            data, columns_info, company, mode="period",
        )
    result[1] = data
    return tuple(result)
