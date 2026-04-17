from . import __version__ as app_version

app_name = "dagaar_data_archive"
app_title = "Dagaar Data Archive"
app_publisher = "Dagaar Technology"
app_description = "Production-grade long-term data archive for ERPNext"
app_email = "info@dagaartech.com"
app_license = "MIT"
app_icon = "octicon octicon-database"
app_color = "#2E86AB"
app_version = app_version
app_url = "https://dagaartech.com"

# Includes in <head>
# ------------------
app_include_css = "/assets/dagaar_data_archive/css/dagaar_data_archive.css"
app_include_js = "/assets/dagaar_data_archive/js/dagaar_data_archive.js"

# List view customisations - "Retrieve Archived Data" menu entry
# --------------------------------------------------------------
doctype_list_js = {
    "GL Entry": "public/js/archive_listview.js",
    "Sales Invoice": "public/js/archive_listview.js",
    "Purchase Invoice": "public/js/archive_listview.js",
    "Payment Entry": "public/js/archive_listview.js",
    "Journal Entry": "public/js/archive_listview.js",
    "Stock Ledger Entry": "public/js/archive_listview.js",
    "Sales Order": "public/js/archive_listview.js",
    "Purchase Order": "public/js/archive_listview.js",
    "Delivery Note": "public/js/archive_listview.js",
    "Purchase Receipt": "public/js/archive_listview.js",
}

# Installation / Uninstallation
# ------------------------------
after_install = "dagaar_data_archive.dagaar_data_archive.install.after_install"
before_uninstall = "dagaar_data_archive.dagaar_data_archive.install.before_uninstall"

# Scheduler Events
# ----------------
scheduler_events = {
    "cron": {
        # Check for auto-archive once a day at 02:00
        "0 2 * * *": [
            "dagaar_data_archive.dagaar_data_archive.archiver.scheduler.run_auto_archive_check"
        ]
    }
}

# Override standard financial reports so archived balances flow in
# ----------------------------------------------------------------
override_whitelisted_methods = {
    "erpnext.accounts.report.balance_sheet.balance_sheet.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.balance_sheet_override.execute",
    "erpnext.accounts.report.profit_and_loss_statement.profit_and_loss_statement.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.profit_and_loss_override.execute",
    "erpnext.accounts.report.trial_balance.trial_balance.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.trial_balance_override.execute",
    "erpnext.accounts.report.general_ledger.general_ledger.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.general_ledger_override.execute",
}

# Jinja environment additions
# ----------------------------
jinja = {
    "methods": [
        "dagaar_data_archive.dagaar_data_archive.api.utils.get_archive_summary"
    ]
}

# Website routes for browsing archived data
# ------------------------------------------
website_route_rules = [
    {
        "from_route": "/archived-data/<doctype>",
        "to_route": "archived_data_browser"
    },
    {
        "from_route": "/archived-data/<doctype>/<name>",
        "to_route": "archived_data_detail"
    },
]

# Fixtures (optional defaults)
# ----------------------------
fixtures = []

# User data protection / audit
# ----------------------------
doc_events = {}
