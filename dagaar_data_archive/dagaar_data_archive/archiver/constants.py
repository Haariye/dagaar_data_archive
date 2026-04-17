"""
Dagaar Data Archive - Constants

CRITICAL: The two archive-metadata columns must be hardcoded to exactly these
names. Archive tables are created with these columns from the start - we
never ALTER TABLE to add them, because ALTER TABLE on large tables kills
production MariaDB servers.
"""

# Archive metadata columns (hardcoded, never renamed)
ARCHIVE_META_FY_COL = "_archive_fiscal_year"
ARCHIVE_META_TS_COL = "_archived_on"

# Archive table name prefix
ARCHIVE_TABLE_PREFIX = "tabZZZArchive_"

# Default batch size when settings not available
DEFAULT_BATCH_SIZE = 500

# Default archivable doctypes (user-customizable via Archive Doctype Config)
DEFAULT_ARCHIVABLE_DOCTYPES = [
    {"name": "GL Entry", "date_field": "posting_date", "order": 100,
     "desc": "General Ledger entries"},
    {"name": "Sales Invoice", "date_field": "posting_date", "order": 200,
     "desc": "Sales invoices"},
    {"name": "Purchase Invoice", "date_field": "posting_date", "order": 210,
     "desc": "Purchase invoices"},
    {"name": "Payment Entry", "date_field": "posting_date", "order": 220,
     "desc": "Payment entries"},
    {"name": "Journal Entry", "date_field": "posting_date", "order": 230,
     "desc": "Journal entries"},
    {"name": "Stock Ledger Entry", "date_field": "posting_date", "order": 300,
     "desc": "Stock ledger entries"},
    {"name": "Sales Order", "date_field": "transaction_date", "order": 400,
     "desc": "Sales orders"},
    {"name": "Purchase Order", "date_field": "transaction_date", "order": 410,
     "desc": "Purchase orders"},
    {"name": "Delivery Note", "date_field": "posting_date", "order": 420,
     "desc": "Delivery notes"},
    {"name": "Purchase Receipt", "date_field": "posting_date", "order": 430,
     "desc": "Purchase receipts"},
]


def archive_table_name(doctype):
    """Return the physical MariaDB table name that mirrors `tab<doctype>`."""
    # Strip tab prefix if passed a physical name
    name = doctype
    if name.startswith("tab"):
        name = name[3:]
    # Replace spaces with underscores for safety
    name = name.replace(" ", "_")
    return f"{ARCHIVE_TABLE_PREFIX}{name}"


def live_table_name(doctype):
    return "tab" + doctype
