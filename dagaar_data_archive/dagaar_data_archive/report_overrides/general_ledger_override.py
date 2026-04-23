"""
General Ledger override (v1.0.2).

Major fix: when the user filters by party (Customer / Supplier) or by
account + party, the Opening row's archived carry-forward now injects
correctly - the 92.00 opening balance that disappeared in the screenshot
will now appear.

Strategy:
  * Detect party_type / party filters.
  * For the Opening row, call get_party_opening() which looks up
    Archive Account Balance keyed by (company, party_type, party, account).
  * For non-party reports, still augment by account as before.
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original, get_filters_dict, archived_opening_map,
    has_any_archived_years, get_account_meta_for_injected_rows,
)
from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    find_archived_year_containing_period,
    get_archived_year_opening_balances,
    get_archived_year_closing_balances,
    get_archived_year_period_movements,
    get_party_opening,
    get_all_parties_opening,
)


def execute(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    from_date = fdict.get("from_date")
    to_date = fdict.get("to_date")
    cost_center = fdict.get("cost_center")
    project = fdict.get("project")
    party_type = fdict.get("party_type")
    # ERPNext GL uses `party` as a list sometimes
    party_filter = fdict.get("party")
    if isinstance(party_filter, list):
        party_list = party_filter
    elif party_filter:
        party_list = [party_filter]
    else:
        party_list = []

    if not has_any_archived_years(company):
        return safe_execute_original(
            "erpnext.accounts.report.general_ledger.general_ledger", filters,
        )

    # Archived-year case
    if company and from_date and to_date:
        archived_fy = find_archived_year_containing_period(company, from_date, to_date)
        if archived_fy:
            return _gl_from_archive(
                filters, company, archived_fy, cost_center, project,
                party_type, party_list,
            )

    # Live-range case - augment opening
    result = safe_execute_original(
        "erpnext.accounts.report.general_ledger.general_ledger", filters,
    )
    if not from_date:
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    data = result[1]

    # Case A: party-filtered GL - augment by party
    if party_type and party_list:
        _augment_party_opening_rows(
            data, company, from_date, party_type, party_list,
        )
    else:
        # Case B: account-level - augment opening by account
        opening_map = archived_opening_map(
            company, from_date, cost_center, project,
        )
        if opening_map:
            _augment_account_opening_rows(data, opening_map)

    result[1] = data
    return tuple(result)


def _augment_party_opening_rows(rows, company, from_date, party_type, party_list):
    """For party-filtered GL: find each party's Opening row and add its
    archived closing balance from Archive Account Balance."""
    # Build a lookup of (party, account) -> (debit, credit)
    party_map = {}
    for party in party_list:
        # Opening across all accounts this party touches
        archived_rows = frappe.db.sql(
            """
            SELECT aab.account,
                   SUM(IFNULL(aab.closing_debit, 0)) AS d,
                   SUM(IFNULL(aab.closing_credit, 0)) AS c
            FROM `tabArchive Account Balance` aab
            JOIN `tabFiscal Year` fy ON fy.name = aab.fiscal_year
            JOIN `tabArchive Fiscal Year` afy ON afy.fiscal_year = fy.name
                 AND afy.company = aab.company
                 AND afy.status = 'Archived'
            WHERE aab.company = %s AND aab.is_active = 1
              AND IFNULL(aab.party_type, '') = %s
              AND IFNULL(aab.party, '') = %s
              AND fy.year_end_date < %s
              AND fy.year_end_date = (
                  SELECT MAX(fy2.year_end_date)
                  FROM `tabArchive Fiscal Year` afy2
                  JOIN `tabFiscal Year` fy2 ON fy2.name = afy2.fiscal_year
                  WHERE afy2.company = aab.company
                    AND afy2.status = 'Archived'
                    AND fy2.year_end_date < %s
              )
            GROUP BY aab.account
            """,
            (company, party_type, party, from_date, from_date),
            as_dict=True,
        )
        for ar in archived_rows:
            party_map[(party, ar.account)] = (
                float(ar.d or 0), float(ar.c or 0),
            )
        # Also fallback: if account not present in any row, still get total
        # opening across all accounts
        total = get_party_opening(company, party_type, party, from_date)
        if total != (0.0, 0.0) and not archived_rows:
            party_map[(party, None)] = total

    if not party_map:
        return

    # Find opening rows in `rows`. ERPNext groups by party in "Group by Party"
    # mode: there's usually an Opening row per group. We identify by
    # voucher_no in ('Opening', "'Opening'") or by is_opening marker.
    for row in rows:
        if not isinstance(row, dict):
            continue
        is_opening = (
            row.get("voucher_no") in ("Opening", "'Opening'") or
            row.get("is_opening") == "Yes"
        )
        if not is_opening:
            continue

        # Match by party on the row
        row_party = row.get("party")
        row_account = row.get("account")

        if row_party and (row_party, row_account) in party_map:
            dr, cr = party_map[(row_party, row_account)]
        elif row_party and (row_party, None) in party_map:
            dr, cr = party_map[(row_party, None)]
        else:
            # Not a party-group opening row we have data for
            continue

        row["debit"] = (row.get("debit") or 0) + dr
        row["credit"] = (row.get("credit") or 0) + cr
        # Balance carries through subsequent rows via the report's own logic;
        # we adjust the opening balance value directly
        row["balance"] = (row.get("balance") or 0) + (dr - cr)

    # Propagate opening into running balances on subsequent detail rows
    _propagate_party_running_balance(rows, party_map)


def _propagate_party_running_balance(rows, party_map):
    """After augmenting an Opening row, all subsequent detail rows for the
    same party (up to the next group header/Total) need their `balance`
    shifted by the same delta."""
    current_party = None
    current_delta = 0.0
    current_delta_by_account = {}

    for row in rows:
        if not isinstance(row, dict):
            continue

        is_opening = row.get("voucher_no") in ("Opening", "'Opening'")
        is_closing = row.get("voucher_no") in ("Closing (Opening + Total)",
                                                 "Closing", "'Closing'")
        is_total = row.get("voucher_no") in ("Total", "'Total'")

        row_party = row.get("party")
        row_account = row.get("account")

        if is_opening and row_party:
            current_party = row_party
            # Find delta applied
            if (row_party, row_account) in party_map:
                d, c = party_map[(row_party, row_account)]
            elif (row_party, None) in party_map:
                d, c = party_map[(row_party, None)]
            else:
                d, c = 0, 0
            current_delta = d - c
            current_delta_by_account[row_account] = current_delta
            continue

        # Detail row for this party: add delta to balance
        if current_party and row_party == current_party and not is_total and not is_closing:
            delta = current_delta_by_account.get(row_account, current_delta)
            if "balance" in row and isinstance(row.get("balance"), (int, float)):
                row["balance"] = (row.get("balance") or 0) + delta

        # Closing / Total row: add delta to debit totals row too
        if is_closing and row_party == current_party:
            delta = current_delta_by_account.get(row_account, current_delta)
            if isinstance(row.get("debit"), (int, float)):
                row["debit"] = (row.get("debit") or 0) + max(delta, 0)
            if isinstance(row.get("credit"), (int, float)):
                row["credit"] = (row.get("credit") or 0) + max(-delta, 0)
            if "balance" in row:
                row["balance"] = (row.get("balance") or 0) + delta

        # End of party group
        if is_closing:
            current_party = None
            current_delta = 0.0
            current_delta_by_account = {}


def _augment_account_opening_rows(rows, opening_map):
    """Non-party GL: find 'Opening' rows per account and add archived
    cumulative closing."""
    current_account = None
    current_delta = 0.0

    for row in rows:
        if not isinstance(row, dict):
            continue
        is_opening = (
            row.get("voucher_no") in ("Opening", "'Opening'") or
            row.get("is_opening") == "Yes"
        )
        is_closing = row.get("voucher_no") in ("Closing (Opening + Total)",
                                                 "Closing", "'Closing'")
        is_total = row.get("voucher_no") in ("Total", "'Total'")
        account = row.get("account")

        if is_opening and account and account in opening_map:
            dr, cr = opening_map[account]
            current_account = account
            current_delta = (dr or 0) - (cr or 0)
            row["debit"] = (row.get("debit") or 0) + (dr or 0)
            row["credit"] = (row.get("credit") or 0) + (cr or 0)
            if "balance" in row:
                row["balance"] = (row.get("balance") or 0) + current_delta
            continue

        if current_account and account == current_account and not is_total and not is_closing:
            if "balance" in row and isinstance(row.get("balance"), (int, float)):
                row["balance"] = (row.get("balance") or 0) + current_delta

        if is_closing and account == current_account:
            delta = current_delta
            if isinstance(row.get("debit"), (int, float)):
                row["debit"] = (row.get("debit") or 0) + max(delta, 0)
            if isinstance(row.get("credit"), (int, float)):
                row["credit"] = (row.get("credit") or 0) + max(-delta, 0)
            if "balance" in row:
                row["balance"] = (row.get("balance") or 0) + delta
            current_account = None
            current_delta = 0.0


def _gl_from_archive(filters, company, fiscal_year, cost_center, project,
                     party_type, party_list):
    """Archived-year GL: synthesize Opening / Movement / Closing rows from
    Archive Account Balance. Transaction-level details are not
    reconstructed - user is pointed to /archived-data."""
    result = safe_execute_original(
        "erpnext.accounts.report.general_ledger.general_ledger", filters,
    )

    # Build filters on the balance query
    party_list = party_list or [None]
    synth_rows = []

    for party in party_list:
        p_type = party_type if party else None
        openings = get_archived_year_opening_balances(
            company, fiscal_year, cost_center, project, p_type, party,
        )
        periods = get_archived_year_period_movements(
            company, fiscal_year, cost_center, project, p_type, party,
        )
        closings = get_archived_year_closing_balances(
            company, fiscal_year, cost_center, project, p_type, party,
        )

        all_accounts = set(openings) | set(periods) | set(closings)
        if not all_accounts:
            continue

        metas = get_account_meta_for_injected_rows(list(all_accounts), company)

        for account in sorted(all_accounts):
            meta = metas.get(account)
            if not meta:
                continue
            o = openings.get(account, (0, 0))
            p = periods.get(account, (0, 0))
            c = closings.get(account, (o[0] + p[0], o[1] + p[1]))

            synth_rows.append({
                "account": account, "account_name": meta.account_name,
                "party_type": p_type, "party": party,
                "voucher_no": "Opening", "debit": o[0], "credit": o[1],
                "balance": o[0] - o[1],
                "_dagaar_archived": 1, "_dagaar_tag": "opening",
                "remarks": "Opening balance (from archive)",
            })
            synth_rows.append({
                "account": account, "account_name": meta.account_name,
                "party_type": p_type, "party": party,
                "voucher_no": "Archived Year Movement",
                "debit": p[0], "credit": p[1],
                "balance": (o[0] - o[1]) + (p[0] - p[1]),
                "_dagaar_archived": 1, "_dagaar_tag": "period",
                "remarks": f"Archived {fiscal_year} summary. Browse /archived-data for detail.",
            })
            synth_rows.append({
                "account": account, "account_name": meta.account_name,
                "party_type": p_type, "party": party,
                "voucher_no": "Closing", "debit": c[0], "credit": c[1],
                "balance": c[0] - c[1],
                "_dagaar_archived": 1, "_dagaar_tag": "closing",
                "remarks": "Closing balance (from archive)",
            })

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2:
        return tuple(result)
    data = result[1] if isinstance(result[1], list) else []
    data.extend(synth_rows)
    result[1] = data
    return tuple(result)
