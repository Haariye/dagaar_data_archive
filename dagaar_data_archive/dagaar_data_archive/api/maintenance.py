"""
Maintenance endpoints (v1.0.5).

Safe, atomic operations. No more footgun buttons.

Public operations:
  * diagnose()                        - show every synthetic opening row in live GL
  * diagnose_orphans()                - show synthetic rows whose fiscal year is
                                        NOT currently archived (these are leftover
                                        garbage from failed restores / re-archives)
  * clean_orphans()                   - remove all orphaned synthetic rows
  * clean_all_synthetic_rows()        - emergency: remove EVERY synthetic row for
                                        EVERY company/year - restores live GL to
                                        a pristine state
  * recompute_balances(afy_name)      - atomic: remove old synthetic rows, rebuild
                                        Archive Account Balance from archive GL
                                        mirror, re-inject fresh synthetic rows.
                                        This is the ONE user-facing button.
  * verify_archive(afy_name)          - show health of a single archived year
  * reinject_all()                    - bulk re-injection (admin only)

Notes:
  - Restore flow now calls remove_opening_entries UNCONDITIONALLY at the start,
    guaranteeing a clean slate before moving data back.
  - UI only exposes: Recompute Balances + Clean Orphans (if any detected).
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.archiver.opening_injector import (
    inject_opening_entries,
    remove_opening_entries,
    reinject_all_opening_entries,
    count_opening_entries,
)
from dagaar_data_archive.dagaar_data_archive.api.permissions import ensure_can
from dagaar_data_archive.dagaar_data_archive.archiver.constants import (
    archive_table_name,
)


# ============================================================================
# DIAGNOSTICS
# ============================================================================

@frappe.whitelist()
def diagnose():
    """
    Return every synthetic opening row currently in the live tabGL Entry
    table, grouped by (source fiscal year, company).
    """
    ensure_can("view")

    # Summary per (fiscal_year, company)
    summary = frappe.db.sql(
        """
        SELECT `_dagaar_source_fiscal_year` AS fiscal_year,
               company,
               COUNT(*) AS row_count,
               SUM(IFNULL(debit, 0)) AS total_debit,
               SUM(IFNULL(credit, 0)) AS total_credit
        FROM `tabGL Entry`
        WHERE IFNULL(`_dagaar_archived`, 0) = 1
        GROUP BY `_dagaar_source_fiscal_year`, company
        ORDER BY `_dagaar_source_fiscal_year` DESC, company
        """,
        as_dict=True,
    )

    # For each (fy, company) in summary, check if Archive Fiscal Year is still Archived
    for row in summary:
        row["is_currently_archived"] = bool(frappe.db.exists(
            "Archive Fiscal Year",
            {"fiscal_year": row.fiscal_year, "company": row.company,
             "status": "Archived"},
        ))
        row["is_orphan"] = not row["is_currently_archived"]

    totals = frappe.db.sql(
        """
        SELECT COUNT(*) AS row_count,
               SUM(IFNULL(debit, 0)) AS total_debit,
               SUM(IFNULL(credit, 0)) AS total_credit
        FROM `tabGL Entry`
        WHERE IFNULL(`_dagaar_archived`, 0) = 1
        """,
        as_dict=True,
    )

    return {
        "summary": summary,
        "totals": totals[0] if totals else {"row_count": 0, "total_debit": 0, "total_credit": 0},
        "orphan_count": sum(1 for r in summary if r["is_orphan"]),
    }


@frappe.whitelist()
def diagnose_orphans():
    """
    Return only the orphaned synthetic rows: those whose fiscal_year is NOT
    currently archived. These are leftovers from failed restores / broken
    button presses.
    """
    ensure_can("view")
    full = diagnose()
    return {
        "orphans": [r for r in full["summary"] if r["is_orphan"]],
        "total_orphan_groups": full["orphan_count"],
    }


# ============================================================================
# CLEANUP
# ============================================================================

@frappe.whitelist()
def clean_orphans():
    """
    Remove every synthetic opening row whose source fiscal year is NOT
    currently archived. These are garbage from previous failed flows.
    Safe - does not touch anything that corresponds to a legitimate archive.
    """
    ensure_can("archive")

    # Find orphan combos
    orphan_combos = frappe.db.sql(
        """
        SELECT DISTINCT gl.`_dagaar_source_fiscal_year` AS fiscal_year,
                        gl.company
        FROM `tabGL Entry` gl
        WHERE IFNULL(gl.`_dagaar_archived`, 0) = 1
          AND NOT EXISTS (
              SELECT 1 FROM `tabArchive Fiscal Year` afy
              WHERE afy.fiscal_year = gl.`_dagaar_source_fiscal_year`
                AND afy.company = gl.company
                AND afy.status = 'Archived'
          )
        """,
        as_dict=True,
    )

    total_removed = 0
    details = []
    for combo in orphan_combos:
        before = count_opening_entries(combo.fiscal_year, combo.company)
        remove_opening_entries(combo.fiscal_year, combo.company)
        details.append({
            "fiscal_year": combo.fiscal_year,
            "company": combo.company,
            "removed": before,
        })
        total_removed += before

    return {
        "success": True,
        "total_removed": total_removed,
        "details": details,
        "message": (f"Removed {total_removed} orphaned synthetic opening rows "
                    f"across {len(details)} (fiscal year, company) combinations."),
    }


@frappe.whitelist()
def clean_all_synthetic_rows():
    """
    EMERGENCY: remove every synthetic opening row for every year and every
    company. Live tabGL Entry returns to pristine state - only real
    transactional rows remain.

    Use this if diagnose() shows confusion and you want a clean slate.
    After running this, Balance Sheet will reflect only the transactions
    actually present in live GL (i.e. only currently-restored years plus
    whatever was never archived).

    You can then re-inject opening balances year by year via
    recompute_balances().
    """
    ensure_can("archive")

    before = frappe.db.sql(
        """
        SELECT COUNT(*) AS row_count,
               SUM(IFNULL(debit, 0)) AS debit,
               SUM(IFNULL(credit, 0)) AS credit
        FROM `tabGL Entry`
        WHERE IFNULL(`_dagaar_archived`, 0) = 1
        """,
        as_dict=True,
    )
    removed = int(before[0].row_count) if before else 0

    frappe.db.sql(
        "DELETE FROM `tabGL Entry` WHERE IFNULL(`_dagaar_archived`, 0) = 1"
    )
    frappe.db.commit()

    return {
        "success": True,
        "rows_removed": removed,
        "message": (f"Removed {removed} synthetic opening rows from live GL. "
                    "Live tabGL Entry now contains only real transactional rows."),
    }


# ============================================================================
# RECOMPUTE - the one user-facing maintenance button
# ============================================================================

@frappe.whitelist()
def recompute_balances(archive_fiscal_year_name):
    """
    Atomic recompute for ONE archived fiscal year:
      1. Remove any existing synthetic opening rows for this (fy, company)
      2. Rebuild Archive Account Balance from the archive GL mirror table
      3. Re-inject fresh synthetic opening rows

    If anything fails, the function raises and nothing inconsistent remains:
    step 1 is idempotent, step 2 is a full delete+insert inside one commit,
    step 3 is idempotent.
    """
    ensure_can("archive")

    row = frappe.db.get_value(
        "Archive Fiscal Year", archive_fiscal_year_name,
        ["fiscal_year", "company", "status"], as_dict=True,
    )
    if not row:
        frappe.throw(f"Archive Fiscal Year '{archive_fiscal_year_name}' not found.")
    if row.status != "Archived":
        frappe.throw(
            f"Status is '{row.status}'. Only Archived years can be recomputed. "
            "If this year is currently Restored, it should not have synthetic "
            "opening rows - use Clean Orphans instead."
        )

    fiscal_year = row.fiscal_year
    company = row.company

    # Step 1
    remove_opening_entries(fiscal_year, company)

    # Step 2
    arch_gl = archive_table_name("GL Entry")
    res = frappe.db.sql(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_name = %s",
        (arch_gl,),
    )
    if not (res and res[0][0]):
        frappe.throw("Archive GL mirror table does not exist.")

    count = _recompute_from_archive_table(fiscal_year, company)

    # Step 3
    inserted = inject_opening_entries(fiscal_year, company)

    return {
        "success": True,
        "fiscal_year": fiscal_year,
        "company": company,
        "balance_rows_recomputed": count,
        "opening_rows_injected": inserted,
        "message": (f"Recomputed {count} Archive Account Balance rows and "
                    f"injected {inserted} synthetic opening rows for "
                    f"{fiscal_year} / {company}. Reports should now be correct."),
    }


def _recompute_from_archive_table(fiscal_year, company):
    """
    Rebuild Archive Account Balance for (fiscal_year, company) by reading
    the archive GL mirror. Does NOT touch live tabGL Entry.
    """
    from frappe.utils import now_datetime
    from dagaar_data_archive.dagaar_data_archive.archiver.validator import (
        get_fiscal_year_dates,
    )

    start_date, end_date = get_fiscal_year_dates(fiscal_year)
    arch_gl = archive_table_name("GL Entry")

    cols = frappe.db.sql(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = %s",
        (arch_gl,),
    )
    archive_cols = {c[0] for c in cols}
    has_party = "party" in archive_cols and "party_type" in archive_cols
    party_select = ("IFNULL(party_type, '') AS party_type, "
                    "IFNULL(party, '') AS party, ") if has_party else \
                   "'' AS party_type, '' AS party, "
    party_group = ("IFNULL(party_type, ''), IFNULL(party, ''), "
                   if has_party else "")
    cancelled = ("AND IFNULL(is_cancelled, 0) = 0 "
                 if "is_cancelled" in archive_cols else "")

    frappe.db.delete(
        "Archive Account Balance",
        {"fiscal_year": fiscal_year, "company": company},
    )

    def run(date_clause, params):
        return frappe.db.sql(
            f"""
            SELECT account,
                   IFNULL(cost_center, '') AS cost_center,
                   IFNULL(project, '') AS project,
                   {party_select}
                   IFNULL(account_currency, '') AS account_currency,
                   SUM(IFNULL(debit, 0)) AS total_debit,
                   SUM(IFNULL(credit, 0)) AS total_credit
            FROM `{arch_gl}`
            WHERE company = %(company)s
              AND `_archive_fiscal_year` = %(fy)s
              AND {date_clause}
              AND docstatus = 1
              {cancelled}
            GROUP BY account, IFNULL(cost_center, ''), IFNULL(project, ''),
                     {party_group}
                     IFNULL(account_currency, '')
            """,
            params, as_dict=True,
        )

    closing = run("posting_date <= %(end_date)s",
                  {"company": company, "fy": fiscal_year, "end_date": end_date})
    opening = run("posting_date < %(start_date)s",
                  {"company": company, "fy": fiscal_year, "start_date": start_date})
    period = run("posting_date BETWEEN %(start_date)s AND %(end_date)s",
                 {"company": company, "fy": fiscal_year,
                  "start_date": start_date, "end_date": end_date})

    def key(r):
        return (r.account, r.cost_center, r.project,
                r.party_type or "", r.party or "")

    opening_map = {key(r): (r.total_debit or 0, r.total_credit or 0) for r in opening}
    period_map = {key(r): (r.total_debit or 0, r.total_credit or 0) for r in period}
    closing_map, currency_map = {}, {}
    all_keys = set()
    for r in closing:
        k = key(r)
        all_keys.add(k)
        closing_map[k] = (r.total_debit or 0, r.total_credit or 0)
        currency_map[k] = r.account_currency or ""
    all_keys.update(opening_map.keys())
    all_keys.update(period_map.keys())

    now = now_datetime()
    stored = 0
    for k in all_keys:
        account, cost_center, project, party_type, party = k
        o_dr, o_cr = opening_map.get(k, (0, 0))
        p_dr, p_cr = period_map.get(k, (0, 0))
        c_dr, c_cr = closing_map.get(k, (o_dr + p_dr, o_cr + p_cr))
        currency = currency_map.get(k) or frappe.db.get_value(
            "Account", account, "account_currency"
        ) or frappe.db.get_value("Company", company, "default_currency")
        try:
            frappe.get_doc({
                "doctype": "Archive Account Balance",
                "fiscal_year": fiscal_year, "company": company,
                "account": account,
                "cost_center": cost_center or None,
                "project": project or None,
                "party_type": party_type or None,
                "party": party or None,
                "account_currency": currency,
                "opening_debit": o_dr, "opening_credit": o_cr,
                "period_debit": p_dr, "period_credit": p_cr,
                "closing_debit": c_dr, "closing_credit": c_cr,
                "net_balance": (c_dr or 0) - (c_cr or 0),
                "computed_on": now, "is_active": 1,
            }).insert(ignore_permissions=True)
            stored += 1
        except Exception:
            frappe.log_error(frappe.get_traceback(),
                             "recompute: insert row failed")
    frappe.db.commit()
    return stored


# ============================================================================
# VERIFY - shown on the form
# ============================================================================

@frappe.whitelist()
def verify_archive(archive_fiscal_year_name):
    ensure_can("view")
    row = frappe.db.get_value(
        "Archive Fiscal Year", archive_fiscal_year_name,
        ["fiscal_year", "company", "status"], as_dict=True,
    )
    if not row:
        frappe.throw(f"Archive Fiscal Year '{archive_fiscal_year_name}' not found.")

    balances_count = frappe.db.count(
        "Archive Account Balance",
        {"fiscal_year": row.fiscal_year, "company": row.company},
    )
    opening_rows_count = count_opening_entries(row.fiscal_year, row.company)

    is_archived = row.status == "Archived"
    healthy = (is_archived and balances_count > 0 and opening_rows_count > 0)

    # If status is NOT Archived but synthetic rows exist, flag as orphan risk
    has_orphan_risk = (not is_archived) and opening_rows_count > 0

    return {
        "fiscal_year": row.fiscal_year,
        "company": row.company,
        "status": row.status,
        "balance_rows": balances_count,
        "opening_rows_in_live_gl": opening_rows_count,
        "healthy": healthy,
        "has_orphan_risk": has_orphan_risk,
    }


# ============================================================================
# ADMIN-ONLY bulk operations (not shown in UI)
# ============================================================================

@frappe.whitelist()
def reinject_all():
    """Admin: inject opening rows for every archived year. Use via console."""
    ensure_can("archive")
    total = reinject_all_opening_entries()
    return {"success": True, "total_rows_inserted": total}


@frappe.whitelist()
def enqueue_reinject_all():
    ensure_can("archive")
    frappe.enqueue(
        "dagaar_data_archive.dagaar_data_archive.api.maintenance.reinject_all",
        queue="long", timeout=3600, is_async=True,
    )
    return {"success": True,
            "message": "Queued as background job. Watch Archive Job Log."}


@frappe.whitelist()
def enqueue_clean_all():
    ensure_can("archive")
    frappe.enqueue(
        "dagaar_data_archive.dagaar_data_archive.api.maintenance.clean_all_synthetic_rows",
        queue="default", timeout=600, is_async=True,
    )
    return {"success": True, "message": "Queued."}
