"""
One-time patch (v1.0.2).

Recompute Archive Account Balance with party_type / party dimension for
every existing archived fiscal year.

Why we recompute rather than backfill: the original GL rows are already
in the archive tables. To populate per-party balances we re-aggregate from
the archive tables (read-only) - NOT from the live `tabGL Entry`.

This patch reads from the archive GL table directly using the column
names `_archive_fiscal_year` and preserves all existing fiscal years'
balances, just with party dimension populated.
"""

import frappe
from frappe.utils import now_datetime


def execute():
    # Skip if the doctype or tables don't exist yet (fresh install)
    if not frappe.db.exists("DocType", "Archive Account Balance"):
        return

    # Ensure new columns exist on the Archive Account Balance table.
    # Frappe's migrate creates them from JSON automatically; this is
    # belt-and-suspenders for sites that haven't fully migrated yet.
    col_exists = frappe.db.sql(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema = DATABASE() "
        "AND table_name = 'tabArchive Account Balance' "
        "AND column_name = 'party'",
    )
    if not (col_exists and col_exists[0][0]):
        try:
            frappe.db.sql_ddl(
                "ALTER TABLE `tabArchive Account Balance` "
                "ADD COLUMN `party_type` VARCHAR(140) NULL DEFAULT NULL, "
                "ADD COLUMN `party` VARCHAR(140) NULL DEFAULT NULL"
            )
            frappe.db.commit()
        except Exception:
            frappe.log_error(frappe.get_traceback(),
                             "Dagaar v1.0.2 patch: column add failed")
            return

    # Get archive GL table name (hardcoded column names per spec)
    arch_gl = "tabZZZArchive_GL_Entry"
    arch_gl_exists = frappe.db.sql(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_name = %s",
        (arch_gl,),
    )
    if not (arch_gl_exists and arch_gl_exists[0][0]):
        # No archived GL data yet - nothing to recompute.
        return

    # Check archive GL table has party columns
    party_cols = frappe.db.sql(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = %s AND column_name IN ('party','party_type')",
        (arch_gl,),
    )
    has_party = bool(party_cols and party_cols[0][0] >= 2)
    if not has_party:
        # Old GL Entry didn't have party columns - nothing further to do.
        return

    # For each archived fiscal year, recompute balances from the archive GL table
    archived_years = frappe.get_all(
        "Archive Fiscal Year",
        filters={"status": "Archived"},
        fields=["name", "fiscal_year", "company"],
    )

    for row in archived_years:
        fy = row.fiscal_year
        company = row.company

        year_dates = frappe.db.get_value(
            "Fiscal Year", fy, ["year_start_date", "year_end_date"], as_dict=True,
        )
        if not year_dates:
            continue
        start_date = year_dates.year_start_date
        end_date = year_dates.year_end_date

        # Remove old (party-less) rows
        frappe.db.delete(
            "Archive Account Balance",
            {"fiscal_year": fy, "company": company},
        )

        # Recompute from archive GL table
        try:
            closing = frappe.db.sql(
                f"""
                SELECT
                    account,
                    IFNULL(cost_center, '') AS cost_center,
                    IFNULL(project, '') AS project,
                    IFNULL(party_type, '') AS party_type,
                    IFNULL(party, '') AS party,
                    IFNULL(account_currency, '') AS account_currency,
                    SUM(IFNULL(debit, 0)) AS total_debit,
                    SUM(IFNULL(credit, 0)) AS total_credit
                FROM `{arch_gl}`
                WHERE company = %s AND posting_date <= %s
                  AND `_archive_fiscal_year` = %s AND docstatus = 1
                GROUP BY account, IFNULL(cost_center, ''), IFNULL(project, ''),
                         IFNULL(party_type, ''), IFNULL(party, ''),
                         IFNULL(account_currency, '')
                """,
                (company, end_date, fy), as_dict=True,
            )
            opening = frappe.db.sql(
                f"""
                SELECT account, IFNULL(cost_center, '') AS cc,
                       IFNULL(project, '') AS pr,
                       IFNULL(party_type, '') AS pt, IFNULL(party, '') AS p,
                       SUM(IFNULL(debit, 0)) AS d, SUM(IFNULL(credit, 0)) AS c
                FROM `{arch_gl}`
                WHERE company = %s AND posting_date < %s
                  AND `_archive_fiscal_year` = %s AND docstatus = 1
                GROUP BY account, cc, pr, pt, p
                """,
                (company, start_date, fy), as_dict=True,
            )
            period = frappe.db.sql(
                f"""
                SELECT account, IFNULL(cost_center, '') AS cc,
                       IFNULL(project, '') AS pr,
                       IFNULL(party_type, '') AS pt, IFNULL(party, '') AS p,
                       SUM(IFNULL(debit, 0)) AS d, SUM(IFNULL(credit, 0)) AS c
                FROM `{arch_gl}`
                WHERE company = %s AND posting_date BETWEEN %s AND %s
                  AND `_archive_fiscal_year` = %s AND docstatus = 1
                GROUP BY account, cc, pr, pt, p
                """,
                (company, start_date, end_date, fy), as_dict=True,
            )
        except Exception as e:
            frappe.log_error(frappe.get_traceback(),
                             f"Dagaar v1.0.2 patch: recompute failed for {fy}/{company}")
            continue

        def k_(r):
            return (r.account, r.cost_center if hasattr(r, 'cost_center') else r.cc,
                    r.project if hasattr(r, 'project') else r.pr,
                    r.party_type if hasattr(r, 'party_type') else r.pt,
                    r.party if hasattr(r, 'party') else r.p)

        opening_map = {k_(r): (r.d or 0, r.c or 0) for r in opening}
        period_map = {k_(r): (r.d or 0, r.c or 0) for r in period}
        closing_map = {}
        currency_map = {}
        all_keys = set()
        for r in closing:
            key = (r.account, r.cost_center, r.project, r.party_type, r.party)
            all_keys.add(key)
            closing_map[key] = (r.total_debit or 0, r.total_credit or 0)
            currency_map[key] = r.account_currency or ""
        all_keys.update(opening_map.keys())
        all_keys.update(period_map.keys())

        now = now_datetime()
        for key in all_keys:
            account, cost_center, project, party_type, party = key
            o_dr, o_cr = opening_map.get(key, (0, 0))
            p_dr, p_cr = period_map.get(key, (0, 0))
            c_dr, c_cr = closing_map.get(key, (o_dr + p_dr, o_cr + p_cr))
            currency = currency_map.get(key)

            try:
                doc = frappe.get_doc({
                    "doctype": "Archive Account Balance",
                    "fiscal_year": fy,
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
            except Exception:
                frappe.log_error(frappe.get_traceback(),
                                 "Dagaar v1.0.2 patch: insert row failed")
                continue

        frappe.db.commit()
        print(f"  Recomputed balances with party dimension for {fy} / {company}")
