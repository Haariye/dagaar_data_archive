"""
Patch: create default Archive Doctype Configs on first migrate.

Idempotent - safe to run multiple times. ensure_default_configs() checks
for existence before inserting.
"""

import frappe


def execute():
    if not frappe.db.exists("DocType", "Archive Doctype Config"):
        return
    try:
        from dagaar_data_archive.dagaar_data_archive.archiver.config import (
            ensure_default_configs,
        )
        ensure_default_configs()
    except Exception:
        frappe.log_error(frappe.get_traceback(),
                         "Dagaar Archive: patch create_default_configs failed")
