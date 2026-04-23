"""
Accounts Receivable / AR Summary override (v1.0.2).

After archiving, old unpaid invoices won't appear on the AR report because
their source rows (Sales Invoice, GL Entry) are archived. We inject a
synthetic "Archived Opening Balance" row per customer from Archive Account
Balance so the customer's total outstanding is still correct.

Note: This injection does not reconstruct invoice-level aging detail.
For detail, users should consult /archived-data. The TOTAL balance per
customer will be accurate - which is what drives collection decisions.
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.report_overrides.common import (
    safe_execute_original, get_filters_dict, has_any_archived_years,
)
from dagaar_data_archive.dagaar_data_archive.archiver.balance_computer import (
    get_all_parties_opening,
)


AR_REPORT_PATH = "erpnext.accounts.report.accounts_receivable.accounts_receivable"
AR_SUMMARY_PATH = "erpnext.accounts.report.accounts_receivable_summary.accounts_receivable_summary"


def _inject_party_rows(result, company, report_date, party_type="Customer"):
    """Generic injection: add a synthetic row per party with archived balance."""
    if not has_any_archived_years(company):
        return result
    if not (company and report_date):
        return result

    party_map = get_all_parties_opening(company, report_date, party_type=party_type)
    if not party_map:
        return result

    result = list(result) if isinstance(result, tuple) else list(result)
    if len(result) < 2 or not isinstance(result[1], list):
        return tuple(result)

    data = result[1]

    # Aggregate per party across accounts (AR reports show one line per
    # customer per invoice, or summary per customer - we add one summary line)
    per_party = {}
    for (p_type, party, account), (dr, cr) in party_map.items():
        net = (dr or 0) - (cr or 0)
        if net == 0:
            continue
        per_party[party] = per_party.get(party, 0) + net

    if not per_party:
        return tuple(result)

    # Build synthetic rows. AR report rows have keys like:
    # party_type, party, voucher_type, voucher_no, posting_date, due_date,
    # invoiced_amount, paid_amount, outstanding, future_amount, currency, etc.
    company_currency = frappe.db.get_value("Company", company, "default_currency") or ""

    for party, net in per_party.items():
        if net > 0:
            # Receivable (debit balance)
            synth = {
                "party_type": party_type,
                "party": party,
                "voucher_type": "Archived Opening",
                "voucher_no": f"ARCHIVED-{party_type.upper()}",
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


def execute_ar(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    report_date = fdict.get("report_date") or fdict.get("to_date")
    result = safe_execute_original(AR_REPORT_PATH, filters)
    return _inject_party_rows(result, company, report_date, party_type="Customer")


def execute_ar_summary(filters=None):
    fdict = get_filters_dict(filters)
    company = fdict.get("company")
    report_date = fdict.get("report_date") or fdict.get("to_date")
    result = safe_execute_original(AR_SUMMARY_PATH, filters)
    return _inject_party_rows(result, company, report_date, party_type="Customer")
