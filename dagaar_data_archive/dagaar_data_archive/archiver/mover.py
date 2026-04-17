"""
Batched movement of records from live tables to archive tables.
"""

import time
import frappe
from frappe.utils import now_datetime

from dagaar_data_archive.dagaar_data_archive.archiver.constants import (
    ARCHIVE_META_FY_COL,
    ARCHIVE_META_TS_COL,
    archive_table_name,
    live_table_name,
    DEFAULT_BATCH_SIZE,
)
from dagaar_data_archive.dagaar_data_archive.archiver.schema import (
    ensure_archive_table,
    get_common_columns,
)
from dagaar_data_archive.dagaar_data_archive.archiver.validator import (
    get_fiscal_year_dates,
)
from dagaar_data_archive.dagaar_data_archive.archiver.config import (
    get_enabled_doctype_configs,
)


def _get_batch_size():
    size = frappe.db.get_single_value("Data Archive Settings", "batch_size")
    try:
        size = int(size) if size else DEFAULT_BATCH_SIZE
    except Exception:
        size = DEFAULT_BATCH_SIZE
    return max(10, min(size, 50000))


def _build_where_and_params(cfg, start_date, end_date, company):
    """Return (where_sql, params_list) for selecting archivable rows."""
    dt = cfg["doctype_name"]
    date_field = cfg["date_field"]

    where_parts = [f"`{date_field}` BETWEEN %s AND %s"]
    params = [start_date, end_date]

    if cfg.get("is_submittable_doctype"):
        if cfg.get("archive_cancelled"):
            where_parts.append("docstatus IN (1, 2)")
        else:
            where_parts.append("docstatus = 1")

    if company and frappe.db.has_column(dt, "company"):
        where_parts.append("`company` = %s")
        params.append(company)

    additional = (cfg.get("additional_filters") or "").strip()
    if additional:
        where_parts.append("(" + additional + ")")

    return " AND ".join(where_parts), params


