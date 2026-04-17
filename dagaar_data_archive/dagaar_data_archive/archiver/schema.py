"""
Schema management: create archive mirror tables with _archive_fiscal_year and
_archived_on columns included FROM THE START.

We never ALTER TABLE an archive table to add metadata columns - that fails on
large tables on many MariaDB servers. Instead, when we create the mirror table
we bake those columns in.
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.archiver.constants import (
    ARCHIVE_META_FY_COL,
    ARCHIVE_META_TS_COL,
    archive_table_name,
    live_table_name,
)


def archive_table_exists(doctype):
    """Return True if the archive mirror table exists in the DB."""
    table = archive_table_name(doctype)
    res = frappe.db.sql(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_name = %s",
        (table,),
    )
    return bool(res and res[0][0])


def ensure_archive_table(doctype):
    """
    Ensure the archive mirror table exists with matching schema.
    If it doesn't exist, create it by cloning the live table's structure
    and adding the two archive metadata columns.

    Safe to call repeatedly - idempotent.
    """
    if archive_table_exists(doctype):
        return False  # already exists

    live = live_table_name(doctype)
    archive = archive_table_name(doctype)

    # Confirm live table exists (some doctypes may not have physical tables, e.g. virtual)
    live_exists = frappe.db.sql(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_name = %s",
        (live,),
    )
    if not (live_exists and live_exists[0][0]):
        frappe.log_error(
            f"Dagaar Archive: live table `{live}` does not exist for doctype `{doctype}`. "
            "Skipping archive table creation.",
            "Dagaar Archive: missing live table",
        )
        return False

    # Create empty clone (structure only, no rows, no foreign keys)
    # Using LIKE copies columns, indexes, primary keys - but not FKs.
    # This is what we want: no FK constraints to live data.
    frappe.db.sql_ddl(f"CREATE TABLE `{archive}` LIKE `{live}`")

    # Add the two metadata columns. CRITICAL: these names must be hardcoded
    # forever. We add them at table-creation time, which is fast on an empty
    # table.
    frappe.db.sql_ddl(
        f"ALTER TABLE `{archive}` "
        f"ADD COLUMN `{ARCHIVE_META_FY_COL}` VARCHAR(140) NOT NULL DEFAULT '', "
        f"ADD COLUMN `{ARCHIVE_META_TS_COL}` DATETIME NULL DEFAULT NULL, "
        f"ADD INDEX `idx_arch_fy_{abs(hash(doctype)) % 1000000}` (`{ARCHIVE_META_FY_COL}`)"
    )

    # Strip AUTO_INCREMENT from 'name' col if it existed (we want to preserve names)
    # For most Frappe tables, `name` is VARCHAR primary key, so nothing to do.
    # But strip any UNIQUE constraint problems - we want to be able to have the
    # same name archived for multiple fiscal years... actually NO. Archived data
    # is moved, not copied. The name is unique across live + archive too, because
    # a given record is only in one place at a time.

    frappe.db.commit()
    return True


def drop_archive_table(doctype):
    """Drop the archive mirror table. Used by uninstall after restore."""
    if not archive_table_exists(doctype):
        return False
    archive = archive_table_name(doctype)
    frappe.db.sql_ddl(f"DROP TABLE `{archive}`")
    frappe.db.commit()
    return True


def get_table_columns(table_name):
    """Return list of column names for a physical table."""
    cols = frappe.db.sql(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = %s "
        "ORDER BY ordinal_position",
        (table_name,),
        as_dict=False,
    )
    return [c[0] for c in cols]


def get_common_columns(live_table, archive_table):
    """Return columns that exist in both tables - used for safe INSERT SELECT."""
    live_cols = set(get_table_columns(live_table))
    archive_cols = set(get_table_columns(archive_table))
    common = live_cols & archive_cols
    # Preserve live order for stability
    ordered = [c for c in get_table_columns(live_table) if c in common]
    return ordered
