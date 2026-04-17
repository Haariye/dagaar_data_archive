"""
General Ledger override.

The General Ledger shows individual GL entries plus opening/closing. When a
user filters by an account for a date range, they expect:
  - An 'Opening' row
  - The individual transactions in range
  - A 'Closing' row

Archived transactions won't appear in the live GL rows, but the opening should
still include their cumulative impact if they occurred before from_date.

We inject an archive opening balance row into each account's section.
Detailed line-by-line transactions from archived years are NOT restored into
the GL report - users who need them can use the archived-data browser.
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
    from_date = fdict.get("from_date")
    cost_center = fdict.get("cost_center")
    project = fdict.get("project")

    result = safe_execute_original(
        "erpnext.accounts.report.general_ledger.general_ledger",
        filters,
    )

    if not has_any_archived_years(company):
        return result
    if not from_date:
        return result

    opening_map = archived_opening_map(company, from_date, cost_center, project)
    if not opening_map:
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    data = result[1]
    _augment_opening_rows(data, opening_map)
    result[1] = data
    return tuple(result)


def _augment_opening_rows(rows, opening_map):
    """
    For each row that looks like 'Opening (opening_debit/credit set, account set)',
    add the archived debit/credit for that account.
    """
    for row in rows:
        if not isinstance(row, dict):
            continue
        account = row.get("account")
        if not account or account not in opening_map:
            continue
        label = (row.get("voucher_type") or "").lower() + " " + \
                (row.get("against_voucher") or "").lower()
        # Opening rows in ERPNext's GL report typically have either
        # `voucher_no == 'Opening'` or a specific marker
        is_opening = (
            row.get("voucher_no") in ("Opening", "'Opening'") or
            row.get("is_opening") == "Yes" or
            "opening" in label
        )
        dr, cr = opening_map[account]
        if is_opening:
            row["debit"] = (row.get("debit") or 0) + (dr or 0)
            row["credit"] = (row.get("credit") or 0) + (cr or 0)
            row["balance"] = (row.get("balance") or 0) + ((dr or 0) - (cr or 0))
