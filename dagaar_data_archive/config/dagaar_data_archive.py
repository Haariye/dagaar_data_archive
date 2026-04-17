from frappe import _


def get_data():
    return [
        {
            "label": _("Control Panel"),
            "items": [
                {
                    "type": "doctype",
                    "name": "Data Archive Settings",
                    "label": _("Data Archive Settings"),
                    "description": _("Master control panel for archiving."),
                    "onboard": 1,
                }
            ],
        },
        {
            "label": _("Archives"),
            "items": [
                {
                    "type": "doctype",
                    "name": "Archive Fiscal Year",
                    "label": _("Archive Fiscal Year"),
                    "description": _("All fiscal years that have been archived."),
                },
                {
                    "type": "doctype",
                    "name": "Archive Account Balance",
                    "label": _("Archive Account Balance"),
                    "description": _("Closing balances per account per fiscal year."),
                },
            ],
        },
        {
            "label": _("Configuration"),
            "items": [
                {
                    "type": "doctype",
                    "name": "Archive Doctype Config",
                    "label": _("Archive Doctype Config"),
                    "description": _("Which doctypes to archive and how."),
                },
                {
                    "type": "doctype",
                    "name": "Archive Permission Rule",
                    "label": _("Archive Permission Rule"),
                    "description": _("Granular permissions."),
                },
            ],
        },
        {
            "label": _("Monitoring"),
            "items": [
                {
                    "type": "doctype",
                    "name": "Archive Job Log",
                    "label": _("Archive Job Log"),
                    "description": _("Every archive / restore operation."),
                },
                {
                    "type": "doctype",
                    "name": "Archive Audit Trail",
                    "label": _("Archive Audit Trail"),
                    "description": _("Every action logged."),
                },
            ],
        },
    ]
