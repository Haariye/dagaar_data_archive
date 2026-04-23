"""
Profit & Loss override (v1.0.2).

Column-aware: when the P&L has multiple columns (one per fiscal year in
comparative mode), each archived year's column is populated directly
from Archive Account Balance. The "equity change" flowing to Balance
Sheet is therefore correct.
"""

import frappe
from frappe.utils import getdate

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original,
    get_filters_dict,
    has_any_archived_years,
    detect_column_periods,
    inject_column_values_from_archive,
    get_account_meta_for_injected_rows,
    _synthetic_account_row,
)
from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    find_archived_year_containing_period,
    get_archived_year_period_movements,
)


def execute(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    from_date = fdict.get("period_start_date") or fdict.get("from_date")
    to_date = fdict.get("period_end_date") or fdict.get("to_date")

    result = safe_execute_original(
        "erpnext.accounts.report.profit_and_loss_statement.profit_and_loss_statement",
        filters,
    )

    if not has_any_archived_years(company):
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    columns = result[0] if len(result) > 0 else []
    data = result[1]

    # Column-aware injection
    columns_info = detect_column_periods(columns, filters)
    if columns_info:
        inject_column_values_from_archive(
            data, columns_info, company, mode="period",
        )

    # Single-period: period inside single archived year
    if company and from_date and to_date:
        archived_fy = find_archived_year_containing_period(company, from_date, to_date)
        if archived_fy:
            periods = get_archived_year_period_movements(company, archived_fy)
            _fill_single_column_pl(data, periods, company)
            result[1] = data
            return tuple(result)

    # Spanning / live case
    if from_date and to_date:
        period_map = _archived_periods_in_range(company, from_date, to_date)
        if period_map:
            _inject_and_ensure_rows(data, period_map, company)

    result[1] = data
    return tuple(result)


def _pl_signed(row, debit, credit):
    root_type = (row.get("root_type") or "").lower() if isinstance(row, dict) else ""
    net_cr = (credit or 0) - (debit or 0)
    net_dr = (debit or 0) - (credit or 0)
    if root_type == "income": return net_cr
    if root_type == "expense": return net_dr
    return net_cr


def _fill_single_column_pl(rows, periods, company):
    if not periods:
        return
    existing = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        account = row.get("account")
        if not account:
            continue
        existing.add(account)
        if account in periods:
            dr, cr = periods[account]
            signed = _pl_signed(row, dr, cr)
            _set_all_numeric(row, signed)

    missing = {a: v for a, v in periods.items() if a not in existing}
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
            if not meta: continue
            signed = _pl_signed({"root_type": meta.root_type or ""}, dr, cr)
            row = _synthetic_account_row(
                meta, debit=dr, credit=cr,
                period_debit=dr, period_credit=cr, balance=signed,
            )
            row["total"] = signed
            synth.append(row)
        for i, r in enumerate(synth):
            rows.insert(insertion_index + i, r)


def _archived_periods_in_range(company, from_date, to_date):
    rows = frappe.db.sql(
        """
        SELECT aab.account,
               SUM(IFNULL(aab.period_debit, 0)) AS d,
               SUM(IFNULL(aab.period_credit, 0)) AS c
        FROM `tabArchive Account Balance` aab
        JOIN `tabFiscal Year` fy ON fy.name = aab.fiscal_year
        WHERE aab.company = %s AND aab.is_active = 1
          AND fy.year_start_date >= %s AND fy.year_end_date <= %s
        GROUP BY aab.account
        """,
        (company, getdate(from_date), getdate(to_date)), as_dict=True,
    )
    return {r.account: (float(r.d or 0), float(r.c or 0)) for r in rows}


def _inject_and_ensure_rows(rows, period_map, company):
    existing = set()
    total_signed = 0.0
    for row in rows:
        if not isinstance(row, dict):
            continue
        account = row.get("account")
        if not account:
            continue
        existing.add(account)
        if account not in period_map:
            continue
        dr, cr = period_map[account]
        signed = _pl_signed(row, dr, cr)
        if signed:
            _add_to_all_numeric(row, signed)
            total_signed += signed

    missing = {a: v for a, v in period_map.items() if a not in existing}
    if missing:
        metas = get_account_meta_for_injected_rows(list(missing.keys()), company)
        insertion_index = len(rows)
        for i in range(len(rows) - 1, -1, -1):
            r = rows[i]
            if isinstance(r, dict) and not r.get("account"):
                insertion_index = i
                break
        for idx, (account, (dr, cr)) in enumerate(missing.items()):
            meta = metas.get(account)
            if not meta: continue
            signed = _pl_signed({"root_type": meta.root_type or ""}, dr, cr)
            row = _synthetic_account_row(
                meta, debit=dr, credit=cr,
                period_debit=dr, period_credit=cr, balance=signed,
            )
            row["total"] = signed
            rows.insert(insertion_index + idx, row)
            total_signed += signed

    if total_signed:
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = (row.get("account_name") or row.get("label") or "").lower()
            if name in ("total", "grand total", "net profit for the year",
                        "net profit / loss", "net profit / loss for the year"):
                _add_to_all_numeric(row, total_signed)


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
