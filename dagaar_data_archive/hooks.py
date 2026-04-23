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

app_include_css = "/assets/dagaar_data_archive/css/dagaar_data_archive.css"
app_include_js = "/assets/dagaar_data_archive/js/dagaar_data_archive.js"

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

after_install = "dagaar_data_archive.dagaar_data_archive.install.after_install"
before_uninstall = "dagaar_data_archive.dagaar_data_archive.install.before_uninstall"

scheduler_events = {
    "cron": {
        "0 2 * * *": [
            "dagaar_data_archive.dagaar_data_archive.archiver.scheduler.run_auto_archive_check"
        ]
    }
}

# Financial report overrides - preserve correct numbers for archived years
override_whitelisted_methods = {
    # Core 4
    "erpnext.accounts.report.balance_sheet.balance_sheet.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.balance_sheet_override.execute",
    "erpnext.accounts.report.profit_and_loss_statement.profit_and_loss_statement.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.profit_and_loss_override.execute",
    "erpnext.accounts.report.trial_balance.trial_balance.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.trial_balance_override.execute",
    "erpnext.accounts.report.general_ledger.general_ledger.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.general_ledger_override.execute",

    # AR / AP and summaries - party-level carry-forward
    "erpnext.accounts.report.accounts_receivable.accounts_receivable.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.accounts_receivable_override.execute_ar",
    "erpnext.accounts.report.accounts_receivable_summary.accounts_receivable_summary.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.accounts_receivable_override.execute_ar_summary",
    "erpnext.accounts.report.accounts_payable.accounts_payable.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.accounts_payable_override.execute_ap",
    "erpnext.accounts.report.accounts_payable_summary.accounts_payable_summary.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.accounts_payable_override.execute_ap_summary",

    # Ledger summaries
    "erpnext.accounts.report.customer_ledger_summary.customer_ledger_summary.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.customer_supplier_ledger_summary_override.execute_customer",
    "erpnext.accounts.report.supplier_ledger_summary.supplier_ledger_summary.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.customer_supplier_ledger_summary_override.execute_supplier",

    # Cash flow
    "erpnext.accounts.report.cash_flow.cash_flow.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.cash_flow_override.execute",

    # Misc
    "erpnext.accounts.report.gross_and_net_profit_report.gross_and_net_profit_report.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.misc_overrides.execute_gross_net_profit",
    "erpnext.accounts.report.budget_variance_report.budget_variance_report.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.misc_overrides.execute_budget_variance",

    # Stock - warning injection for archived periods
    "erpnext.stock.report.stock_ledger.stock_ledger.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.stock_overrides.execute_stock_ledger",
    "erpnext.stock.report.stock_balance.stock_balance.execute":
        "dagaar_data_archive.dagaar_data_archive.report_overrides.stock_overrides.execute_stock_balance",
}

jinja = {
    "methods": [
        "dagaar_data_archive.dagaar_data_archive.api.utils.get_archive_summary"
    ]
}

website_route_rules = [
    {"from_route": "/archived-data/<doctype>", "to_route": "archived_data_browser"},
    {"from_route": "/archived-data/<doctype>/<n>", "to_route": "archived_data_detail"},
]

fixtures = []
doc_events = {}
