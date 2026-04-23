"""Customer Ledger Summary & Supplier Ledger Summary overrides."""

import frappe

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original, get_filters_dict, has_any_archived_years,
)
from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    get_all_parties_opening,
)


def _augment_ledger_summary(result, company, from_date, party_type):
    if not has_any_archived_years(company): return result
    if not (company and from_date): return result

    party_map = get_all_parties_opening(company, from_date, party_type=party_type)
    if not party_map: return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    data = result[1]
    # Aggregate per party
    per_party = {}
    for (_, party, _), (dr, cr) in party_map.items():
        per_party[party] = per_party.get(party, [0, 0])
        per_party[party][0] += dr or 0
        per_party[party][1] += cr or 0

    # Augment existing rows
    existing_parties = set()
    for row in data:
        if not isinstance(row, dict): continue
        party = row.get("party") or row.get("customer") or row.get("supplier")
        if not party: continue
        existing_parties.add(party)
        if party in per_party:
            dr, cr = per_party[party]
            # Ledger Summary shows: opening_balance, invoiced, paid, return, closing_balance
            if "opening_balance" in row:
                net = (dr - cr) if party_type == "Customer" else (cr - dr)
                row["opening_balance"] = (row.get("opening_balance") or 0) + net
                row["closing_balance"] = (row.get("closing_balance") or 0) + net

    # Add synthetic rows for parties not in live data
    for party, (dr, cr) in per_party.items():
        if party in existing_parties: continue
        net = (dr - cr) if party_type == "Customer" else (cr - dr)
        if net == 0: continue
        synth = {
            "party": party,
            "customer" if party_type == "Customer" else "supplier": party,
            "party_name": party,
            "opening_balance": net,
            "invoiced_amount": 0,
            "paid_amount": 0,
            "return_amount": 0,
            "closing_balance": net,
            "currency": frappe.db.get_value("Company", company, "default_currency") or "",
            "_dagaar_archived": 1,
        }
        data.append(synth)

    result[1] = data
    return tuple(result)


def execute_customer(filters=None):
    fdict = get_filters_dict(filters)
    result = safe_execute_original(
        "erpnext.accounts.report.customer_ledger_summary.customer_ledger_summary",
        filters,
    )
    return _augment_ledger_summary(
        result, fdict.get("company"), fdict.get("from_date"), "Customer",
    )


def execute_supplier(filters=None):
    fdict = get_filters_dict(filters)
    result = safe_execute_original(
        "erpnext.accounts.report.supplier_ledger_summary.supplier_ledger_summary",
        filters,
    )
    return _augment_ledger_summary(
        result, fdict.get("company"), fdict.get("from_date"), "Supplier",
    )
