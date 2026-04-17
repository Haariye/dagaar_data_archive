"""
Helpers for reading Archive Doctype Config entries.
"""

import frappe

from dagaar_data_archive.dagaar_data_archive.archiver.constants import (
    DEFAULT_ARCHIVABLE_DOCTYPES,
)


def get_enabled_doctype_configs():
    """
    Return a list of enabled Archive Doctype Config rows as dicts,
    sorted by archive_order ASC.

    Each dict has keys:
        doctype_name, date_field, archive_order, is_submittable_doctype,
        archive_cancelled, additional_filters, child_tables (list of dict)
    """
    if not frappe.db.exists("DocType", "Archive Doctype Config"):
        return []

    rows = frappe.get_all(
        "Archive Doctype Config",
        filters={"enabled": 1},
        fields=[
            "name",
            "doctype_name",
            "date_field",
            "archive_order",
            "is_submittable_doctype",
            "archive_cancelled",
            "additional_filters",
        ],
        order_by="archive_order asc",
    )
    result = []
    for r in rows:
        children = frappe.get_all(
            "Archive Doctype List Item",
            filters={"parent": r.name, "enabled": 1},
            fields=["child_doctype", "parent_fieldname"],
        )
        # If no child tables configured, auto-detect from DocType meta
        if not children:
            children = _auto_detect_children(r.doctype_name)
        result.append({
            "doctype_name": r.doctype_name,
            "date_field": r.date_field,
            "archive_order": r.archive_order or 100,
            "is_submittable_doctype": bool(r.is_submittable_doctype),
            "archive_cancelled": bool(r.archive_cancelled),
            "additional_filters": r.additional_filters or "",
            "child_tables": [
                {"child_doctype": c["child_doctype"],
                 "parent_fieldname": c.get("parent_fieldname")}
                for c in children
            ],
        })
    return result


def _auto_detect_children(doctype):
    """Return list of child doctypes from the DocType meta."""
    try:
        meta = frappe.get_meta(doctype)
        return [
            {"child_doctype": f.options, "parent_fieldname": f.fieldname}
            for f in meta.get_table_fields() if f.options
        ]
    except Exception:
        return []


def ensure_default_configs():
    """
    Called from after_install. Creates Archive Doctype Config entries
    for the default archivable doctypes if they don't already exist.
    """
    for cfg in DEFAULT_ARCHIVABLE_DOCTYPES:
        if frappe.db.exists("Archive Doctype Config", cfg["name"]):
            continue
        # Only create if the doctype actually exists on this site
        if not frappe.db.exists("DocType", cfg["name"]):
            continue
        doc = frappe.get_doc({
            "doctype": "Archive Doctype Config",
            "doctype_name": cfg["name"],
            "date_field": cfg["date_field"],
            "archive_order": cfg["order"],
            "is_submittable_doctype": 1,
            "archive_cancelled": 0,
            "enabled": 1,
            "description": cfg.get("desc", ""),
        })
        # autodetect children
        try:
            doc.autofill_child_tables()
        except Exception:
            pass
        doc.insert(ignore_permissions=True)
    frappe.db.commit()
