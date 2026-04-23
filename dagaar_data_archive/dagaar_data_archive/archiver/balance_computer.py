"""
Archive Account Balance computation and lookup.

v1.0.2 changes:
  * Adds PARTY dimension (party_type, party) so Customer / Supplier ledger
    carry-forward works. Each (fiscal_year, company, account, party_type,
    party, cost_center, project) combination gets its own balance row.
  * get_column_period_balances(): returns a {account: (debit, credit)}
    map for an exact date range - used by Balance Sheet / P&L column-aware
    overrides so archived-year columns never show zero.
  * get_party_opening_balance(): used by General Ledger and AR/AP reports
    to inject the correct party-level opening balance.
"""

import frappe
from frappe.utils import now_datetime, getdate

from dagaar_data_archive.dagaar_data_archive.archiver.validator import (
    get_fiscal_year_dates,
)


def _has_column(table, column):
    row = frappe.db.sql(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = %s AND column_name = %s",
        (table, column),
    )
    return bool(row and row[0][0])


def compute_and_store_closing_balances(fiscal_year, company):
    """Compute and store balances per (account, party_type, party, cost_center, project)."""
    start_date, end_date = get_fiscal_year_dates(fiscal_year)

    frappe.db.delete(
        "Archive Account Balance",
        {"fiscal_year": fiscal_year, "company": company},
    )

    cancelled_filter = ""
    if _has_column("tabGL Entry", "is_cancelled"):
        cancelled_filter = "AND IFNULL(is_cancelled, 0) = 0 "

    # Do we have party columns?
    has_party = _has_column("tabGL Entry", "party") and _has_column("tabGL Entry", "party_type")
    party_select = (
        "IFNULL(party_type, '') AS party_type, IFNULL(party, '') AS party, "
        if has_party else "'' AS party_type, '' AS party, "
    )
    party_group = "IFNULL(party_type, ''), IFNULL(party, ''), " if has_party else ""

    def run_query(date_clause, params):
        return frappe.db.sql(
            f"""
            SELECT
                account,
                IFNULL(cost_center, '') AS cost_center,
                IFNULL(project, '') AS project,
                {party_select}
                IFNULL(account_currency, '') AS account_currency,
                SUM(IFNULL(debit, 0)) AS total_debit,
                SUM(IFNULL(credit, 0)) AS total_credit
            FROM `tabGL Entry`
            WHERE company = %(company)s
              AND {date_clause}
              AND docstatus = 1
              {cancelled_filter}
            GROUP BY account, IFNULL(cost_center, ''), IFNULL(project, ''),
                     {party_group}
                     IFNULL(account_currency, '')
            """,
            params,
            as_dict=True,
        )

    closing = run_query("posting_date <= %(end_date)s",
                        {"company": company, "end_date": end_date})
    opening = run_query("posting_date < %(start_date)s",
                        {"company": company, "start_date": start_date})
    period = run_query("posting_date BETWEEN %(start_date)s AND %(end_date)s",
                       {"company": company, "start_date": start_date,
                        "end_date": end_date})

    def key(row):
        return (row.account, row.cost_center, row.project,
                row.party_type or "", row.party or "")

    opening_map = {key(r): (r.total_debit or 0, r.total_credit or 0) for r in opening}
    period_map = {key(r): (r.total_debit or 0, r.total_credit or 0) for r in period}
    closing_map = {}
    currency_map = {}
    all_keys = set()
    for r in closing:
        k = key(r)
        all_keys.add(k)
        closing_map[k] = (r.total_debit or 0, r.total_credit or 0)
        currency_map[k] = r.account_currency or ""
    all_keys.update(opening_map.keys())
    all_keys.update(period_map.keys())

    stored = 0
    now = now_datetime()

    for k in all_keys:
        account, cost_center, project, party_type, party = k
        o_dr, o_cr = opening_map.get(k, (0, 0))
        p_dr, p_cr = period_map.get(k, (0, 0))
        c_dr, c_cr = closing_map.get(k, (o_dr + p_dr, o_cr + p_cr))
        currency = currency_map.get(k) or frappe.db.get_value(
            "Account", account, "account_currency"
        ) or frappe.db.get_value("Company", company, "default_currency")

        doc = frappe.get_doc({
            "doctype": "Archive Account Balance",
            "fiscal_year": fiscal_year,
            "company": company,
            "account": account,
            "cost_center": cost_center or None,
            "project": project or None,
            "party_type": party_type or None,
            "party": party or None,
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
    frappe.db.sql(
        "UPDATE `tabArchive Account Balance` SET is_active = 0 "
        "WHERE fiscal_year = %s AND company = %s",
        (fiscal_year, company),
    )
    frappe.db.commit()


def delete_balances(fiscal_year, company):
    frappe.db.delete(
        "Archive Account Balance",
        {"fiscal_year": fiscal_year, "company": company},
    )
    frappe.db.commit()


# ----------------------------------------------------------------------------
# Lookup helpers (for report overrides)
# ----------------------------------------------------------------------------


def _latest_archived_fy_ending_on_or_before(company, as_of_date):
    rows = frappe.db.sql(
        """
        SELECT afy.fiscal_year
        FROM `tabArchive Fiscal Year` afy
        JOIN `tabFiscal Year` fy ON fy.name = afy.fiscal_year
        WHERE afy.company = %s AND afy.status = 'Archived'
          AND fy.year_end_date <= %s
        ORDER BY fy.year_end_date DESC LIMIT 1
        """,
        (company, getdate(as_of_date)),
    )
    return rows[0][0] if rows else None


def is_date_in_archived_year(company, date):
    d = getdate(date)
    rows = frappe.db.sql(
        """
        SELECT afy.fiscal_year, fy.year_start_date, fy.year_end_date
        FROM `tabArchive Fiscal Year` afy
        JOIN `tabFiscal Year` fy ON fy.name = afy.fiscal_year
        WHERE afy.company = %s AND afy.status = 'Archived'
          AND %s BETWEEN fy.year_start_date AND fy.year_end_date
        LIMIT 1
        """,
        (company, d), as_dict=True,
    )
    if rows:
        r = rows[0]
        return (r.fiscal_year, r.year_start_date, r.year_end_date)
    return None


def find_archived_year_containing_period(company, from_date, to_date):
    from_d = getdate(from_date); to_d = getdate(to_date)
    rows = frappe.db.sql(
        """
        SELECT afy.fiscal_year
        FROM `tabArchive Fiscal Year` afy
        JOIN `tabFiscal Year` fy ON fy.name = afy.fiscal_year
        WHERE afy.company = %s AND afy.status = 'Archived'
          AND fy.year_start_date <= %s AND fy.year_end_date >= %s
        LIMIT 1
        """,
        (company, from_d, to_d),
    )
    return rows[0][0] if rows else None


def find_archived_fy_by_exact_range(company, from_date, to_date):
    """Return fiscal year whose year_start_date == from_date AND year_end_date == to_date."""
    rows = frappe.db.sql(
        """
        SELECT afy.fiscal_year
        FROM `tabArchive Fiscal Year` afy
        JOIN `tabFiscal Year` fy ON fy.name = afy.fiscal_year
        WHERE afy.company = %s AND afy.status = 'Archived'
          AND fy.year_start_date = %s AND fy.year_end_date = %s
        LIMIT 1
        """,
        (company, getdate(from_date), getdate(to_date)),
    )
    return rows[0][0] if rows else None


def get_cumulative_archived_balance(company, account, as_of_date,
                                     cost_center=None, project=None,
                                     party_type=None, party=None):
    fiscal_year = _latest_archived_fy_ending_on_or_before(company, as_of_date)
    if not fiscal_year:
        return (0.0, 0.0)
    filters = ["fiscal_year = %s", "company = %s", "account = %s", "is_active = 1"]
    params = [fiscal_year, company, account]
    if cost_center:
        filters.append("IFNULL(cost_center, '') = %s"); params.append(cost_center)
    if project:
        filters.append("IFNULL(project, '') = %s"); params.append(project)
    if party_type:
        filters.append("IFNULL(party_type, '') = %s"); params.append(party_type)
    if party:
        filters.append("IFNULL(party, '') = %s"); params.append(party)
    where = " AND ".join(filters)
    row = frappe.db.sql(
        f"SELECT SUM(IFNULL(closing_debit, 0)) AS d, "
        f"SUM(IFNULL(closing_credit, 0)) AS c "
        f"FROM `tabArchive Account Balance` WHERE {where}",
        tuple(params), as_dict=True,
    )
    if row and row[0]:
        return (float(row[0].d or 0), float(row[0].c or 0))
    return (0.0, 0.0)


def get_all_archived_account_balances(company, as_of_date,
                                       cost_center=None, project=None,
                                       party_type=None, party=None):
    fiscal_year = _latest_archived_fy_ending_on_or_before(company, as_of_date)
    if not fiscal_year:
        return {}
    filters = ["fiscal_year = %s", "company = %s", "is_active = 1"]
    params = [fiscal_year, company]
    if cost_center:
        filters.append("IFNULL(cost_center, '') = %s"); params.append(cost_center)
    if project:
        filters.append("IFNULL(project, '') = %s"); params.append(project)
    if party_type:
        filters.append("IFNULL(party_type, '') = %s"); params.append(party_type)
    if party:
        filters.append("IFNULL(party, '') = %s"); params.append(party)
    where = " AND ".join(filters)
    rows = frappe.db.sql(
        f"SELECT account, SUM(IFNULL(closing_debit, 0)) AS d, "
        f"SUM(IFNULL(closing_credit, 0)) AS c "
        f"FROM `tabArchive Account Balance` WHERE {where} GROUP BY account",
        tuple(params), as_dict=True,
    )
    return {r.account: (float(r.d or 0), float(r.c or 0)) for r in rows}


def get_archived_year_closing_balances(company, fiscal_year,
                                        cost_center=None, project=None,
                                        party_type=None, party=None):
    filters = ["fiscal_year = %s", "company = %s", "is_active = 1"]
    params = [fiscal_year, company]
    if cost_center:
        filters.append("IFNULL(cost_center, '') = %s"); params.append(cost_center)
    if project:
        filters.append("IFNULL(project, '') = %s"); params.append(project)
    if party_type:
        filters.append("IFNULL(party_type, '') = %s"); params.append(party_type)
    if party:
        filters.append("IFNULL(party, '') = %s"); params.append(party)
    where = " AND ".join(filters)
    rows = frappe.db.sql(
        f"SELECT account, SUM(IFNULL(closing_debit, 0)) AS d, "
        f"SUM(IFNULL(closing_credit, 0)) AS c "
        f"FROM `tabArchive Account Balance` WHERE {where} GROUP BY account",
        tuple(params), as_dict=True,
    )
    return {r.account: (float(r.d or 0), float(r.c or 0)) for r in rows}


def get_archived_year_opening_balances(company, fiscal_year,
                                        cost_center=None, project=None,
                                        party_type=None, party=None):
    filters = ["fiscal_year = %s", "company = %s", "is_active = 1"]
    params = [fiscal_year, company]
    if cost_center:
        filters.append("IFNULL(cost_center, '') = %s"); params.append(cost_center)
    if project:
        filters.append("IFNULL(project, '') = %s"); params.append(project)
    if party_type:
        filters.append("IFNULL(party_type, '') = %s"); params.append(party_type)
    if party:
        filters.append("IFNULL(party, '') = %s"); params.append(party)
    where = " AND ".join(filters)
    rows = frappe.db.sql(
        f"SELECT account, SUM(IFNULL(opening_debit, 0)) AS d, "
        f"SUM(IFNULL(opening_credit, 0)) AS c "
        f"FROM `tabArchive Account Balance` WHERE {where} GROUP BY account",
        tuple(params), as_dict=True,
    )
    return {r.account: (float(r.d or 0), float(r.c or 0)) for r in rows}


def get_archived_year_period_movements(company, fiscal_year,
                                         cost_center=None, project=None,
                                         party_type=None, party=None):
    filters = ["fiscal_year = %s", "company = %s", "is_active = 1"]
    params = [fiscal_year, company]
    if cost_center:
        filters.append("IFNULL(cost_center, '') = %s"); params.append(cost_center)
    if project:
        filters.append("IFNULL(project, '') = %s"); params.append(project)
    if party_type:
        filters.append("IFNULL(party_type, '') = %s"); params.append(party_type)
    if party:
        filters.append("IFNULL(party, '') = %s"); params.append(party)
    where = " AND ".join(filters)
    rows = frappe.db.sql(
        f"SELECT account, SUM(IFNULL(period_debit, 0)) AS d, "
        f"SUM(IFNULL(period_credit, 0)) AS c "
        f"FROM `tabArchive Account Balance` WHERE {where} GROUP BY account",
        tuple(params), as_dict=True,
    )
    return {r.account: (float(r.d or 0), float(r.c or 0)) for r in rows}


def get_column_period_balances(company, col_from_date, col_to_date,
                                cost_center=None, project=None,
                                party_type=None, party=None,
                                mode="closing"):
    """
    For a specific column date range (used by comparative BS / P&L):
      * mode='closing' - return cumulative closing as of col_to_date
      * mode='period'  - return net movement in [col_from_date, col_to_date]

    This matches an archived fiscal year when the column dates align exactly.
    When they don't align, we still do a best-effort lookup:
      - closing: use the latest archived FY ending <= col_to_date
      - period:  sum period_debit/period_credit of all archived FYs fully
                 inside [col_from_date, col_to_date]
    """
    if mode == "closing":
        fiscal_year = _latest_archived_fy_ending_on_or_before(company, col_to_date)
        if not fiscal_year:
            return {}
        return get_archived_year_closing_balances(
            company, fiscal_year, cost_center, project, party_type, party,
        )

    # mode == period
    filters = ["aab.company = %s", "aab.is_active = 1",
               "fy.year_start_date >= %s", "fy.year_end_date <= %s"]
    params = [company, getdate(col_from_date), getdate(col_to_date)]
    if cost_center:
        filters.append("IFNULL(aab.cost_center, '') = %s"); params.append(cost_center)
    if project:
        filters.append("IFNULL(aab.project, '') = %s"); params.append(project)
    if party_type:
        filters.append("IFNULL(aab.party_type, '') = %s"); params.append(party_type)
    if party:
        filters.append("IFNULL(aab.party, '') = %s"); params.append(party)
    where = " AND ".join(filters)
    rows = frappe.db.sql(
        f"""
        SELECT aab.account,
               SUM(IFNULL(aab.period_debit, 0)) AS d,
               SUM(IFNULL(aab.period_credit, 0)) AS c
        FROM `tabArchive Account Balance` aab
        JOIN `tabFiscal Year` fy ON fy.name = aab.fiscal_year
        WHERE {where}
        GROUP BY aab.account
        """,
        tuple(params), as_dict=True,
    )
    return {r.account: (float(r.d or 0), float(r.c or 0)) for r in rows}


def get_party_opening(company, party_type, party, as_of_date, account=None):
    """Return (debit, credit) archived opening for a specific party as of date."""
    fiscal_year = _latest_archived_fy_ending_on_or_before(company, as_of_date)
    if not fiscal_year:
        return (0.0, 0.0)
    filters = ["fiscal_year = %s", "company = %s",
               "IFNULL(party_type, '') = %s", "IFNULL(party, '') = %s",
               "is_active = 1"]
    params = [fiscal_year, company, party_type or "", party or ""]
    if account:
        filters.append("account = %s"); params.append(account)
    where = " AND ".join(filters)
    row = frappe.db.sql(
        f"SELECT SUM(IFNULL(closing_debit, 0)) AS d, "
        f"SUM(IFNULL(closing_credit, 0)) AS c "
        f"FROM `tabArchive Account Balance` WHERE {where}",
        tuple(params), as_dict=True,
    )
    if row and row[0]:
        return (float(row[0].d or 0), float(row[0].c or 0))
    return (0.0, 0.0)


def get_all_parties_opening(company, as_of_date, party_type=None):
    """Return {(party_type, party, account): (debit, credit)} - all parties with
    archived closing balances at as_of_date."""
    fiscal_year = _latest_archived_fy_ending_on_or_before(company, as_of_date)
    if not fiscal_year:
        return {}
    filters = ["fiscal_year = %s", "company = %s",
               "IFNULL(party, '') != ''", "is_active = 1"]
    params = [fiscal_year, company]
    if party_type:
        filters.append("party_type = %s"); params.append(party_type)
    where = " AND ".join(filters)
    rows = frappe.db.sql(
        f"""
        SELECT party_type, party, account,
               SUM(IFNULL(closing_debit, 0)) AS d,
               SUM(IFNULL(closing_credit, 0)) AS c
        FROM `tabArchive Account Balance`
        WHERE {where}
        GROUP BY party_type, party, account
        """,
        tuple(params), as_dict=True,
    )
    return {
        (r.party_type, r.party, r.account): (float(r.d or 0), float(r.c or 0))
        for r in rows
    }
