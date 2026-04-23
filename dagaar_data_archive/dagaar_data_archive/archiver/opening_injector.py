"""
Opening-balance injector.

When a fiscal year is archived, this module creates synthetic GL Entry rows
in the LIVE tabGL Entry table. These rows:

  * Are tagged is_opening = 'Yes'
  * Have posting_date = year_end_date + 1 day (the first day of the NEXT
    fiscal year)
  * Encode the closing position of every account / party / cost_center /
    project as of the end of the archived year
  * Have voucher_type = 'Period Closing Voucher' (the same voucher type
    ERPNext uses for its own year-end closing), voucher_no set to a
    dagaar-specific marker
  * Are tagged with custom dagaar fields (_dagaar_archived = 1,
    _dagaar_source_fiscal_year = <fiscal_year>) so we can identify and
    remove them during restore

ERPNext's Balance Sheet, P&L, Trial Balance and General Ledger read from
GL Entry natively. Because these synthetic rows exist in the live table,
all reports show correct carry-forward opening balances automatically.
No report override is needed for this (though the overrides remain as a
safety net for edge cases).

Safe to call repeatedly. Idempotent: removes existing dagaar opening rows
for the (fiscal_year, company) pair before inserting new ones.

On restore, these rows are removed so the ORIGINAL archived GL rows (which
are moved back to live) become the true source again.
"""

import frappe
from frappe.utils import add_days, now_datetime, getdate, get_datetime

from dagaar_data_archive.dagaar_data_archive.archiver.validator import (
    get_fiscal_year_dates,
)


DAGAAR_VOUCHER_PREFIX = "DAGAAR-OPEN-"
DAGAAR_VOUCHER_TYPE = "Period Closing Voucher"


def _ensure_custom_cols_exist():
    """
    Ensure tabGL Entry has our two marker columns:
      * _dagaar_archived (Int)
      * _dagaar_source_fiscal_year (Varchar 140)

    These are only present on synthetic opening rows. They do NOT affect
    any existing ERPNext behaviour. Their sole purpose is to let us
    cleanly remove the synthetic rows during restore.

    Added via Custom Field docs so they survive bench migrate and show up
    as normal Frappe custom fields.
    """
    for fieldname, fieldtype, options in [
        ("_dagaar_archived", "Int", None),
        ("_dagaar_source_fiscal_year", "Data", None),
    ]:
        if not frappe.db.exists("Custom Field",
                                 {"dt": "GL Entry", "fieldname": fieldname}):
            try:
                cf = frappe.get_doc({
                    "doctype": "Custom Field",
                    "dt": "GL Entry",
                    "fieldname": fieldname,
                    "label": fieldname.replace("_", " ").strip().title(),
                    "fieldtype": fieldtype,
                    "hidden": 1,
                    "read_only": 1,
                    "no_copy": 1,
                    "print_hide": 1,
                    "report_hide": 1,
                    "insert_after": "is_opening",
                })
                if options:
                    cf.options = options
                cf.insert(ignore_permissions=True)
                frappe.db.commit()
            except Exception:
                frappe.log_error(frappe.get_traceback(),
                                 f"Dagaar: could not create Custom Field {fieldname}")


def _voucher_no(fiscal_year, company_abbr):
    """Unique-ish voucher_no so synthetic rows are easy to identify."""
    return f"{DAGAAR_VOUCHER_PREFIX}{fiscal_year}-{company_abbr}"


def remove_opening_entries(fiscal_year, company):
    """Remove any previously-injected synthetic opening rows for this
    (fiscal_year, company). Used before re-inject and during restore."""
    frappe.db.sql(
        """
        DELETE FROM `tabGL Entry`
        WHERE IFNULL(`_dagaar_archived`, 0) = 1
          AND `_dagaar_source_fiscal_year` = %s
          AND company = %s
        """,
        (fiscal_year, company),
    )
    frappe.db.commit()


