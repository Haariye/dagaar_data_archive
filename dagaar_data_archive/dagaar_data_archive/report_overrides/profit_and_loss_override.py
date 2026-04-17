"""
Profit & Loss override.

P&L reports movement within a period (from_date to to_date). If neither
from_date nor to_date falls within an archived fiscal year, the live GL has
all the needed rows - no adjustment is needed.

BUT if the requested period crosses (or lies within) an archived fiscal year,
we need to supply the period movement from Archive Account Balance.

Our Archive Account Balance stores `period_debit` / `period_credit` per
(fiscal_year, company, account). When the requested report period exactly
matches an archived fiscal year, we add back those period amounts. When it
partially overlaps, we cannot reconstruct month-level detail from aggregates
- so we still add the full archived period amount if its fiscal year is
entirely inside the request range.
"""

import frappe
from frappe.utils import getdate

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original,
    get_filters_dict,
    has_any_archived_years,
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
    if not from_date or not to_date:
        return result

    period_map = _get_archived_period_amounts(company, from_date, to_date)
    if not period_map:
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    data = result[1]
    _inject_period_movements(data, period_map)
    result[1] = data
    return tuple(result)


def _get_archived_period_amounts(company, from_date, to_date):
    """
    Return {account: net_credit_minus_debit} for archived fiscal years whose
    entire date range falls within [from_date, to_date].

    P&L is typically credit - debit for Income and debit - credit for Expenses;
    ERPNext presents these with proper sign. We return the net (credit - debit)
    for each account, because revenue accounts typically have credit balances
    and expense accounts debit balances, and P&L rows sum algebraically.
    """
    from_d, to_d = getdate(from_date), getdate(to_date)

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
        (company, from_d, to_d),
        as_dict=True,
    )
    result = {}
    for r in rows:
        result[r.account] = {
            "debit": float(r.debit or 0),
            "credit": float(r.credit or 0),
        }
    return result


def _inject_period_movements(rows, period_map):
    """Add archived period movements back into the P&L rows."""
    total_net = 0.0
    for row in rows:
        if not isinstance(row, dict):
            continue
        account = row.get("account")
        if not account or account not in period_map:
            continue
        amounts = period_map[account]
        # P&L income rows are stored as credit-net (positive); expense as
        # debit-net (positive). We adjust numeric fields by the signed net
        # that matches how the original row would have shown the amount:
        # ERPNext stores P&L values such that income->positive, expense->positive.
        # The row's sign convention can be inferred from the sign of its
        # current numeric values, but as a safe approach, we add credit-debit
        # for income-type fields (positive when credit > debit) and
        # debit-credit for expense-type fields. Since we don't know account
        # type reliably here, we use the GL convention:
        #    net_dr = debit - credit  (positive for expense-like accounts)
        # and let ERPNext's root_type column logic (if present) tell us sign.
        net_dr = (amounts["debit"] or 0) - (amounts["credit"] or 0)
        net_cr = -net_dr

        root_type = row.get("root_type") or ""
        if root_type == "Income":
            net = net_cr
        elif root_type == "Expense":
            net = net_dr
        else:
            # Fallback: add net_cr (safer for income-heavy customer sites)
            net = net_cr

        for k, v in list(row.items()):
            if isinstance(v, (int, float)) and k not in (
                "indent", "has_value", "is_group", "docstatus", "idx",
            ):
                try:
                    row[k] = (row[k] or 0) + net
                except Exception:
                    pass
        total_net += net

    for row in rows:
        if not isinstance(row, dict):
            continue
        name = (row.get("account_name") or row.get("label") or "").lower()
        if name in ("total", "grand total", "net profit for the year",
                    "net profit / loss", "net profit / loss for the year"):
            for k, v in list(row.items()):
                if isinstance(v, (int, float)) and k not in (
                    "indent", "has_value", "is_group", "docstatus", "idx",
                ):
                    try:
                        row[k] = (row[k] or 0) + total_net
                    except Exception:
                        pass
