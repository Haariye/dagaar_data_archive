"""
Compute cumulative closing balances per account for a given fiscal year end,
and store them in Archive Account Balance.

These balances are the key to financial continuity. They represent, for each
(company, account, cost_center, project), the cumulative position at the end
of an archived fiscal year. Report overrides use them to inject the correct
opening balance into the Balance Sheet / P&L / Trial Balance / General Ledger
for any period that starts after the archived year.

Math principle:
    For any report covering period [from_date, to_date]:
        figure = opening_balance_as_of(from_date) + movements_in_period(from_date, to_date)

    After archiving years Y1..Yn, `movements_in_period` over those years
    evaluates to 0 against the live GL Entry table (because those rows are
    gone). We compensate by adding back, at the report level, the sum of
    closing balances of all archived years that fall before from_date.

    This preserves the identity:
        live_report_result + sum(archived_closings before from_date) == original_report_result
"""

import frappe
from frappe.utils import now_datetime, getdate

from dagaar_data_archive.dagaar_data_archive.archiver.validator import (
    get_fiscal_year_dates,
)


def compute_and_store_closing_balances(fiscal_year, company):
    """
    For the given fiscal year and company:
      * Sum debits and credits per (account, cost_center, project) for all GL
        entries with posting_date <= fiscal_year.year_end_date.
      * This produces the CUMULATIVE closing position as of the end of the
        fiscal year, not the period movement.
      * Also compute opening (as of year_start_date - 1 day) and period
        movements for completeness / future use.
      * Store as Archive Account Balance rows.

    Idempotent by fiscal_year + company: removes existing balances first.
    Returns number of balance rows stored.
    """
    start_date, end_date = get_fiscal_year_dates(fiscal_year)

    # Clear any previous balances for this (fiscal_year, company) combination
    frappe.db.delete(
        "Archive Account Balance",
        {"fiscal_year": fiscal_year, "company": company},
    )

    # Must read from LIVE table before the rows are moved to archive
    # Ignore cancelled (docstatus=2) - only submitted GL entries
    # Handle sites without is_cancelled column gracefully

    cancelled_filter = ""
    if frappe.db.has_column("GL Entry", "is_cancelled"):
        cancelled_filter = "AND IFNULL(is_cancelled, 0) = 0 "

    # Cumulative closing balances: everything through year_end_date
    closing = frappe.db.sql(
        f"""
        SELECT
            account,
            IFNULL(cost_center, '') AS cost_center,
            IFNULL(project, '') AS project,
            IFNULL(account_currency, '') AS account_currency,
            SUM(IFNULL(debit, 0)) AS total_debit,
            SUM(IFNULL(credit, 0)) AS total_credit
        FROM `tabGL Entry`
        WHERE company = %(company)s
          AND posting_date <= %(end_date)s
          AND docstatus = 1
          {cancelled_filter}
        GROUP BY account, IFNULL(cost_center, ''), IFNULL(project, ''), IFNULL(account_currency, '')
        """,
        {"company": company, "end_date": end_date},
        as_dict=True,
    )

    # Opening balances: everything before year_start_date
    opening = frappe.db.sql(
        f"""
        SELECT
            account,
            IFNULL(cost_center, '') AS cost_center,
            IFNULL(project, '') AS project,
            SUM(IFNULL(debit, 0)) AS total_debit,
            SUM(IFNULL(credit, 0)) AS total_credit
        FROM `tabGL Entry`
        WHERE company = %(company)s
          AND posting_date < %(start_date)s
          AND docstatus = 1
          {cancelled_filter}
        GROUP BY account, IFNULL(cost_center, ''), IFNULL(project, '')
        """,
        {"company": company, "start_date": start_date},
        as_dict=True,
    )

    # Build opening lookup
    opening_map = {}
    for row in opening:
        key = (row.account, row.cost_center, row.project)
        opening_map[key] = (row.total_debit or 0, row.total_credit or 0)

    # Period (in the fiscal year) movement
    period = frappe.db.sql(
        f"""
        SELECT
            account,
            IFNULL(cost_center, '') AS cost_center,
            IFNULL(project, '') AS project,
            SUM(IFNULL(debit, 0)) AS total_debit,
            SUM(IFNULL(credit, 0)) AS total_credit
        FROM `tabGL Entry`
        WHERE company = %(company)s
          AND posting_date BETWEEN %(start_date)s AND %(end_date)s
          AND docstatus = 1
          {cancelled_filter}
        GROUP BY account, IFNULL(cost_center, ''), IFNULL(project, '')
        """,
        {"company": company, "start_date": start_date, "end_date": end_date},
        as_dict=True,
    )
    period_map = {}
    for row in period:
        key = (row.account, row.cost_center, row.project)
        period_map[key] = (row.total_debit or 0, row.total_credit or 0)

    # Build union of keys from closing + opening + period (accounts may exist
    # in opening but not in closing, or vice versa)
    all_keys = set()
    closing_map = {}
    currency_map = {}
    for row in closing:
        key = (row.account, row.cost_center, row.project)
        all_keys.add(key)
        closing_map[key] = (row.total_debit or 0, row.total_credit or 0)
        currency_map[key] = row.account_currency or ""
    all_keys.update(opening_map.keys())
    all_keys.update(period_map.keys())

    stored = 0
    now = now_datetime()

    for key in all_keys:
        account, cost_center, project = key
        o_dr, o_cr = opening_map.get(key, (0, 0))
        p_dr, p_cr = period_map.get(key, (0, 0))
        c_dr, c_cr = closing_map.get(key, (o_dr + p_dr, o_cr + p_cr))
        currency = currency_map.get(key) or frappe.db.get_value(
            "Account", account, "account_currency"
        ) or frappe.db.get_value("Company", company, "default_currency")

        doc = frappe.get_doc({
            "doctype": "Archive Account Balance",
            "fiscal_year": fiscal_year,
            "company": company,
            "account": account,
            "cost_center": cost_center or None,
            "project": project or None,
            "account_currency": currency,
            "opening_debit": o_dr,
            "opening_credit": o_cr,
            "period_debit": p_dr,
            "period_credit": p_cr,
            "closing_debit": c_dr,
            "closing_credit": c_cr,
            "net_balance": (c_dr or 0) - (c_cr or 0),
            "computed_on": now,
            "is_active": 1,
        })
        doc.insert(ignore_permissions=True)
        stored += 1

    frappe.db.commit()
    return stored


