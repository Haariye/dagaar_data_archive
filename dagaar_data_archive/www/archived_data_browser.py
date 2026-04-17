"""
Controller for /archived-data/<doctype>
Full-page browser for archived records.
"""

import frappe
from frappe import _


no_cache = 1


def get_context(context):
    # The route is /archived-data/<doctype> - Frappe's website router passes
    # the `doctype` path segment via frappe.form_dict or via frappe.local.form_dict
    frappe.only_for(["System Manager", "Accounts Manager", "Accounts User",
                     "Stock Manager", "Stock User"])

    # Permission check
    from dagaar_data_archive.dagaar_data_archive.api.permissions import can
    if not can(frappe.session.user, "view"):
        frappe.throw(_("You do not have permission to view archived data."),
                     frappe.PermissionError)

    path_parts = (frappe.local.request.path or "").strip("/").split("/")
    # Expected: ['archived-data', '<doctype-slug>']
    slug = path_parts[1] if len(path_parts) >= 2 else ""

    from dagaar_data_archive.dagaar_data_archive.api.browse import _slug_to_doctype
    doctype = _slug_to_doctype(slug) if slug else None

    context.no_cache = 1
    context.show_sidebar = False
    context.doctype = doctype
    context.doctype_slug = slug
    context.title = _("Archived {0}").format(doctype or "Data")
    context.archived_fiscal_years = []
    context.available_filters = []

    if doctype:
        try:
            from dagaar_data_archive.dagaar_data_archive.api.utils import (
                get_archived_fiscal_years_for_doctype,
            )
            context.archived_fiscal_years = get_archived_fiscal_years_for_doctype(doctype)
        except Exception:
            context.archived_fiscal_years = []

        # Build available filters from meta
        try:
            meta = frappe.get_meta(doctype)
            flist = []
            for df in meta.fields:
                if df.fieldtype in ("Link", "Select", "Date", "Data", "Check"):
                    if df.in_standard_filter or df.in_list_view:
                        flist.append({
                            "fieldname": df.fieldname,
                            "label": df.label or df.fieldname,
                            "fieldtype": df.fieldtype,
                            "options": df.options or "",
                        })
            context.available_filters = flist
        except Exception:
            context.available_filters = []

    return context
