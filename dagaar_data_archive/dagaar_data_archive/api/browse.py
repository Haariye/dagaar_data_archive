"""
Whitelisted endpoints used by the archived-data browser page.
"""

import frappe
from frappe.utils import cint

from dagaar_data_archive.dagaar_data_archive.archiver.schema import (
    archive_table_exists,
    archive_table_name,
    get_table_columns,
)
from dagaar_data_archive.dagaar_data_archive.archiver.constants import (
    ARCHIVE_META_FY_COL,
    ARCHIVE_META_TS_COL,
)
from dagaar_data_archive.dagaar_data_archive.api.permissions import ensure_can
from dagaar_data_archive.dagaar_data_archive.api.audit import log_audit


SAFE_FILTER_OPS = {"=", "!=", ">", ">=", "<", "<=", "like", "in"}


def _slug_to_doctype(slug):
    """Map url-slug (lowercase-with-dashes) to the actual DocType name."""
    if not slug:
        return None
    # Try exact match on DocType name (case-insensitive)
    cand = frappe.db.sql(
        "SELECT name FROM `tabDocType` WHERE LOWER(REPLACE(name,' ','-')) = %s LIMIT 1",
        (slug.lower(),),
    )
    if cand:
        return cand[0][0]
    # Title-case fallback
    return " ".join(w.capitalize() for w in slug.replace("-", " ").split())


def _list_view_fields(doctype):
    """Return a list of fieldnames useful for list view."""
    meta = frappe.get_meta(doctype)
    fields = ["name"]
    for df in meta.fields:
        if df.in_list_view or df.fieldname in ("posting_date", "transaction_date",
                                               "company", "status", "customer",
                                               "supplier", "account", "debit", "credit"):
            if df.fieldname not in fields:
                fields.append(df.fieldname)
    # Always include the archive metadata
    fields.append(ARCHIVE_META_FY_COL)
    return fields


@frappe.whitelist(allow_guest=False)
def list_archived(doctype, filters=None, start=0, page_length=20,
                  order_by="name desc", search=None):
    """
    List archived rows for `doctype`, with optional filters.
    Returns {columns, rows, total}.
    """
    ensure_can("view")

    # If doctype is a slug, resolve it
    if "-" in doctype or doctype.islower():
        resolved = _slug_to_doctype(doctype)
        if resolved:
            doctype = resolved

    if not archive_table_exists(doctype):
        return {"columns": [], "rows": [], "total": 0,
                "error": f"No archived data for {doctype}."}

    table = archive_table_name(doctype)
    physical_cols = set(get_table_columns(table))

    desired_fields = _list_view_fields(doctype)
    safe_fields = [f for f in desired_fields if f in physical_cols]
    if not safe_fields:
        safe_fields = ["name"]

    where_parts = ["1=1"]
    params = []

    # Parse filters (expected: list of [fieldname, op, value])
    if filters:
        if isinstance(filters, str):
            import json as _j
            try:
                filters = _j.loads(filters)
            except Exception:
                filters = []
        if isinstance(filters, dict):
            filters = [[k, "=", v] for k, v in filters.items()]
        for f in filters or []:
            if not isinstance(f, (list, tuple)) or len(f) < 3:
                continue
            fname, op, val = f[0], f[1], f[2]
            if fname not in physical_cols:
                continue
            if op.lower() not in SAFE_FILTER_OPS:
                continue
            if op.lower() == "in":
                if not isinstance(val, (list, tuple)):
                    val = [val]
                if not val:
                    continue
                placeholders = ", ".join(["%s"] * len(val))
                where_parts.append(f"`{fname}` IN ({placeholders})")
                params.extend(val)
            else:
                where_parts.append(f"`{fname}` {op} %s")
                params.append(val)

    # Free-text search across a few text-looking columns
    if search:
        text_cols = [c for c in ("name", "title", "customer", "supplier",
                                 "account", "party", "remarks")
                     if c in physical_cols]
        if text_cols:
            like = f"%{search}%"
            ors = " OR ".join([f"`{c}` LIKE %s" for c in text_cols])
            where_parts.append("(" + ors + ")")
            params.extend([like] * len(text_cols))

    where_sql = " AND ".join(where_parts)

    # Validate order_by
    ob_field, _, ob_dir = order_by.strip().partition(" ")
    if ob_field not in physical_cols:
        ob_field = "name"
    ob_dir = "desc" if ob_dir.strip().lower() == "desc" else "asc"

    start = max(0, cint(start))
    page_length = max(1, min(cint(page_length) or 20, 500))

    col_list = ", ".join(f"`{c}`" for c in safe_fields)
    rows = frappe.db.sql(
        f"SELECT {col_list} FROM `{table}` WHERE {where_sql} "
        f"ORDER BY `{ob_field}` {ob_dir} LIMIT %s OFFSET %s",
        tuple(params) + (page_length, start),
        as_dict=True,
    )
    total = frappe.db.sql(
        f"SELECT COUNT(*) FROM `{table}` WHERE {where_sql}",
        tuple(params),
    )[0][0]

    return {
        "columns": safe_fields,
        "rows": rows,
        "total": int(total or 0),
        "doctype": doctype,
        "start": start,
        "page_length": page_length,
    }


