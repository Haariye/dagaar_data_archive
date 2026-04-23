"""
Shared helpers for financial-report overrides (v1.0.2 fix).

Fix: ERPNext reports mutate filters as attributes (filters.party = ...),
which requires frappe._dict, not a plain dict. We now convert before
calling the original report.
"""

import re
import frappe
from frappe.utils import getdate

from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    get_all_archived_account_balances,
    find_archived_year_containing_period,
    find_archived_fy_by_exact_range,
    get_archived_year_closing_balances,
    get_archived_year_opening_balances,
    get_archived_year_period_movements,
    get_column_period_balances,
)


def has_any_archived_years(company=None):
    filters = {"status": "Archived"}
    if company:
        filters["company"] = company
    return bool(frappe.db.exists("Archive Fiscal Year", filters))


def get_filters_dict(filters):
    if isinstance(filters, dict):
        return dict(filters)
    if isinstance(filters, str):
        import json as _j
        try: return _j.loads(filters)
        except Exception: return {}
    if hasattr(filters, "__dict__"):
        return dict(filters.__dict__)
    return {}


def _to_attr_dict(filters):
    """Convert filters to frappe._dict so ERPNext reports can do filters.x = y."""
    if filters is None:
        return frappe._dict()
    if isinstance(filters, frappe._dict):
        return filters
    if isinstance(filters, dict):
        return frappe._dict(filters)
    if isinstance(filters, str):
        import json as _j
        try:
            return frappe._dict(_j.loads(filters))
        except Exception:
            return frappe._dict()
    if hasattr(filters, "__dict__"):
        return frappe._dict(filters.__dict__)
    return frappe._dict()


def safe_execute_original(report_path, filters):
    try:
        module = frappe.get_module(report_path)
    except Exception as e:
        frappe.throw(f"Original report module not found: {report_path} ({e})")
    execute = getattr(module, "execute", None)
    if not execute:
        frappe.throw(f"Original report has no execute(): {report_path}")
    # ERPNext reports expect an attribute-style dict
    return execute(_to_attr_dict(filters))


def archived_opening_map(company, as_of_date, cost_center=None, project=None,
                        party_type=None, party=None):
    if not company or not as_of_date:
        return {}
    return get_all_archived_account_balances(
        company=company, as_of_date=as_of_date,
        cost_center=cost_center, project=project,
        party_type=party_type, party=party,
    )


def get_account_meta_for_injected_rows(accounts, company):
    if not accounts:
        return {}
    placeholders = ", ".join(["%s"] * len(accounts))
    rows = frappe.db.sql(
        f"""
        SELECT name, account_name, parent_account, root_type, report_type,
               account_type, account_number, is_group, account_currency
        FROM `tabAccount`
        WHERE name IN ({placeholders}) AND company = %s
        """,
        list(accounts) + [company], as_dict=True,
    )
    return {r.name: r for r in rows}


def _synthetic_account_row(acc_meta, debit=0, credit=0,
                           opening_debit=None, opening_credit=None,
                           period_debit=None, period_credit=None,
                           closing_debit=None, closing_credit=None,
                           balance=None, tag="archived"):
    row = {
        "account": acc_meta.name,
        "account_name": acc_meta.account_name or acc_meta.name,
        "parent_account": acc_meta.parent_account,
        "indent": 1,
        "has_value": True,
        "is_group": 0,
        "account_type": acc_meta.account_type,
        "root_type": acc_meta.root_type,
        "report_type": acc_meta.report_type,
        "currency": acc_meta.account_currency,
        "account_currency": acc_meta.account_currency,
        "_dagaar_archived": 1,
        "_dagaar_tag": tag,
    }
    if opening_debit is not None: row["opening_debit"] = opening_debit
    if opening_credit is not None: row["opening_credit"] = opening_credit
    if period_debit is not None: row["debit"] = period_debit
    if period_credit is not None: row["credit"] = period_credit
    if closing_debit is not None: row["closing_debit"] = closing_debit
    if closing_credit is not None: row["closing_credit"] = closing_credit
    if balance is not None: row["balance"] = balance
    net = (closing_debit or debit or 0) - (closing_credit or credit or 0)
    row["total"] = net
    return row


def detect_column_periods(columns, filters):
    result = []
    if not columns:
        return result
    for col in columns:
        if isinstance(col, dict):
            d = col
        elif hasattr(col, "__dict__"):
            d = dict(col.__dict__)
        elif isinstance(col, str):
            continue
        else:
            continue

        fieldname = d.get("fieldname") or d.get("field") or ""
        label = d.get("label") or ""
        from_d = d.get("from_date") or d.get("period_start_date")
        to_d = d.get("to_date") or d.get("period_end_date")

        if not (from_d and to_d):
            m = re.search(r"(20\d{2})", fieldname + " " + label)
            if m:
                year = int(m.group(1))
                fy_row = frappe.db.sql(
                    "SELECT name, year_start_date, year_end_date "
                    "FROM `tabFiscal Year` "
                    "WHERE YEAR(year_end_date) = %s LIMIT 1",
                    (year,), as_dict=True,
                )
                if fy_row:
                    from_d = fy_row[0].year_start_date
                    to_d = fy_row[0].year_end_date

        is_total = bool(d.get("is_group") or d.get("is_total") or
                        "total" in (fieldname or "").lower() or
                        "total" in (label or "").lower())

        if from_d and to_d:
            result.append({
                "fieldname": fieldname,
                "label": label,
                "from_date": getdate(from_d),
                "to_date": getdate(to_d),
                "is_total": is_total,
            })
    return result


def inject_column_values_from_archive(rows, columns_info, company,
                                       cost_center=None, project=None,
                                       mode="closing"):
    if not columns_info:
        return
    for col in columns_info:
        if col["is_total"]:
            continue
        fiscal_year = find_archived_fy_by_exact_range(
            company, col["from_date"], col["to_date"],
        )
        if not fiscal_year:
            fiscal_year = find_archived_year_containing_period(
                company, col["from_date"], col["to_date"],
            )
            if not fiscal_year:
                continue
        if mode == "period":
            bal_map = get_archived_year_period_movements(
                company, fiscal_year, cost_center, project,
            )
        else:
            bal_map = get_archived_year_closing_balances(
                company, fiscal_year, cost_center, project,
            )
        if not bal_map:
            continue
        field = col["fieldname"]
        for row in rows:
            if not isinstance(row, dict):
                continue
            account = row.get("account")
            if not account:
                continue
            if account in bal_map:
                dr, cr = bal_map[account]
                if mode == "period":
                    root_type = (row.get("root_type") or "").lower()
                    if root_type == "expense":
                        val = (dr or 0) - (cr or 0)
                    else:
                        val = (cr or 0) - (dr or 0)
                else:
                    val = (dr or 0) - (cr or 0)
                row[field] = val
