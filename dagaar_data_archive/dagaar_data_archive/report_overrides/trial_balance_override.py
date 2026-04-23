"""Trial Balance override (v1.0.2)."""

import frappe
from frappe.utils import getdate

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original, get_filters_dict, archived_opening_map,
    has_any_archived_years, get_account_meta_for_injected_rows,
    _synthetic_account_row,
)
from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    find_archived_year_containing_period,
    get_archived_year_opening_balances,
    get_archived_year_closing_balances,
    get_archived_year_period_movements,
)


def execute(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    from_date = fdict.get("from_date") or fdict.get("period_start_date")
    to_date = fdict.get("to_date") or fdict.get("period_end_date")
    cost_center = fdict.get("cost_center")
    project = fdict.get("project")

    if not has_any_archived_years(company):
        return safe_execute_original(
            "erpnext.accounts.report.trial_balance.trial_balance", filters,
        )

    if company and from_date and to_date:
        archived_fy = find_archived_year_containing_period(company, from_date, to_date)
        if archived_fy:
            return _tb_from_archive(filters, company, archived_fy, cost_center, project)

    result = safe_execute_original(
        "erpnext.accounts.report.trial_balance.trial_balance", filters,
    )
    if not from_date:
        return result

    opening_map = archived_opening_map(company, from_date, cost_center, project)
    period_map = _archived_periods_in_range(company, from_date, to_date, cost_center, project)
    if not opening_map and not period_map:
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    data = result[1]
    _inject_and_ensure_rows(data, opening_map, period_map, company)
    result[1] = data
    return tuple(result)


def _tb_from_archive(filters, company, fiscal_year, cost_center, project):
    result = safe_execute_original(
        "erpnext.accounts.report.trial_balance.trial_balance", filters,
    )
    openings = get_archived_year_opening_balances(company, fiscal_year, cost_center, project)
    periods = get_archived_year_period_movements(company, fiscal_year, cost_center, project)
    closings = get_archived_year_closing_balances(company, fiscal_year, cost_center, project)
    all_accounts = set(openings) | set(periods) | set(closings)
    if not all_accounts:
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    data = result[1]
    existing = set()
    for row in data:
        if not isinstance(row, dict): continue
        account = row.get("account")
        if not account: continue
        existing.add(account)
        if account in all_accounts:
            _write_tb_values(row, openings.get(account, (0, 0)),
                             periods.get(account, (0, 0)),
                             closings.get(account, (0, 0)))

    missing = all_accounts - existing
    if missing:
        metas = get_account_meta_for_injected_rows(list(missing), company)
        insertion_index = len(data)
        for i in range(len(data) - 1, -1, -1):
            r = data[i]
            if isinstance(r, dict) and not r.get("account"):
                insertion_index = i
                break
        synth = []
        for account in missing:
            meta = metas.get(account)
            if not meta: continue
            o = openings.get(account, (0, 0))
            p = periods.get(account, (0, 0))
            c = closings.get(account, (o[0] + p[0], o[1] + p[1]))
            row = _synthetic_account_row(
                meta, debit=p[0], credit=p[1],
                opening_debit=o[0], opening_credit=o[1],
                period_debit=p[0], period_credit=p[1],
                closing_debit=c[0], closing_credit=c[1],
                balance=(c[0] - c[1]),
            )
            synth.append(row)
        for i, r in enumerate(synth):
            data.insert(insertion_index + i, r)

    result[1] = data
    return tuple(result)


def _write_tb_values(row, opening, period, closing):
    row["opening_debit"] = opening[0]
    row["opening_credit"] = opening[1]
    row["debit"] = period[0]
    row["credit"] = period[1]
    cd, cc = closing
    if cd >= cc:
        row["closing_debit"] = cd - cc
        row["closing_credit"] = 0
    else:
        row["closing_debit"] = 0
        row["closing_credit"] = cc - cd


def _archived_periods_in_range(company, from_date, to_date, cost_center=None, project=None):
    if not (from_date and to_date): return {}
    filters = ["aab.company = %s", "aab.is_active = 1",
               "fy.year_start_date >= %s", "fy.year_end_date <= %s"]
    params = [company, getdate(from_date), getdate(to_date)]
    if cost_center:
        filters.append("IFNULL(aab.cost_center, '') = %s"); params.append(cost_center)
    if project:
        filters.append("IFNULL(aab.project, '') = %s"); params.append(project)
    where = " AND ".join(filters)
    rows = frappe.db.sql(
        f"""
        SELECT aab.account,
               SUM(IFNULL(aab.period_debit, 0)) AS d,
               SUM(IFNULL(aab.period_credit, 0)) AS c
        FROM `tabArchive Account Balance` aab
        JOIN `tabFiscal Year` fy ON fy.name = aab.fiscal_year
        WHERE {where} GROUP BY aab.account
        """,
        tuple(params), as_dict=True,
    )
    return {r.account: (float(r.d or 0), float(r.c or 0)) for r in rows}


def _inject_and_ensure_rows(rows, opening_map, period_map, company):
    existing = set()
    for row in rows:
        if not isinstance(row, dict): continue
        account = row.get("account")
        if not account: continue
        existing.add(account)
        if account in opening_map:
            dr, cr = opening_map[account]
            row["opening_debit"] = (row.get("opening_debit") or 0) + (dr or 0)
            row["opening_credit"] = (row.get("opening_credit") or 0) + (cr or 0)
        if account in period_map:
            p_dr, p_cr = period_map[account]
            row["debit"] = (row.get("debit") or 0) + (p_dr or 0)
            row["credit"] = (row.get("credit") or 0) + (p_cr or 0)
        if account in opening_map or account in period_map:
            cd = (row.get("opening_debit") or 0) + (row.get("debit") or 0)
            cc = (row.get("opening_credit") or 0) + (row.get("credit") or 0)
            if cd >= cc:
                row["closing_debit"] = cd - cc; row["closing_credit"] = 0
            else:
                row["closing_debit"] = 0; row["closing_credit"] = cc - cd

    all_archived = set(opening_map.keys()) | set(period_map.keys())
    missing = all_archived - existing
    if missing:
        metas = get_account_meta_for_injected_rows(list(missing), company)
        insertion_index = len(rows)
        for i in range(len(rows) - 1, -1, -1):
            r = rows[i]
            if isinstance(r, dict) and not r.get("account"):
                insertion_index = i
                break
        synth = []
        for account in missing:
            meta = metas.get(account)
            if not meta: continue
            o = opening_map.get(account, (0, 0))
            p = period_map.get(account, (0, 0))
            cd = o[0] + p[0]; cc = o[1] + p[1]
            if cd >= cc: cd_final, cc_final = cd - cc, 0
            else: cd_final, cc_final = 0, cc - cd
            row = _synthetic_account_row(
                meta, debit=p[0], credit=p[1],
                opening_debit=o[0], opening_credit=o[1],
                period_debit=p[0], period_credit=p[1],
                closing_debit=cd_final, closing_credit=cc_final,
                balance=(cd_final - cc_final),
            )
            synth.append(row)
        for i, r in enumerate(synth):
            rows.insert(insertion_index + i, r)
