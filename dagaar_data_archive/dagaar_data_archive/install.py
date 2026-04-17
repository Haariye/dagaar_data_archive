"""
Install / uninstall hooks.

CRITICAL: before_uninstall restores ALL archived fiscal years back to live
tables. The user gets a clear warning. This guarantees zero data loss on
uninstall.
"""

import frappe


def after_install():
    """
    Called once, after `bench install-app`.
    Bootstraps default doctype configurations and settings.
    """
    # Ensure singleton Data Archive Settings exists with sane defaults
    if not frappe.db.exists("DocType", "Data Archive Settings"):
        return
    settings = frappe.get_single("Data Archive Settings")
    if settings.batch_size is None:
        settings.batch_size = 500
    if settings.enable_archiving is None:
        settings.enable_archiving = 1
    settings.save(ignore_permissions=True)

    # Seed default Archive Doctype Configs
    try:
        from dagaar_data_archive.dagaar_data_archive.archiver.config import (
            ensure_default_configs,
        )
        ensure_default_configs()
    except Exception:
        frappe.log_error(frappe.get_traceback(),
                         "Dagaar Archive: after_install default configs failed")

    # Audit
    try:
        from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
        log_audit(action="App Installed",
                  details="dagaar_data_archive installed.")
    except Exception:
        pass

    frappe.db.commit()


def before_uninstall():
    """
    Restore every archived fiscal year BEFORE Frappe drops our doctypes.
    Without this, archive data becomes orphaned in the database.

    This is our 'zero data loss guarantee'.

    Flow:
      1. Find every Archive Fiscal Year with status=Archived
      2. For each, run restore so the data goes back to live tables
      3. Drop the archive tables (they're empty now)
      4. Log audit trail

    If ANY restore fails, we abort the uninstall so the user can investigate.
    """
    from dagaar_data_archive.dagaar_data_archive.archiver.engine import run_restore
    from dagaar_data_archive.dagaar_data_archive.archiver.schema import (
        drop_archive_table, archive_table_exists,
    )
    from dagaar_data_archive.dagaar_data_archive.archiver.config import (
        get_enabled_doctype_configs,
    )

    # Warn in console
    print("")
    print("=" * 78)
    print("  DAGAAR DATA ARCHIVE - UNINSTALL PROTECTION")
    print("  Restoring all archived fiscal years back to live tables...")
    print("  This guarantees zero data loss. Do not interrupt.")
    print("=" * 78)
    print("")

    if not frappe.db.exists("DocType", "Archive Fiscal Year"):
        return

    archived = frappe.get_all(
        "Archive Fiscal Year",
        filters={"status": "Archived"},
        fields=["name", "fiscal_year", "company"],
        order_by="archived_on asc",  # oldest first
    )

    if not archived:
        print("  No archived fiscal years found. Nothing to restore.")
    else:
        print(f"  Found {len(archived)} archived fiscal year(s) to restore.")

    failures = []
    for row in archived:
        print(f"  -> Restoring {row.fiscal_year} / {row.company}...")
        try:
            result = run_restore(row.name)
            if not result.get("success"):
                failures.append((row.name, result.get("error")))
                print(f"     FAILED: {result.get('error')}")
            else:
                print(f"     Done. {result.get('total_records', 0)} records restored.")
        except Exception as e:
            failures.append((row.name, str(e)))
            print(f"     FAILED: {e}")

    if failures:
        # Abort the uninstall. The user will see our exception and can fix it.
        msg = (
            "Dagaar Data Archive: cannot uninstall safely - some archived "
            "fiscal years failed to restore:\n"
            + "\n".join(f"  - {n}: {err}" for n, err in failures)
            + "\n\nFix these restores manually and try again."
        )
        print(msg)
        raise Exception(msg)

    # Drop all archive mirror tables
    try:
        configs = get_enabled_doctype_configs()
        dropped = 0
        for cfg in configs:
            dt = cfg["doctype_name"]
            if archive_table_exists(dt):
                drop_archive_table(dt)
                dropped += 1
            for child in (cfg.get("child_tables") or []):
                child_dt = child.get("child_doctype")
                if child_dt and archive_table_exists(child_dt):
                    drop_archive_table(child_dt)
                    dropped += 1
        print(f"  Dropped {dropped} archive mirror table(s).")
    except Exception as e:
        print(f"  Warning: failed to drop some archive tables: {e}")

    try:
        from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit
        log_audit(
            action="App Uninstalled",
            details=f"Uninstall restored {len(archived)} fiscal year(s).",
        )
    except Exception:
        pass

    print("  Uninstall protection complete. Safe to proceed.")
    print("=" * 78)
