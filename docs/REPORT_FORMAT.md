# Excel Master Schedule Report Format

## 1. Worksheets
Every generated workbook (`Master_Schedule_YYYY_MM.xlsx`) reproduces the company's verified workbook structure with exact worksheet names and order:
1. `Monthly Planning`
2. `UTILIZATION ` *(preserving exact trailing space)*

## 2. `Monthly Planning` Layout
- **Row 1 (`A1`)**: `"\t\nMONTHLY MACHINE CAPACITY & LOADING PLAN"` (Calibri 20pt Bold)
- **Rows 2–7 (Top Summary Block, `B2:B7`, `#FCFCFC` fill, Segoe UI 12pt)**:
  - `Particulars`, `Total Machine Load` (`=SUM({col}13:{col}{last_job_row})`), `Available Capacity` (`=IF(WEEKDAY({day_col}$11,2)=7,0,{cap})`), `Balance Capacity` (`={col}4-{col}3`), `Utilization %` (`=IFERROR({col}3/{col}4,0)`), `Machine Status` (`HOLIDAY`, `OVERLOAD`, `FULL`, `AVAILABLE`).
- **Row 9**: `A9="Month"`, `B9=<month>`, `C9="Year"`, `G9=<year>` (yellow `#FFFF00`).
- **Row 11**: Fixed headers (`Sr. No.`, `Tool`, `Required Hours`, `Completed Hours`, `Balance Hours`, `Status`, `Required Machine`) and dynamic dates (`1..days_in_month`, formatted `d-mmm`, Sundays/holidays shaded yellow).
- **Row 12 (`H12:...`)**: Repeating machine subcolumns (`M1..Mn`) for every date.
- **Rows 13+**: Active non-cancelled tool jobs with `=MAX(0,C{r}-D{r})` Balance Hours, authoritative DB status, conditional formatting (`PENDING` `#FFFF00`, `RUNNING` `#FFC000`, `PAUSED` `#FDE68A`, `COMPLETED` `#92D050`), and `dotted` grid borders.

## 3. `UTILIZATION ` Layout
- **Row 2**: `Machine`, `Monthly Available Hours`, `Planned Hours`, `Balance Hours`, `Utilization`, `Utilization (%) as per Machining Category   `, `Overall Utilization`.
- **Rows 3+**: Dynamic machine rows with `SUMPRODUCT(MOD(...)=idx)` formulas, merged category cells in Column `F`, merged weighted `Overall Utilization` (`SUM(Planned)/SUM(Available)`) in Column `G`, and the `Machine Identification ` / `Specification ` table below.

## 4. Documented Differences vs. Original `20261118` Workbook
1. **Row 12 Separation**: Original workbook placed Job 1 (`A12:G12`) on the same row as `M1..M5` labels (`H12:EV12`), causing `=SUM(H13:H37)` to skip Job 1. MachinaIQ keeps `M1..Mn` on Row 12 and starts all jobs on Row 13 (`=SUM(H13:H{last_job_row})`).
2. **Full Month Columns**: Original snapshot omitted Nov 1 (`29` days = `152` cols). MachinaIQ dynamically outputs all calendar days (`1..30` for Nov 2026 = `157` cols).
3. **Fixed `M5` `SUMPRODUCT` Formula**: Original `'UTILIZATION '!C7` used `MOD(...,5)=5` (always false, returning `0`). MachinaIQ uses `MOD(...,N)=N-1` (`=4` for `M5`).
4. **Weighted Overall Utilization**: Original `'UTILIZATION '!G3:G7` used `=AVERAGE(E3:E7)`. MachinaIQ uses `=IFERROR(SUM(C3:C7)/SUM(B3:B7),0)`.
5. **Authoritative Job Status**: Original Column `F` inferred any `0 < comp < req` job as `RUNNING`. MachinaIQ exports actual DB status (`PAUSED`, `SCHEDULED`, `RUNNING`, `COMPLETED`).
6. **Usability Additions**: Added freeze panes (`H13`) and landscape A3 fit-to-1-page-wide print setup.