def deactivate_balances(fiscal_year, company):
    """
    Mark all Archive Account Balance rows for this (fiscal_year, company) as
    inactive. Called at the start of a restore so the report overrides stop
    injecting them; after the restore succeeds, the rows are deleted.
    """
    frappe.db.sql(
        "UPDATE `tabArchive Account Balance` SET is_active = 0 "
        "WHERE fiscal_year = %s AND company = %s",
        (fiscal_year, company),
    )
    frappe.db.commit()


def delete_balances(fiscal_year, company):
    """Remove all balance rows for this (fiscal_year, company)."""
    frappe.db.delete(
        "Archive Account Balance",
        {"fiscal_year": fiscal_year, "company": company},
    )
    frappe.db.commit()


def get_cumulative_archived_balance(company, account, as_of_date,
                                     cost_center=None, project=None):
    """
    Return (debit_sum, credit_sum) from Archive Account Balance for all archived
    fiscal years whose year_end_date <= as_of_date.

    This is the amount that should be added to live GL query results to
    reconstruct the original report values. Because each archived year's row
    holds the CUMULATIVE closing balance (not the period movement), we take
    only the MOST RECENT archived year's closing balance whose year_end_date
    <= as_of_date - that row already includes all earlier years.
    """
    as_of = getdate(as_of_date)

    # Find the latest archived fiscal year that ended on or before as_of_date
    latest = frappe.db.sql(
        """
        SELECT afy.fiscal_year, fy.year_end_date
        FROM `tabArchive Fiscal Year` afy
        JOIN `tabFiscal Year` fy ON fy.name = afy.fiscal_year
        WHERE afy.company = %s
          AND afy.status = 'Archived'
          AND fy.year_end_date <= %s
        ORDER BY fy.year_end_date DESC
        LIMIT 1
        """,
        (company, as_of),
        as_dict=True,
    )
    if not latest:
        return (0.0, 0.0)

    fiscal_year = latest[0].fiscal_year

    filters = ["fiscal_year = %s", "company = %s", "account = %s", "is_active = 1"]
    params = [fiscal_year, company, account]
    if cost_center:
        filters.append("IFNULL(cost_center, '') = %s")
        params.append(cost_center or "")
    if project:
        filters.append("IFNULL(project, '') = %s")
        params.append(project or "")

    where = " AND ".join(filters)
    row = frappe.db.sql(
        f"""
        SELECT
            SUM(IFNULL(closing_debit, 0)) AS debit,
            SUM(IFNULL(closing_credit, 0)) AS credit
        FROM `tabArchive Account Balance`
        WHERE {where}
        """,
        tuple(params),
        as_dict=True,
    )
    if row and row[0]:
        return (float(row[0].debit or 0), float(row[0].credit or 0))
    return (0.0, 0.0)


def get_all_archived_account_balances(company, as_of_date,
                                       cost_center=None, project=None):
    """
    Return a dict: {account: (debit_sum, credit_sum)} for all accounts that
    have an Archive Account Balance for the latest archived fiscal year on or
    before as_of_date.

    This is used by financial reports to add archived opening balances in bulk.
    """
    as_of = getdate(as_of_date)

    latest = frappe.db.sql(
        """
        SELECT afy.fiscal_year, fy.year_end_date
        FROM `tabArchive Fiscal Year` afy
        JOIN `tabFiscal Year` fy ON fy.name = afy.fiscal_year
        WHERE afy.company = %s
          AND afy.status = 'Archived'
          AND fy.year_end_date <= %s
        ORDER BY fy.year_end_date DESC
        LIMIT 1
        """,
        (company, as_of),
        as_dict=True,
    )
    if not latest:
        return {}

    fiscal_year = latest[0].fiscal_year

    filters = ["fiscal_year = %s", "company = %s", "is_active = 1"]
    params = [fiscal_year, company]
    if cost_center:
        filters.append("IFNULL(cost_center, '') = %s")
        params.append(cost_center or "")
    if project:
        filters.append("IFNULL(project, '') = %s")
        params.append(project or "")

    where = " AND ".join(filters)
    rows = frappe.db.sql(
        f"""
        SELECT
            account,
            SUM(IFNULL(closing_debit, 0)) AS debit,
            SUM(IFNULL(closing_credit, 0)) AS credit
        FROM `tabArchive Account Balance`
        WHERE {where}
        GROUP BY account
        """,
        tuple(params),
        as_dict=True,
    )
    return {r.account: (float(r.debit or 0), float(r.credit or 0)) for r in rows}