def archive_doctype(cfg, fiscal_year, company, job_log_doc):
    """
    Archive all rows matching cfg for this fiscal year + company.
    Returns (total_moved, list_of_batch_details).

    The approach, per doctype:
      1. Collect all `name` values matching the filter (once, into a Python list).
         For very large tables this can be huge; we chunk via LIMIT/OFFSET on
         a SELECT of names only.
      2. For each batch of N names:
           BEGIN TRANSACTION
             INSERT INTO archive SELECT * FROM live WHERE name IN (...)
                 with metadata cols set
             DELETE FROM live WHERE name IN (...)
             Also archive + delete child rows (parent IN batch)
           COMMIT
      3. If anything fails, the transaction rolls back - no half state.

    Why we don't use INSERT...SELECT in one shot for the whole year:
      * Long-running DDL/DML holds metadata locks that block OLTP traffic.
      * If it crashes mid-way, recovery is messy.
      * Batching keeps replication lag bounded.
    """
    dt = cfg["doctype_name"]
    start_date, end_date = get_fiscal_year_dates(fiscal_year)

    live = live_table_name(dt)
    # Make sure archive table exists with metadata cols baked in
    ensure_archive_table(dt)
    archive = archive_table_name(dt)

    # Common columns to copy
    common_cols = get_common_columns(live, archive)
    if "name" not in common_cols:
        frappe.throw(f"Doctype {dt} has no `name` column - cannot archive.")

    # Remove our metadata cols from the copy list (they'll be set from constants)
    copy_cols = [c for c in common_cols
                 if c not in (ARCHIVE_META_FY_COL, ARCHIVE_META_TS_COL)]
    col_list_sql = ", ".join(f"`{c}`" for c in copy_cols)

    where_sql, where_params = _build_where_and_params(cfg, start_date, end_date, company)

    # Total count first (for progress tracking)
    total = frappe.db.sql(
        f"SELECT COUNT(*) FROM `{live}` WHERE {where_sql}",
        tuple(where_params),
    )[0][0]
    total = int(total or 0)

    if total == 0:
        return 0, []

    batch_size = _get_batch_size()
    now = now_datetime()
    batch_details = []
    moved = 0
    batch_number = 0

    # Load child-table configuration
    child_tables = cfg.get("child_tables", [])

    # We process in batches. The trick: repeatedly select the top N names that
    # still match the filter, then move them. Because each batch deletes the
    # rows it moved, the "next batch" is always the same "top N" query.
    # This avoids OFFSET skew when we're mutating the table under ourselves.

    while True:
        # Select next batch of names
        names = frappe.db.sql(
            f"SELECT `name` FROM `{live}` WHERE {where_sql} "
            f"ORDER BY `name` LIMIT {int(batch_size)}",
            tuple(where_params),
        )
        names = [r[0] for r in names]
        if not names:
            break

        batch_number += 1
        batch_start = time.time()

        try:
            # Build placeholder list
            placeholders = ", ".join(["%s"] * len(names))

            # INSERT into archive table (parent)
            frappe.db.sql(
                f"INSERT INTO `{archive}` "
                f"({col_list_sql}, `{ARCHIVE_META_FY_COL}`, `{ARCHIVE_META_TS_COL}`) "
                f"SELECT {col_list_sql}, %s, %s "
                f"FROM `{live}` "
                f"WHERE `name` IN ({placeholders})",
                [fiscal_year, now] + names,
            )

            # For each child table, archive the rows whose `parent` is in this batch
            for child in child_tables:
                child_dt = child.get("child_doctype")
                if not child_dt:
                    continue
                if not frappe.db.table_exists(child_dt):
                    continue
                # Make sure child archive table exists
                ensure_archive_table(child_dt)

                child_live = live_table_name(child_dt)
                child_archive = archive_table_name(child_dt)

                child_common = get_common_columns(child_live, child_archive)
                if "parent" not in child_common or "name" not in child_common:
                    # Not a standard child table structure; skip defensively
                    continue
                child_copy_cols = [c for c in child_common
                                   if c not in (ARCHIVE_META_FY_COL, ARCHIVE_META_TS_COL)]
                child_col_sql = ", ".join(f"`{c}`" for c in child_copy_cols)

                # Insert child rows
                frappe.db.sql(
                    f"INSERT INTO `{child_archive}` "
                    f"({child_col_sql}, `{ARCHIVE_META_FY_COL}`, `{ARCHIVE_META_TS_COL}`) "
                    f"SELECT {child_col_sql}, %s, %s "
                    f"FROM `{child_live}` "
                    f"WHERE `parent` IN ({placeholders}) "
                    f"AND `parenttype` = %s",
                    [fiscal_year, now] + names + [dt],
                )
                # Delete child rows from live
                frappe.db.sql(
                    f"DELETE FROM `{child_live}` "
                    f"WHERE `parent` IN ({placeholders}) "
                    f"AND `parenttype` = %s",
                    names + [dt],
                )

            # DELETE from live table (parent)
            frappe.db.sql(
                f"DELETE FROM `{live}` WHERE `name` IN ({placeholders})",
                names,
            )

            frappe.db.commit()

            moved += len(names)
            duration = round(time.time() - batch_start, 3)
            batch_details.append({
                "doctype_name": dt,
                "batch_number": batch_number,
                "records_count": len(names),
                "status": "Success",
                "duration_seconds": duration,
                "message": f"Moved {len(names)} rows.",
            })

            # Update job log progress
            if job_log_doc:
                try:
                    job_log_doc.reload()
                    job_log_doc.processed_records = (job_log_doc.processed_records or 0) + len(names)
                    job_log_doc.current_doctype = dt
                    job_log_doc.save(ignore_permissions=True)
                    frappe.db.commit()
                except Exception:
                    # Progress update failures must not kill the job
                    pass

            # Publish realtime progress to UI
            try:
                frappe.publish_realtime(
                    "dagaar_archive_progress",
                    {
                        "doctype": dt,
                        "batch": batch_number,
                        "moved_this_batch": len(names),
                        "total_moved": moved,
                        "fiscal_year": fiscal_year,
                        "company": company,
                    },
                    user=frappe.session.user,
                )
            except Exception:
                pass

        except Exception as e:
            frappe.db.rollback()
            batch_details.append({
                "doctype_name": dt,
                "batch_number": batch_number,
                "records_count": len(names),
                "status": "Failed",
                "duration_seconds": round(time.time() - batch_start, 3),
                "message": str(e)[:500],
            })
            raise

    return moved, batch_details


