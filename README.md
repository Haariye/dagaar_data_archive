# Dagaar Data Archive

Production-grade long-term data archive for ERPNext.

Keeps ERPNext SQL databases fast at scale by moving old fiscal years to
separate archive (mirror) tables while preserving 100% financial accuracy.

## Features

- Archive entire fiscal years in batches, with safe rollback
- 100% financial continuity: Balance Sheet, Profit & Loss, Trial Balance
  and General Ledger produce identical numbers for all years - past,
  current and future
- Full browse, search, filter, print and export of archived records
  WITHOUT restoring
- One-click fiscal-year restore
- Granular permissions per user / role / company
- Complete audit trail
- Uninstall protection: uninstalling restores every archived year back
  to live tables (zero data loss)
- Multi-company aware
- Works on ERPNext v14, v15 and newer
- Works on any site installed in any year

## Publisher

Dagaar Technology  -  info@dagaartech.com  -  https://dagaartech.com

## License

MIT
