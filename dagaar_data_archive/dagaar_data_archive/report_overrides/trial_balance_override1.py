"""
Trial Balance override.

Trial Balance displays per-account:
  - Opening Debit / Opening Credit (as of from_date)
  - Debit / Credit in period
  - Closing Debit / Closing Credit (as of to_date)

Archiving removes GL rows, so:
  - Opening as of from_date is understated by archived closings of years ending
    before from_date
  - Period movement is understated by any archived fiscal year fully inside
    [from_date, to_date]
  - Closing follows from opening + period

We inject both adjustments, then let the opening+period=closing identity
hold naturally.
"""

import frappe
from frappe.utils import getdate

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original,
    get_filters_dict,
    archived_opening_map,
    has_any_archived_years,
)


def execute(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    from_date = fdict.get("from_date") or fdict.get("period_start_date")
    to_date = fdict.get("to_date") or fdict.get("period_end_date")
    cost_center = fdict.get("cost_center")
    project = fdict.get("project")

    result = safe_execute_original(
        "erpnext.accounts.report.trial_balance.trial_balance",
        filters,
    )

    if not has_any_archived_years(company):
        return result
    if not from_date:
        return result

    opening_map = archived_opening_map(company, from_date, cost_center, project)
    period_map = _archived_period_per_account(company, from_date, to_date)

    if not opening_map and not period_map:
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    data = result[1]
    for row in data:
        if not isinstance(row, dict):
            continue
        account = row.get("account")
        if not account:
            continue
        if account in opening_map:
            dr, cr = opening_map[account]
            row["opening_debit"] = (row.get("opening_debit") or 0) + (dr or 0)
            row["opening_credit"] = (row.get("opening_credit") or 0) + (cr or 0)
        if account in period_map:
            p_dr = period_map[account]["debit"]
            p_cr = period_map[account]["credit"]
            row["debit"] = (row.get("debit") or 0) + (p_dr or 0)
            row["credit"] = (row.get("credit") or 0) + (p_cr or 0)
        # Recompute closing
        row["closing_debit"] = (row.get("opening_debit") or 0) + (row.get("debit") or 0)
        row["closing_credit"] = (row.get("opening_credit") or 0) + (row.get("credit") or 0)
        # Normalise: some ERPNext versions zero out the smaller side
        if (row["closing_debit"] or 0) >= (row["closing_credit"] or 0):
            row["closing_debit"] = row["closing_debit"] - row["closing_credit"]
            row["closing_credit"] = 0
        else:
            row["closing_credit"] = row["closing_credit"] - row["closing_debit"]
            row["closing_debit"] = 0

    result[1] = data
    return tuple(result)


def _archived_period_per_account(company, from_date, to_date):
    if not (from_date and to_date):
        return {}
    rows = frappe.db.sql(
        """
        SELECT aab.account,
               SUM(IFNULL(aab.period_debit, 0)) AS debit,
               SUM(IFNULL(aab.period_credit, 0)) AS credit
        FROM `tabArchive Account Balance` aab
        JOIN `tabFiscal Year` fy ON fy.name = aab.fiscal_year
        WHERE aab.company = %s
          AND aab.is_active = 1
          AND fy.year_start_date >= %s
          AND fy.year_end_date <= %s
        GROUP BY aab.account
        """,
        (company, getdate(from_date), getdate(to_date)),
        as_dict=True,
    )
    return {r.account: {"debit": float(r.debit or 0),
                        "credit": float(r.credit or 0)} for r in rows}