def restore_doctype(cfg, fiscal_year, company, job_log_doc):
    """
    Reverse of archive_doctype: move rows from archive table back to live.
    Returns (total_restored, batch_details).
    """
    dt = cfg["doctype_name"]
    live = live_table_name(dt)
    archive = archive_table_name(dt)

    if not frappe.db.table_exists(archive.replace("tab", "", 1)) and not _table_exists(archive):
        return 0, []

    common_cols = get_common_columns(live, archive)
    if "name" not in common_cols:
        return 0, []
    copy_cols = [c for c in common_cols
                 if c not in (ARCHIVE_META_FY_COL, ARCHIVE_META_TS_COL)]
    col_list_sql = ", ".join(f"`{c}`" for c in copy_cols)

    # Build where on archive table
    where_parts = [f"`{ARCHIVE_META_FY_COL}` = %s"]
    params = [fiscal_year]
    if company and _archive_has_column(archive, "company"):
        where_parts.append("`company` = %s")
        params.append(company)
    where_sql = " AND ".join(where_parts)

    total = frappe.db.sql(
        f"SELECT COUNT(*) FROM `{archive}` WHERE {where_sql}",
        tuple(params),
    )[0][0]
    total = int(total or 0)
    if total == 0:
        return 0, []

    batch_size = _get_batch_size()
    batch_details = []
    restored = 0
    batch_number = 0

    child_tables = cfg.get("child_tables", [])

    while True:
        names = frappe.db.sql(
            f"SELECT `name` FROM `{archive}` WHERE {where_sql} "
            f"ORDER BY `name` LIMIT {int(batch_size)}",
            tuple(params),
        )
        names = [r[0] for r in names]
        if not names:
            break

        batch_number += 1
        batch_start = time.time()

        try:
            placeholders = ", ".join(["%s"] * len(names))

            # INSERT back into live - parent first
            frappe.db.sql(
                f"INSERT INTO `{live}` ({col_list_sql}) "
                f"SELECT {col_list_sql} FROM `{archive}` "
                f"WHERE `name` IN ({placeholders})",
                names,
            )

            # Restore child rows
            for child in child_tables:
                child_dt = child.get("child_doctype")
                if not child_dt:
                    continue
                child_live = live_table_name(child_dt)
                child_archive = archive_table_name(child_dt)
                if not _table_exists(child_archive):
                    continue
                child_common = get_common_columns(child_live, child_archive)
                if "parent" not in child_common:
                    continue
                child_copy_cols = [c for c in child_common
                                   if c not in (ARCHIVE_META_FY_COL, ARCHIVE_META_TS_COL)]
                child_col_sql = ", ".join(f"`{c}`" for c in child_copy_cols)

                frappe.db.sql(
                    f"INSERT INTO `{child_live}` ({child_col_sql}) "
                    f"SELECT {child_col_sql} FROM `{child_archive}` "
                    f"WHERE `parent` IN ({placeholders}) AND `parenttype` = %s",
                    names + [dt],
                )
                frappe.db.sql(
                    f"DELETE FROM `{child_archive}` "
                    f"WHERE `parent` IN ({placeholders}) AND `parenttype` = %s",
                    names + [dt],
                )

            # DELETE from archive parent
            frappe.db.sql(
                f"DELETE FROM `{archive}` WHERE `name` IN ({placeholders})",
                names,
            )
            frappe.db.commit()

            restored += len(names)
            batch_details.append({
                "doctype_name": dt,
                "batch_number": batch_number,
                "records_count": len(names),
                "status": "Success",
                "duration_seconds": round(time.time() - batch_start, 3),
                "message": f"Restored {len(names)} rows.",
            })

            if job_log_doc:
                try:
                    job_log_doc.reload()
                    job_log_doc.processed_records = (job_log_doc.processed_records or 0) + len(names)
                    job_log_doc.current_doctype = dt
                    job_log_doc.save(ignore_permissions=True)
                    frappe.db.commit()
                except Exception:
                    pass

            try:
                frappe.publish_realtime(
                    "dagaar_archive_progress",
                    {
                        "doctype": dt,
                        "batch": batch_number,
                        "moved_this_batch": len(names),
                        "total_moved": restored,
                        "fiscal_year": fiscal_year,
                        "company": company,
                        "operation": "restore",
                    },
                    user=frappe.session.user,
                )
            except Exception:
                pass

        except Exception as e:
            frappe.db.rollback()
            batch_details.append({
                "doctype_name": dt,
                "batch_number": batch_number,
                "records_count": len(names),
                "status": "Failed",
                "duration_seconds": round(time.time() - batch_start, 3),
                "message": str(e)[:500],
            })
            raise

    return restored, batch_details


def _table_exists(table):
    res = frappe.db.sql(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_name = %s",
        (table,),
    )
    return bool(res and res[0][0])


def _archive_has_column(table, col):
    res = frappe.db.sql(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = %s AND column_name = %s",
        (table, col),
    )
    return bool(res and res[0][0])