def inject_opening_entries(fiscal_year, company):
    """
    Inject synthetic opening GL Entry rows for the given archived fiscal
    year + company. Reads from Archive Account Balance.

    Returns number of rows inserted.

    Precondition: Archive Account Balance rows for (fiscal_year, company)
    must exist (populated by compute_and_store_closing_balances before
    the transaction rows are archived).
    """
    _ensure_custom_cols_exist()

    # Remove any previous injections (idempotency)
    remove_opening_entries(fiscal_year, company)

    start_date, end_date = get_fiscal_year_dates(fiscal_year)
    opening_date = add_days(end_date, 1)

    balances = frappe.get_all(
        "Archive Account Balance",
        filters={"fiscal_year": fiscal_year, "company": company, "is_active": 1},
        fields=["name", "account", "party_type", "party",
                "cost_center", "project", "account_currency",
                "closing_debit", "closing_credit"],
    )
    if not balances:
        return 0

    company_abbr = frappe.db.get_value("Company", company, "abbr") or "X"
    voucher_no = _voucher_no(fiscal_year, company_abbr)
    now = now_datetime()
    user = frappe.session.user or "Administrator"
    default_currency = frappe.db.get_value("Company", company, "default_currency") or ""

    # Check available columns on tabGL Entry - some sites may have slightly
    # different schemas (older ERPNext versions, customisations, etc.)
    available_cols = _gl_entry_columns()
    inserted = 0

    for b in balances:
        dr = float(b.closing_debit or 0)
        cr = float(b.closing_credit or 0)
        if dr == 0 and cr == 0:
            continue

        # Use a unique row name per account/party combination
        row_name = frappe.generate_hash(length=20)

        row = {
            "name": row_name,
            "creation": now,
            "modified": now,
            "modified_by": user,
            "owner": user,
            "docstatus": 1,
            "idx": 0,
            "posting_date": opening_date,
            "transaction_date": opening_date,
            "account": b.account,
            "party_type": b.party_type or None,
            "party": b.party or None,
            "cost_center": b.cost_center or None,
            "project": b.project or None,
            "account_currency": b.account_currency or default_currency,
            "debit": dr,
            "credit": cr,
            "debit_in_account_currency": dr,
            "credit_in_account_currency": cr,
            "debit_in_transaction_currency": dr,
            "credit_in_transaction_currency": cr,
            "voucher_type": DAGAAR_VOUCHER_TYPE,
            "voucher_no": voucher_no,
            "voucher_subtype": "Opening Entry",
            "against_voucher_type": None,
            "against_voucher": None,
            "company": company,
            "fiscal_year": fiscal_year,
            "is_opening": "Yes",
            "is_cancelled": 0,
            "is_advance": "No",
            "remarks": f"Auto-generated opening balance from archived "
                       f"fiscal year {fiscal_year}.",
            "_dagaar_archived": 1,
            "_dagaar_source_fiscal_year": fiscal_year,
        }

        # Keep only columns that actually exist on tabGL Entry
        row = {k: v for k, v in row.items() if k in available_cols}

        # Insert via raw SQL for speed (hundreds of rows max)
        col_list = ", ".join(f"`{k}`" for k in row.keys())
        placeholders = ", ".join(["%s"] * len(row))
        values = tuple(row.values())
        try:
            frappe.db.sql(
                f"INSERT INTO `tabGL Entry` ({col_list}) VALUES ({placeholders})",
                values,
            )
            inserted += 1
        except Exception:
            frappe.log_error(
                frappe.get_traceback(),
                f"Dagaar: opening inject failed for account {b.account}",
            )
            # keep going - one bad row shouldn't block the rest

    frappe.db.commit()
    return inserted


def _gl_entry_columns():
    rows = frappe.db.sql(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = 'tabGL Entry'",
    )
    return {r[0] for r in rows}


def count_opening_entries(fiscal_year, company):
    """How many synthetic opening rows currently exist for this year."""
    row = frappe.db.sql(
        """
        SELECT COUNT(*) FROM `tabGL Entry`
        WHERE IFNULL(`_dagaar_archived`, 0) = 1
          AND `_dagaar_source_fiscal_year` = %s
          AND company = %s
        """,
        (fiscal_year, company),
    )
    return int(row[0][0]) if row else 0


def reinject_all_opening_entries():
    """
    Walk every Archived fiscal year and rebuild its opening GL entries.
    Used as a one-time patch or a maintenance action.
    """
    years = frappe.get_all(
        "Archive Fiscal Year",
        filters={"status": "Archived"},
        fields=["fiscal_year", "company"],
    )
    total = 0
    for y in years:
        n = inject_opening_entries(y.fiscal_year, y.company)
        total += n
    return total
