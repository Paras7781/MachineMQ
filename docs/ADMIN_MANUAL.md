# MachinaIQ Administrator Manual

## 1. First-Run Administrator Bootstrap
Run once on initial installation:
```powershell
.\backend\.venv\Scripts\python.exe .\scripts\bootstrap_admin.py --username admin --employee-id EMP-001 --full-name "System Administrator"
```

## 2. Managing Machines
Open **Machine Master** to add new machining centers, enter actual daily available hours and edit specifications, or deactivate retired machines without losing historical production data. Capacity is not assumed when a machine is created.

## 3. Managing Shifts, Holidays & Capacity
Open **Capacity Calendar**:
- Configure shifts (including overnight shifts and break deductions).
- Add public/company holidays (capacity = 0) or mark special working Sundays.
- Record overtime or reduced-capacity exceptions and resolve machine breakdowns.

## 4. Managing Users & Permissions
Open **Users and Roles** to create employee accounts, assign roles (`ADMIN`, `PLANNER`, `OPERATOR`, `SUPERVISOR`, `VIEWER`), disable accounts, or issue temporary password resets.

## 5. Importing Existing Excel Master Schedules
Open **Excel Import**:
1. Select the `.xlsx` workbook and click **Dry-Run Preview**.
2. Review detected rows, validation errors (e.g., `#REF!` formula errors), and mapped statuses (partially completed jobs map safely to `PAUSED`).
3. Click **Commit Import** to save valid records transactionally and trigger report regeneration.

## 6. Settings, Auditing & Backups
- **Settings**: Configure `auto_regenerate_reports`, `report_generation_policy` (`ON_CHANGE`, `END_OF_SHIFT`, `DAILY`, `MANUAL`), `auto_shift_policy`, `backup_retention_days`, and `optional_network_share_path`.
- **Audit Logs**: Search all system changes by action, entity, actor, and correlation ID.

