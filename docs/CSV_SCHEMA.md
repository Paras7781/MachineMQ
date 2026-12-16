# CSV Export Schema Specification

All CSV exports use **UTF-8 with BOM (`utf-8-sig`)**, RFC 4180 quoting (`csv.QUOTE_MINIMAL`), ISO-8601 dates (`YYYY-MM-DD`), two-decimal evaluated values (zero Excel formulas), and formula-injection neutralization (prefixing values starting with `=`, `+`, `-`, `@`, `\t`, `\r` — except valid negative numbers — with `'`).

## 1. Monthly Planning CSV Export Profiles
Configured globally via `csv_export_profile` in `application_settings` (`FLATTENED` or `MULTI_ROW`), and selectable per download via `?profile=FLATTENED` or `?profile=MULTI_ROW`.

### Profile A: `FLATTENED` (`Monthly_Planning_YYYY_MM.csv`)
- **Columns**: `Sr. No.`, `Tool`, `Required Hours`, `Completed Hours`, `Balance Hours`, `Status`, `Required Machine`, followed by `<YYYY-MM-DD>_<MACHINE_CODE>` (e.g., `2026-11-18_M1`..`2026-11-18_M5`).
- **Summary Footer Rows**: `Total Machine Load`, `Available Capacity`, `Balance Capacity`, `Utilization %`, `Machine Status`.

### Profile B: `MULTI_ROW` (`Monthly_Planning_YYYY_MM_MultiRow.csv`)
- Reproduces the original workbook's multi-row structure:
  - Row 1: Title (`MONTHLY MACHINE CAPACITY & LOADING PLAN`)
  - Rows 2–7: `Particulars`, `Total Machine Load`, `Available Capacity`, `Balance Capacity`, `Utilization %`, `Machine Status` (all backend-evaluated values)
  - Row 8: `Month`, `<month>`, `Year`, `<year>`
  - Row 9: `Sr. No.`, `Tool`, `Required Hours`, `Completed Hours`, `Balance Hours`, `Status`, `Required Machine`, followed by `d-mmm` date headers
  - Row 10: Machine subheaders (`M1`..`Mn`)
  - Rows 11+: Tool job rows

## 2. `Utilization_YYYY_MM.csv`
- Columns: `Machine`, `Machine Name`, `Category`, `Specifications`, `Monthly Available Hours`, `Planned Hours`, `Actual Hours`, `Balance Hours`, `Utilization (%)`, `Actual Utilization (%)`, plus final `OVERALL` row.

## 3. `Normalized_Allocations_YYYY_MM.csv`
- Columns: `Date`, `Machine ID`, `Machine Name`, `Job ID`, `Tool Name`, `Planned Hours`, `Actual Hours`, `Job Status`.
