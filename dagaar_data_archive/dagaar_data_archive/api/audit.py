"""
Audit-trail writer. Used by every action-producing module.
"""

import frappe
from frappe.utils import now_datetime


def log_audit(action, fiscal_year=None, company=None, affected_doctype=None,
              records_count=0, reference_doctype=None, reference_name=None,
              details=None):
    """
    Insert an Archive Audit Trail record. All failures are swallowed so
    auditing never blocks real work.
    """
    try:
        ip = None
        ua = None
        try:
            if frappe.local.request_ip:
                ip = frappe.local.request_ip
        except Exception:
            pass
        try:
            if frappe.request and frappe.request.headers:
                ua = (frappe.request.headers.get("User-Agent") or "")[:500]
        except Exception:
            pass

        doc = frappe.get_doc({
            "doctype": "Archive Audit Trail",
            "action": action,
            "action_by": frappe.session.user,
            "action_time": now_datetime(),
            "fiscal_year": fiscal_year,
            "company": company,
            "affected_doctype": affected_doctype,
            "records_count": records_count or 0,
            "ip_address": ip,
            "user_agent": ua,
            "details": details,
            "reference_doctype": reference_doctype,
            "reference_name": reference_name,
        })
        doc.insert(ignore_permissions=True)
        frappe.db.commit()
    except Exception:
        try:
            frappe.log_error(frappe.get_traceback(), "Dagaar Archive: audit log failure")
        except Exception:
            pass
