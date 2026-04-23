"""
Permission helpers. System Manager always has full access.
Custom rules via Archive Permission Rule allow finer control.
"""

import frappe


def _user_roles(user=None):
    user = user or frappe.session.user
    return set(frappe.get_roles(user))


def _rules_for_user(user, permission):
    """Return all enabled rules that grant the given permission to the user."""
    user = user or frappe.session.user
    if "System Manager" in _user_roles(user) or user == "Administrator":
        return [{"apply_to_all_companies": 1, "company": None}]

    if not frappe.db.exists("DocType", "Archive Permission Rule"):
        return []

    field = {
        "archive": "can_archive",
        "restore": "can_restore",
        "view": "can_view_archived",
        "delete": "can_delete_archived",
    }.get(permission)
    if not field:
        return []

    user_rules = frappe.get_all(
        "Archive Permission Rule",
        filters={"enabled": 1, "applies_to_type": "User", "user": user, field: 1},
        fields=["name", "company", "apply_to_all_companies"],
    )

    roles = list(_user_roles(user))
    role_rules = []
    if roles:
        role_rules = frappe.get_all(
            "Archive Permission Rule",
            filters={
                "enabled": 1,
                "applies_to_type": "Role",
                "role": ["in", roles],
                field: 1,
            },
            fields=["name", "company", "apply_to_all_companies"],
        )

    multi_rules = []
    candidates = frappe.get_all(
        "Archive Permission Rule",
        filters={"enabled": 1, "applies_to_type": "Multiple Users", field: 1},
        fields=["name", "company", "apply_to_all_companies"],
    )
    for r in candidates:
        has_user = frappe.db.exists(
            "Archive Permission User Item",
            {"parent": r.name, "user": user},
        )
        if has_user:
            multi_rules.append(r)

    return list(user_rules) + list(role_rules) + list(multi_rules)


def can(user, permission, company=None):
    """
    Return True if `user` is allowed `permission` in scope `company`.
    permission in: 'archive', 'restore', 'view', 'delete'.
    """
    user = user or frappe.session.user
    if user == "Administrator" or "System Manager" in _user_roles(user):
        return True
    rules = _rules_for_user(user, permission)
    for r in rules:
        if r.get("apply_to_all_companies"):
            return True
        if company and r.get("company") == company:
            return True
        if not company and r.get("company"):
            return True
    return False


def ensure_can(permission, company=None):
    """Throw if user cannot do this permission."""
    if not can(frappe.session.user, permission, company):
        frappe.throw(
            f"You do not have permission to {permission} archived data"
            + (f" for company {company}" if company else "") + ".",
            frappe.PermissionError,
        )


@frappe.whitelist()
def can_view_archived():
    """Whitelisted endpoint used by list-view JS to decide whether to show
    the 'Retrieve Archived Data' menu item."""
    return {"allowed": can(frappe.session.user, "view")}


@frappe.whitelist()
def can_archive():
    return {"allowed": can(frappe.session.user, "archive")}


@frappe.whitelist()
def can_restore():
    return {"allowed": can(frappe.session.user, "restore")}
