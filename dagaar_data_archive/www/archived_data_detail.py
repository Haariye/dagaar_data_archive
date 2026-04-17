"""Detail view for a single archived record."""

import frappe
from frappe import _

no_cache = 1


def get_context(context):
    frappe.only_for(["System Manager", "Accounts Manager", "Accounts User",
                     "Stock Manager", "Stock User"])
    from dagaar_data_archive.dagaar_data_archive.api.permissions import can
    if not can(frappe.session.user, "view"):
        frappe.throw(_("You do not have permission to view archived data."),
                     frappe.PermissionError)

    path_parts = (frappe.local.request.path or "").strip("/").split("/")
    # /archived-data/<slug>/<name>
    slug = path_parts[1] if len(path_parts) >= 2 else ""
    name = path_parts[2] if len(path_parts) >= 3 else ""

    from dagaar_data_archive.dagaar_data_archive.api.browse import (
        _slug_to_doctype, get_archived_record,
    )
    doctype = _slug_to_doctype(slug) if slug else None
    context.no_cache = 1
    context.show_sidebar = False
    context.doctype = doctype
    context.doctype_slug = slug
    context.record_name = name
    context.title = _("Archived") + " " + (doctype or "")

    context.record = {}
    context.children = {}
    if doctype and name:
        try:
            data = get_archived_record(doctype, name)
            context.record = data.get("record", {})
            context.children = data.get("children", {})
        except Exception as e:
            context.error = str(e)
    return context
