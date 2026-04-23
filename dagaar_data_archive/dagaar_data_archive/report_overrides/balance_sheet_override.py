"""
Balance Sheet override (v1.0.2).

Key fix: archived-year COLUMNS in comparative Balance Sheet now show real
data from Archive Account Balance, not zeros. This makes the Equity
rollforward correct: Retained Earnings for the current year properly
includes archived years' net results.

Strategy:
  1. Call the original report (it returns columns + data rows).
  2. Detect each column's (from_date, to_date).
  3. For columns whose period matches an archived fiscal year, fill that
     column's numeric value on every account row from Archive Account
     Balance closings.
  4. For the live-period case (single as-of date after archives), also
     inject cumulative archived closings as opening carry-forward.
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original,
    get_filters_dict,
    has_any_archived_years,
    detect_column_periods,
    inject_column_values_from_archive,
    archived_opening_map,
    get_account_meta_for_injected_rows,
    _synthetic_account_row,
)
from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    find_archived_year_containing_period,
    get_archived_year_closing_balances,
)


def execute(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    from_date = fdict.get("period_start_date") or fdict.get("from_date")
    to_date = fdict.get("period_end_date") or fdict.get("to_date") or from_date
    cost_center = fdict.get("cost_center")
    project = fdict.get("project")

    result = safe_execute_original(
        "erpnext.accounts.report.balance_sheet.balance_sheet", filters,
    )

    if not has_any_archived_years(company):
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    columns = result[0] if len(result) > 0 else []
    data = result[1]

    # Step 1: column-aware injection for comparative/periodic BS
    columns_info = detect_column_periods(columns, filters)
    if columns_info:
        inject_column_values_from_archive(
            data, columns_info, company,
            cost_center=cost_center, project=project, mode="closing",
        )

    # Step 2: single-period mode - if period entirely in archived year
    if company and from_date and to_date:
        archived_fy = find_archived_year_containing_period(company, from_date, to_date)
        if archived_fy:
            closings = get_archived_year_closing_balances(
                company, archived_fy, cost_center, project,
            )
            _fill_single_column(data, closings, company, mode="closing")
            result[1] = data
            return tuple(result)

    # Step 3: live period - inject archived opening for carry-forward
    opening_map = archived_opening_map(company, from_date, cost_center, project)
    if opening_map:
        _inject_opening_and_ensure_rows(data, opening_map, company)

    result[1] = data
    return tuple(result)


def _fill_single_column(rows, bal_map, company, mode="closing"):
    """Overwrite all numeric balance fields on account rows with archived values."""
    if not bal_map:
        return
    existing = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        account = row.get("account")
        if not account:
            continue
        existing.add(account)
        if account in bal_map:
            dr, cr = bal_map[account]
            net = (dr or 0) - (cr or 0)
            _set_all_numeric(row, net)

    # Synthetic rows for archived-only accounts
    missing = {a: v for a, v in bal_map.items() if a not in existing}
    if missing:
        metas = get_account_meta_for_injected_rows(list(missing.keys()), company)
        insertion_index = len(rows)
        for i in range(len(rows) - 1, -1, -1):
            r = rows[i]
            if isinstance(r, dict) and not r.get("account"):
                insertion_index = i
                break
        synth = []
        for account, (dr, cr) in missing.items():
            meta = metas.get(account)
            if not meta:
                continue
            net = (dr or 0) - (cr or 0)
            row = _synthetic_account_row(
                meta, debit=dr, credit=cr,
                closing_debit=dr, closing_credit=cr, balance=net,
            )
            synth.append(row)
        for i, r in enumerate(synth):
            rows.insert(insertion_index + i, r)


def _inject_opening_and_ensure_rows(rows, opening_map, company):
    existing = set()
    leaf_adjustments = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        account = row.get("account")
        if not account:
            continue
        existing.add(account)
        if account not in opening_map:
            continue
        debit, credit = opening_map[account]
        net = (debit or 0) - (credit or 0)
        if not net:
            continue
        leaf_adjustments[id(row)] = net
        _add_to_all_numeric(row, net)

    missing = {a: v for a, v in opening_map.items() if a not in existing}
    if missing:
        metas = get_account_meta_for_injected_rows(list(missing.keys()), company)
        insertion_index = len(rows)
        for i in range(len(rows) - 1, -1, -1):
            r = rows[i]
            if isinstance(r, dict) and not r.get("account"):
                insertion_index = i
                break
        synth = []
        for account, (dr, cr) in missing.items():
            meta = metas.get(account)
            if not meta:
                continue
            net = (dr or 0) - (cr or 0)
            row = _synthetic_account_row(
                meta, debit=dr, credit=cr,
                closing_debit=dr, closing_credit=cr, balance=net,
            )
            synth.append(row)
            leaf_adjustments[id(row)] = net
        for i, r in enumerate(synth):
            rows.insert(insertion_index + i, r)

    total_net = sum(leaf_adjustments.values())
    if total_net:
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = (row.get("account_name") or row.get("account") or
                    row.get("label") or "").lower()
            if name in ("total", "grand total", "net total"):
                _add_to_all_numeric(row, total_net)


def _set_all_numeric(row, value):
    skip = {"indent", "has_value", "is_group", "docstatus", "idx",
            "_dagaar_archived", "_dagaar_tag"}
    for k, v in list(row.items()):
        if isinstance(v, (int, float)) and k not in skip:
            row[k] = value


def _add_to_all_numeric(row, delta):
    skip = {"indent", "has_value", "is_group", "docstatus", "idx",
            "_dagaar_archived", "_dagaar_tag"}
    for k, v in list(row.items()):
        if isinstance(v, (int, float)) and k not in skip:
            try: row[k] = (row[k] or 0) + delta
            except Exception: pass
