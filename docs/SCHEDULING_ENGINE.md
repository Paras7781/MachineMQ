# MachinaIQ Scheduling & Execution Engine

## 1. Job State Machine

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> SCHEDULED : Assign machine / allocate hours
    PENDING --> RUNNING : Start job directly
    SCHEDULED --> RUNNING : Operator starts job
    RUNNING --> PAUSED : Pause (safe-stop + reason) or Urgent Interrupt or Breakdown
    PAUSED --> RUNNING : Operator resumes (with confirmation)
    RUNNING --> COMPLETED : Complete job
    PAUSED --> COMPLETED : Authorized completion
    PENDING --> CANCELLED : Cancel
    SCHEDULED --> CANCELLED : Cancel
    PAUSED --> CANCELLED : Cancel
```

### State Invariants
- A job with `0 < completed_minutes < required_minutes` is **never** inferred to be `RUNNING`; it remains `PAUSED` or `SCHEDULED` until explicitly started or resumed.
- At most one `job_execution_sessions` row per machine may have `session_status IN ('ACTIVE', 'SETUP')`.
- Completed hours are accumulated only from committed `job_progress_entries` / closed `job_execution_sessions` and can never be silently reset to zero.

## 2. Urgent Job Insertion Workflow (Pause → Urgent → Resume)
1. **Pre-check & Lock**: Acquire row-level lock on target `machine`.
2. **Active Job Handling**: If the machine has an active `RUNNING` job (e.g., Job B: 50h required, 30h completed, 20h remaining):
   - Require `safe_stop_confirmed = true`, `pause_reason`, and optional `completed_hours_delta` recorded before pausing.
   - Close active `job_execution_sessions` row, preserve `completed_minutes` (e.g., 1,800 min) and `remaining_minutes` (e.g., 1,200 min), transition Job B to `PAUSED`.
   - Record `job_interruptions` entry.
3. **Urgent Job Creation/Selection & Setup**: Create (or select) urgent job (`priority = URGENT`), compute required `setup_minutes`, validate machine compatibility.
4. **Rescheduling Preview (`preview=true`)**: Compute affected queue positions, shifted `job_schedule_segments`, updated estimated completion timestamps, and any deadline/overload warnings **without committing**.
5. **Commit (`preview=false`)**: After planner/supervisor confirmation, insert urgent job at front of machine queue, shift downstream planned segments, set `job_interruptions.reschedule_approved_by`, enqueue report regeneration, emit real-time event, and notify operators.
6. **Resume Offer**: Upon completing the urgent job, the system flags the interrupted `PAUSED` job (`awaiting_resume = true`) on the Operator Workspace and Machine Card, requiring explicit operator confirmation to transition back to `RUNNING` with its preserved 20h remaining.
7. **Nested Interruptions**: Because `job_interruptions` stores a stack/chain (`parent_interruption_id`), an urgent job can itself be paused for a higher-priority urgent job or breakdown without losing progress on any job in the stack.

## 3. Centralized Capacity & Utilization Formulas
All calculations operate in integer minutes (`M`) and convert to hours (`H = round(M / 60, 2)`) for display:
- `remaining_minutes = max(0, required_minutes - completed_minutes)`
- `overrun_minutes = max(0, completed_minutes - required_minutes)`
- `available_minutes(machine, date)`:
  - Sum net minutes for shifts explicitly assigned to the machine on `date.weekday()`; no default working-day schedule is assumed
  - If `date` is a company/machine holiday (and not marked special working day) → `0`
  - Apply `capacity_exceptions` (override or delta)
  - Subtract `machine_downtime` minutes overlapping `date` (clamped at `0`)
- `balance_minutes = available_minutes - planned_load_minutes`
- `capacity_status`:
  - `HOLIDAY` if `available_minutes == 0 and planned_load_minutes == 0`
  - `OVERLOAD` if `balance_minutes < 0`
  - `FULL` if `balance_minutes == 0 and available_minutes > 0`
  - `AVAILABLE` otherwise
- `utilization_pct = (load_minutes / available_minutes) * 100` (`None` / `N/A` if `available_minutes == 0` and `load_minutes == 0`; uncapped above 100% when overloaded).

