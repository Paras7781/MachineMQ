# Workbook Analysis — Reference Master Schedule

## 1. Inspection Metadata
- **Reference File**: `reference/Master schedule for machine shop 20261118.xlsx` (24,215 bytes, read-only; never modified)
- **Worksheets Found** (exact names & order):
  1. `Monthly Planning` (`max_row=35`, `max_col=152`, range `A1:EV35`)
  2. `UTILIZATION ` *(note trailing space)* (`max_row=14`, `max_col=9`)
- **Print / View Settings in Original**: `freeze_panes=None`, `page_setup` fields unset (`None`).

---

## 2. Worksheet 1: `Monthly Planning`

### 2.1 Row & Column Structure
- **Row 1**: `A1` = `"\t\nMONTHLY MACHINE CAPACITY & LOADING PLAN"` (Calibri 20pt Bold, height `26.25`).
- **Rows 2–7 (Top Summary Block, `B2:B7` filled `#FCFCFC`, Segoe UI 12pt)**:
  - **Row 2**: `B2` = `"Particulars"`
  - **Row 3**: `B3` = `"Total Machine Load"` → `H3:EV3` formula `=SUM(H13:H37)` (Arial Unicode MS 10pt)
  - **Row 4**: `B4` = `"Available Capacity"` → `H4:EV4` formula `=IF(WEEKDAY(H$11,2)=7,0,22)`
  - **Row 5**: `B5` = `"Balance Capacity"` → `H5:EV5` formula `=H4-H3`
  - **Row 6**: `B6` = `"Utilization %"` → `H6:EV6` formula `=IFERROR(H3/H4,0)` (`0%` format)
  - **Row 7**: `B7` = `"Machine Status"` → `H7:EV7` formula `=IF(WEEKDAY(H$11,2)=7,"HOLIDAY",IF(H3>H4,"OVERLOAD",IF(H3=H4,"FULL","AVAILABLE")))`
- **Row 9 (Planning Month/Year Metadata, Yellow Fill `#FFFF00`)**:
  - `A9="Month"`, `B9=11`, `C9="Year"`, `G9=2026`
- **Row 11 (Table Column Headers & Date Headers, height `51.75`)**:
  - Fixed Columns (`A11:G11`): `Sr. No.`, `Tool`, `Required Hours`, `Completed Hours`, `Balance Hours`, `Status`, `Required Machine`
  - Date Columns (`H11..ER11`, stepping by 5 columns per date): `2026-11-02` through `2026-11-30` (29 dates; Nov 1 was omitted in the snapshot), formatted as `d-mmm`, formulas `=H11+1`, `=M11+1`, etc. Sunday dates (`2026-11-08`, `2026-11-15`, `2026-11-22`, `2026-11-29`) repeat the date across all 5 subcolumns (`AL11:AP11`, `BV11:BY11`, `DE11:DH11`, `EN11:EQ11`); `AL11:AP11` has yellow fill `#FFFF00`.
- **Row 12 (`A12:G12` + `H12:EV12`)**:
  - `H12:EV12` repeats the 5 machine subheaders (`M1`, `M2 `, `M3`, `M4`, `M5`) across 29 date groups (`145` subcolumns, `H` through `EV`).
  - `A12:G12` also holds Job #1 (`1`, `A- Pad`, `20`, `20`, `=MAX(0,C12-D12)`, status formula, `M1 `).
- **Rows 12–35 (24 Tool Jobs)**:
  - `A`: Sr. No. (`1, 2, 4..25` — Sr. 3 skipped in original)
  - `B`: Tool (`A- Pad`, `B- Lower tool`, `C-Upper Tool`, `D`..`X`)
  - `C`: Required Hours (`20, 50, 40, 20, 10, 25, 30, 40, 80, 20, 25, 60, 30, 40, 50, 100, 20, 80, 40, 20, 60, 90, 45, 50`)
  - `D`: Completed Hours (`20` for `A- Pad`, `30` for `B- Lower tool`, `0` for `C-Upper Tool`, `10` for `D`, blank/0 for `E`..`X`)
  - `E`: Balance Hours (`=MAX(0,C12-D12)`)
  - `F`: Status (`=IF(D12>=C12,"COMPLETED",IF(AND(D12>0,D12<C12),"RUNNING","PENDING"))`)
  - `G`: Required Machine (`M1 `, `M2`, `M4 `, `M5 `, `M3`, ...)
  - `H13:EV35`: Date-wise machine allocations (all blank in the `20261118` snapshot).

### 2.2 Conditional Formatting & Styling (`Monthly Planning`)
- **Job Status Rules (`A12:D35`, `F12:F35`)**:
  - `$F12="PENDING"` → Yellow (`#FFFF00`)
  - `$F12="RUNNING"` → Amber (`#FFC000`)
  - `$F12="COMPLETED"` → Green (`#92D050`)
