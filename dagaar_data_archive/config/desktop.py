from frappe import _


def get_data():
    return [
        {
            "module_name": "Dagaar Data Archive",
            "category": "Modules",
            "label": _("Dagaar Data Archive"),
            "color": "#2E86AB",
            "icon": "octicon octicon-database",
            "type": "module",
            "description": "Long-term data archive - keeps ERPNext fast at scale.",
        }
    ]
