"""Accounts Payable / AP Summary override (v1.0.2)."""

import frappe

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original, get_filters_dict, has_any_archived_years,
)
from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    get_all_parties_opening,
)


AP_REPORT_PATH = "erpnext.accounts.report.accounts_payable.accounts_payable"
AP_SUMMARY_PATH = "erpnext.accounts.report.accounts_payable_summary.accounts_payable_summary"


def _inject_supplier_rows(result, company, report_date):
    if not has_any_archived_years(company): return result
    if not (company and report_date): return result

    party_map = get_all_parties_opening(company, report_date, party_type="Supplier")
    if not party_map: return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    data = result[1]
    per_party = {}
    for (_, party, _), (dr, cr) in party_map.items():
        net = (cr or 0) - (dr or 0)  # payables are credit-positive
        if net == 0: continue
        per_party[party] = per_party.get(party, 0) + net

    if not per_party: return tuple(result)

    company_currency = frappe.db.get_value("Company", company, "default_currency") or ""

    for party, net in per_party.items():
        if net > 0:
            synth = {
                "party_type": "Supplier",
                "party": party,
                "voucher_type": "Archived Opening",
                "voucher_no": f"ARCHIVED-SUPPLIER",
                "posting_date": report_date,
                "due_date": report_date,
                "invoiced_amount": net,
                "paid_amount": 0,
                "outstanding": net,
                "outstanding_amount": net,
                "future_amount": 0,
                "currency": company_currency,
                "_dagaar_archived": 1,
                "remarks": "Carry-forward from archived fiscal year(s).",
            }
            data.append(synth)

    result[1] = data
    return tuple(result)


def execute_ap(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    report_date = fdict.get("report_date") or fdict.get("to_date")
    result = safe_execute_original(AP_REPORT_PATH, filters)
    return _inject_supplier_rows(result, company, report_date)


def execute_ap_summary(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    report_date = fdict.get("report_date") or fdict.get("to_date")
    result = safe_execute_original(AP_SUMMARY_PATH, filters)
    return _inject_supplier_rows(result, company, report_date)
