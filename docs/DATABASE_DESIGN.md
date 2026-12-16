# MachinaIQ Database Design

## 1. Design Principles
- **PostgreSQL 16** as the primary relational store (compatible types for automated test isolation).
- **Integer Minutes** (`required_minutes`, `completed_minutes`, `remaining_minutes`, `allocated_minutes`, `setup_minutes`, `downtime_minutes`) to prevent floating-point rounding drift.
- **Immutable Audit Trail**: `audit_logs` records all critical mutations with before/after JSON snapshots, actor, reason, approval, and correlation ID.
- **Soft Deactivation**: Machines with historical production data are deactivated (`is_active = false`) rather than deleted.
- **Single Active Session Constraint**: Enforced at database level via partial unique index on `job_execution_sessions`.

## 2. Entity Relationship Diagram

```mermaid
erDiagram
    companies ||--o{ users : employs
    companies ||--o{ machine_categories : defines
    companies ||--o{ machines : owns
    companies ||--o{ tool_jobs : manages
    users ||--o{ user_roles : assigned
    roles ||--o{ user_roles : granted
    roles ||--o{ role_permissions : has
    permissions ||--o{ role_permissions : defines

    machine_categories ||--o{ machines : classifies
    machines ||--o{ machine_capabilities : supports
    machines ||--o{ machine_shift_assignments : runs
    shifts ||--o{ machine_shift_assignments : scheduled_on
    machines ||--o{ capacity_exceptions : adjusts
    machines ||--o{ machine_downtime : records
    machines ||--o{ machine_job_queue : queues
    machines ||--o{ daily_machine_allocations : allocates
    machines ||--o{ job_execution_sessions : executes

    tool_jobs ||--o{ job_operations : decomposes_into
    tool_jobs ||--o{ job_machine_compatibility : compatible_with
    tool_jobs ||--o{ machine_job_queue : queued_in
    tool_jobs ||--o{ job_schedule_segments : scheduled_as
    tool_jobs ||--o{ daily_machine_allocations : planned_on
    tool_jobs ||--o{ job_execution_sessions : executed_in
    tool_jobs ||--o{ job_interruptions : interrupted_by
    tool_jobs ||--o{ job_status_history : transitions
    tool_jobs ||--o{ job_progress_entries : logs

    report_templates ||--o{ generated_reports : formats
    report_generation_jobs ||--o{ generated_reports : produces
    import_batches ||--o{ import_errors : records
```

## 3. Core Tables (31 Normalized Tables)
1. `companies` — Company metadata and default timezone (`Asia/Kolkata`); company-level default capacity is zero and machine calendars define capacity.
2. `users` — Employee ID, username, full name, Argon2id password hash, active status, failed login tracking.
3. `roles` — `ADMIN`, `PLANNER`, `OPERATOR`, `SUPERVISOR`, `VIEWER`.
4. `permissions` — Granular permission keys (`machines:write`, `jobs:execute`, `schedules:approve`, etc.).
5. `user_roles` & `role_permissions` — RBAC join mappings.
6. `machine_categories` — Finish machining, Rough machining, Pad/block machining, etc.
7. `machines` — Code (`M1`..`Mn`), name, manufacturer, model, specs, dimensions, daily capacity minutes, location, `operational_status`, `is_active`.
8. `machine_capabilities` — Supported operation types per machine.
9. `tool_jobs` — Job number, serial number, tool name/number, customer/project, operation type, required/completed/remaining/setup minutes, `is_overrun`, `overrun_minutes`, priority, status, assigned machine/operator, deadlines.
10. `job_operations` — Future-ready multi-operation decomposition per tool job.
11. `job_machine_compatibility` — Explicit allowed machines per job.
12. `machine_job_queue` — Ordered sequence positions per machine.
13. `job_schedule_segments` — Time-bounded Gantt blocks (`PLANNED`, `SETUP`, `EXECUTION`, `PAUSED`, `URGENT`, `COMPLETED`, `DOWNTIME`).
14. `daily_machine_allocations` — `(machine_id, job_id, allocation_date)` planned minutes, overload approval flag & reason.
15. `job_execution_sessions` — Independent work periods with operator, start/stop timestamps, actual machining minutes, setup minutes, session status, and partial unique index ensuring <= 1 active session per machine.
16. `job_interruptions` — Links interrupted original job/session to interrupting urgent job or breakdown, preserving pre-pause progress and nesting chain.
17. `job_status_history` — Chronological state transitions with actor and reason.
18. `job_progress_entries` — Granular progress increments and authorized corrections with mandatory reasons.
19. `shifts` — Shift definitions (name, start/end time, overnight flag, break minutes, net capacity minutes).
20. `machine_shift_assignments` — Explicit day-of-week shift mapping per machine; no shifts or working days are preconfigured.
21. `holidays` — Public/company holidays and special working days.
22. `capacity_exceptions` — Date/machine-specific overtime or reduced capacity overrides.
23. `machine_downtime` — Planned maintenance and unexpected breakdown records.
24. `report_templates` — Registered Excel templates (`Master schedule...xlsx`).
25. `report_generation_jobs` — Durable outbox queue with debounce key, status, retries, error log.
26. `generated_reports` — Versioned Excel/CSV report artifacts (`latest` & `history`), data revision, trigger.
27. `import_batches` & `import_errors` — Excel import audit trail and row-level validation errors.
28. `notifications` — Role/user-targeted persistent shop-floor alerts.
29. `audit_logs` — Append-only compliance audit log.
30. `application_settings` — Key-value runtime configuration (auto-regen policy, retention, company share path).
31. `realtime_events` — Sequential event log for multi-worker SSE synchronization.