@frappe.whitelist()
def get_archived_record(doctype, name):
    """Return the full archived record and its child rows."""
    ensure_can("view")
    if "-" in doctype or doctype.islower():
        resolved = _slug_to_doctype(doctype)
        if resolved:
            doctype = resolved
    if not archive_table_exists(doctype):
        frappe.throw(f"No archive table for {doctype}.")

    table = archive_table_name(doctype)
    row = frappe.db.sql(
        f"SELECT * FROM `{table}` WHERE `name` = %s LIMIT 1",
        (name,),
        as_dict=True,
    )
    if not row:
        frappe.throw(f"Archived record '{name}' not found in {doctype}.")
    record = row[0]

    # Load child tables
    children = {}
    try:
        meta = frappe.get_meta(doctype)
        for df in meta.get_table_fields():
            child_dt = df.options
            if not child_dt:
                continue
            if not archive_table_exists(child_dt):
                continue
            child_table = archive_table_name(child_dt)
            rows = frappe.db.sql(
                f"SELECT * FROM `{child_table}` "
                f"WHERE `parent` = %s AND `parenttype` = %s "
                f"ORDER BY `idx`",
                (name, doctype),
                as_dict=True,
            )
            children[df.fieldname] = rows
    except Exception:
        pass

    log_audit(
        action="View Archived",
        affected_doctype=doctype,
        records_count=1,
        reference_doctype=doctype,
        reference_name=name,
    )

    return {"record": record, "children": children}


@frappe.whitelist()
def export_archived(doctype, filters=None, order_by="name desc", search=None,
                    file_type="CSV"):
    """Export archived data as CSV."""
    ensure_can("view")
    result = list_archived(doctype, filters=filters, start=0, page_length=50000,
                           order_by=order_by, search=search)
    rows = result.get("rows", [])
    columns = result.get("columns", [])

    import csv
    import io
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(columns)
    for r in rows:
        writer.writerow([r.get(c, "") for c in columns])
    csv_data = output.getvalue()

    log_audit(
        action="Export Archived",
        affected_doctype=doctype,
        records_count=len(rows),
    )

    frappe.local.response.filename = f"archived_{doctype.replace(' ','_')}.csv"
    frappe.local.response.filecontent = csv_data
    frappe.local.response.type = "download"
    return


@frappe.whitelist()
def get_print_html(doctype, name):
    """Return a printable HTML block for an archived record."""
    ensure_can("view")
    data = get_archived_record(doctype, name)
    record = data["record"]
    children = data["children"]

    # Build simple HTML (user can customise via custom print formats later)
    lines = [
        f"<h1>{frappe.utils.escape_html(doctype)}: "
        f"{frappe.utils.escape_html(str(record.get('name', '')))}</h1>",
        "<div><strong>ARCHIVED RECORD</strong> &mdash; Fiscal Year: "
        f"{frappe.utils.escape_html(str(record.get(ARCHIVE_META_FY_COL, '')))}"
        f" &mdash; Archived on: "
        f"{frappe.utils.escape_html(str(record.get(ARCHIVE_META_TS_COL, '')))}</div>",
        "<hr/>",
        "<table class='table table-bordered'><tbody>",
    ]
    for k, v in record.items():
        if k.startswith("_"):
            continue
        lines.append(
            f"<tr><th style='width:200px'>{frappe.utils.escape_html(str(k))}</th>"
            f"<td>{frappe.utils.escape_html(str(v)) if v is not None else ''}</td></tr>"
        )
    lines.append("</tbody></table>")

    for fieldname, rows in children.items():
        if not rows:
            continue
        lines.append(f"<h3>{frappe.utils.escape_html(str(fieldname))}</h3>")
        lines.append("<table class='table table-bordered'><thead><tr>")
        keys = [k for k in rows[0].keys() if not k.startswith("_")]
        for k in keys:
            lines.append(f"<th>{frappe.utils.escape_html(str(k))}</th>")
        lines.append("</tr></thead><tbody>")
        for r in rows:
            lines.append("<tr>")
            for k in keys:
                val = r.get(k)
                lines.append(f"<td>{frappe.utils.escape_html(str(val)) if val is not None else ''}</td>")
            lines.append("</tr>")
        lines.append("</tbody></table>")

    log_audit(
        action="Print Archived",
        affected_doctype=doctype,
        records_count=1,
        reference_doctype=doctype,
        reference_name=name,
    )

    return "".join(lines)