- **Machine Status Rules (`H7:EV8`)**:
  - `HOLIDAY` → Yellow (`#FFFF00`)
  - `OVERLOAD` → Red (`#FF0000`)
  - `AVAILABLE` → Green (`#92D050`)
  - `FULL` → Amber (`#FFC000`)
- **Borders**: `dotted` borders across grid cells.
- **Column Widths**: `A: 13.14`, `B: 17.86`, `F: 14.71`, `G: 12.29`, `H: 11.29`, `I: 11.86`, `J: 12.71`, `K: 11.86`, `L: 12.29`, `M: 11.14`.

---

## 3. Worksheet 2: `UTILIZATION `

### 3.1 Table 1: Machine & Shop Utilization (`A2:G7`)
- **Headers (`Row 2`, height `69.0`, `#FCFCFC` fill, Segoe UI 12pt, thin borders)**:
  - `A2`: `Machine`
  - `B2`: `Monthly Available Hours`
  - `C2`: `Planned Hours`
  - `D2`: `Balance Hours`
  - `E2`: `Utilization`
  - `F2`: `Utilization (%) as per Machining Category   `
  - `G2`: `Overall Utilization`
- **Data (`Rows 3–7`)**: `M1`..`M5`, `B3:B7` = `550` (25 working days × 22h), `D` = `=B-C`, `E` = `=IFERROR(C/B,0)` (`0%`).
- **Merged Category & Overall Cells**:
  - `F3:F4` (`M1 + M2` Finish machining): `=SUM(C3:C4)/SUM(B3:B4)`
  - `F5` (`M3` Rough machining): `=C5/B5`
  - `F6:F7` (`M4 + M5` Pad/block machining): `=SUM(C6:C7)/SUM(B6:B7)`
  - `G3:G7` (Overall Utilization): `=AVERAGE(E3:E7)`

### 3.2 Table 2: Machine Identification & Specifications (`A9:B14`)
- `A9`: `Machine Identification ` | `B9`: `Specification `
- `A10`: `Okoma 1(M1) ` & `A11`: `Okoma 2 (M2) ` → merged `B10:B11`: `Finish machining\n2-4meter`
- `A12`: `SNK (M3 )` → `B12`: `Rough machining\n2-4 meter`
- `A13`: `Nicolus(M4)` & `A14`: `Hardford(M5)` → merged `B13:B14`: `Pad/block machining\nUpto 2 meter`

---

## 4. Identified Formula Bugs & Inconsistencies (Fixed in MachinaIQ)

| # | Location | Original Workbook Formula / Behavior | Issue Identified | MachinaIQ Implementation |
|---|---|---|---|---|
| 1 | `UTILIZATION !C7` | `MOD(..., 5)=5` in `SUMPRODUCT` for `M5` | `MOD(x, 5)` only returns `0..4`, never `5` — `M5` Planned Hours is permanently `0` | Fixed modulo index to `4` (`=4`) and backend computes authoritative `M5` totals directly |
| 2 | `UTILIZATION !G3:G7` | `=AVERAGE(E3:E7)` | Averages machine percentages instead of weighting by available capacity | Uses `SUM(Planned)/SUM(Available)` in backend and Excel formula `=IFERROR(SUM(C3:C7)/SUM(B3:B7),0)` |
| 3 | `Monthly Planning!Row 12` | Job 1 (`A12:G12`) shares Row 12 with `M1..M5` subheaders (`H12:EV12`), while Row 3 sums `H13:H37` | Job 1 has no allocation cells and `SUM(H13:H37)` misses Row 12 & stops at Row 37 | Importer reads Row 12..N (`A12:G12` included); Generator keeps Rows 1–11 identical, places `M1..Mn` in Row 12 (`H12:...`), and starts jobs on Row 13 with dynamic `=SUM(H13:H{last})` |
| 4 | `Monthly Planning!F12:F35` | `=IF(D>=C,"COMPLETED",IF(AND(D>0,D<C),"RUNNING","PENDING"))` | Infers partially completed jobs as `RUNNING` without operator start | Importer maps `0 < comp < req` to `PAUSED` (never auto-`RUNNING`); Generator exports authoritative DB status (`PENDING`, `SCHEDULED`, `RUNNING`, `PAUSED`, `COMPLETED`) |
| 5 | `Monthly Planning!H4:EV4` | `=IF(WEEKDAY(H$11,2)=7,0,22)` | Relies on `I11:L11` being blank (`WEEKDAY(0,2)=6`) and only checks Sunday, ignoring company holidays/exceptions | Generator populates backend-authoritative daily capacity (respecting Sunday=0, holidays, shifts, downtime, exceptions) and Excel formula references each day's date cell |
| 6 | `Monthly Planning!H11:ER11` | Starts Nov 2, 2026 (29 days) | Snapshot omitted Nov 1 | Generator renders all `1..days_in_month` days dynamically (28/29/30/31) while preserving exact Row 11 date formatting (`d-mmm`) |
