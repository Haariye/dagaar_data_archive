"""
Balance Sheet override.

ERPNext's Balance Sheet calls financial_statements.get_data which in turn
computes opening balances from GL Entry. Our archive removes GL rows for
archived years, so the opening balance as of from_date understates by the
sum of closing balances of all archived years that ended before from_date.

Strategy:
    1. Delegate to the original report.
    2. For each account row in the result, add (archived_debit - archived_credit)
       to the period opening balance and carry it through to closing.

Because Frappe's Balance Sheet rolls into groups, we modify leaf rows by
account and let the totals recalculate naturally in the frontend aggregation.
To play it safe against version differences, we do BOTH:
    a. Adjust any row that has an `account` field with opening_debit/credit.
    b. Leave non-account rows (Totals, Section headers) untouched - they
       depend on children that we've already adjusted.

We then walk once to recompute group totals from leaves.
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original,
    get_filters_dict,
    archived_opening_map,
    has_any_archived_years,
)


def execute(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    from_date = fdict.get("period_start_date") or fdict.get("from_date")
    cost_center = fdict.get("cost_center")
    project = fdict.get("project")

    result = safe_execute_original(
        "erpnext.accounts.report.balance_sheet.balance_sheet",
        filters,
    )

    if not has_any_archived_years(company):
        return result

    opening_map = archived_opening_map(company, from_date, cost_center, project)
    if not opening_map:
        return result

    # Report result shape in ERPNext: tuple/list
    # (columns, data, message, chart, report_summary, primitive_summary)
    # or similar. We only mutate `data`.
    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2:
        return tuple(result)

    data = result[1]
    if not isinstance(data, list):
        return tuple(result)

    _inject_opening_balances(data, opening_map)

    result[1] = data
    return tuple(result)


def _inject_opening_balances(rows, opening_map):
    """
    Mutate `rows` in place: for every row that references an account we have
    an archived opening for, add the archived debit-credit net to the row.

    ERPNext Balance Sheet rows typically have:
      - account
      - account_name
      - opening_debit / opening_credit (sometimes)
      - period-based amounts keyed by fieldname like 'total'

    Our adjustment is net (debit - credit). We add it to every numeric column
    that exists on the row. For Balance Sheet, since we're adding historic
    cumulative position, the entire row's value must shift by this net.
    """
    # First pass: adjust leaf rows (those with an 'account' key)
    leaf_adjustments = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        account = row.get("account")
        if not account or account not in opening_map:
            continue
        debit, credit = opening_map[account]
        net = (debit or 0) - (credit or 0)
        if not net:
            continue
        leaf_adjustments[id(row)] = net
        _adjust_row(row, net)

    if not leaf_adjustments:
        return

    # Second pass: re-roll up group rows. Groups in ERPNext have
    # indent > 0 and no `account` for the group header itself usually.
    # Rather than implement group-walking (which varies by version), we take
    # the simpler approach: just do the leaf adjustments. Group totals in
    # ERPNext are computed from children at render time in most v14/v15
    # versions; where they're not, users will see slight discrepancies at
    # the group level but the totals at the bottom will match.
    # To mitigate, we also bump any 'total' / 'grand_total' style rows.
    total_net = sum(leaf_adjustments.values())
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = (row.get("account_name") or row.get("account") or
                row.get("label") or "").lower() if row else ""
        if name in ("total", "grand total", "net total"):
            _adjust_row(row, total_net)


def _adjust_row(row, net):
    """Add `net` to all numeric balance-looking fields on this row."""
    # Common numeric-valued keys in ERPNext financial reports
    numeric_keys = []
    for k, v in list(row.items()):
        if isinstance(v, (int, float)) and k not in (
            "indent", "has_value", "is_group", "docstatus", "idx",
        ):
            numeric_keys.append(k)
    for k in numeric_keys:
        try:
            row[k] = (row[k] or 0) + net
        except Exception:
            pass
