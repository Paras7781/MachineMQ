from collections import defaultdict
import calendar
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import WorkspaceActor, get_workspace_actor
from app.models.calendar import Shift
from app.models.calendar import MachineDowntime
from app.models.job import (
    JobExecutionSession,
    JobInterruption,
    JobProgressEntry,
    MachineJobQueue,
    ToolJob,
)
from app.models.machine import Machine
from app.scheduling.calculations import (
    build_capacity_context,
    compute_balance_minutes,
    compute_utilization_pct,
    get_machine_day_summary,
    get_machine_monthly_summary,
    get_machine_period_summary,
    minutes_to_hours,
)

router = APIRouter(tags=["Dashboard & Analytics"])


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _current_shift_label(db: Session, company_id: int, now_local: datetime) -> str:
    current_time = now_local.time().replace(tzinfo=None)
    shifts = db.scalars(
        select(Shift)
        .where(Shift.company_id == company_id, Shift.is_active.is_(True))
        .order_by(Shift.start_time, Shift.code)
    ).all()
    for shift in shifts:
        starts = shift.start_time
        ends = shift.end_time
        is_overnight = shift.is_overnight or starts > ends
        is_current = (
            current_time >= starts or current_time < ends
            if is_overnight
            else starts <= current_time < ends
        )
        if is_current:
            return f"{shift.name} ({starts.strftime('%H:%M')}–{ends.strftime('%H:%M')})"
    return "No shift configured"


@router.get("/dashboard/overview")
def get_dashboard_overview(
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    tz = ZoneInfo(settings.COMPANY_TIMEZONE)
    now_local = datetime.now(tz)
    today = now_local.date()
    plan_year = year or today.year
    plan_month = month or today.month

    machines = db.scalars(
        select(Machine)
        .options(joinedload(Machine.category))
        .where(
            Machine.company_id == current_user.company_id,
            Machine.is_active.is_(True),
            Machine.deleted_at.is_(None),
        )
        .order_by(Machine.sort_order, Machine.machine_code)
    ).unique().all()
    company_m_ids = [m.id for m in machines]

    jobs = db.scalars(
        select(ToolJob)
        .options(joinedload(ToolJob.assigned_machine), joinedload(ToolJob.assigned_operator))
        .where(
            ToolJob.company_id == current_user.company_id,
            ToolJob.status != "CANCELLED",
            ToolJob.deleted_at.is_(None),
        )
    ).unique().all()
    company_j_ids = [j.id for j in jobs]

    total_machines = len(machines)
    running_machines = sum(1 for m in machines if m.operational_status == "RUNNING")
    idle_machines = sum(1 for m in machines if m.operational_status == "IDLE")
    maintenance_machines = sum(1 for m in machines if m.operational_status == "MAINTENANCE")
    breakdown_machines = sum(1 for m in machines if m.operational_status == "BREAKDOWN")
    offline_machines = sum(1 for m in machines if m.operational_status == "OFFLINE")
    available_machines = idle_machines

    total_jobs = len(jobs)
    pending_jobs = sum(1 for j in jobs if j.status in ("PENDING", "SCHEDULED"))
    running_jobs = sum(1 for j in jobs if j.status == "RUNNING")
    paused_jobs = sum(1 for j in jobs if j.status == "PAUSED")
    urgent_jobs = sum(1 for j in jobs if j.is_urgent and j.status not in ("COMPLETED", "CANCELLED"))
    completed_jobs = sum(1 for j in jobs if j.status == "COMPLETED")

    total_req_m = sum(j.required_minutes for j in jobs)
    total_comp_m = sum(j.completed_minutes for j in jobs)
    total_rem_m = sum(j.remaining_minutes for j in jobs)

    mo_start = date(plan_year, plan_month, 1)
    mo_end = date(plan_year, plan_month, calendar.monthrange(plan_year, plan_month)[1])
    ov_ctx = build_capacity_context(db, current_user.company_id, mo_start, mo_end, settings.COMPANY_TIMEZONE)
    monthly_summaries = [get_machine_monthly_summary(db, m, plan_year, plan_month, settings.COMPANY_TIMEZONE, ctx=ov_ctx) for m in machines]
    tot_avail_m = sum(s["available_minutes"] for s in monthly_summaries)
    tot_planned_m = sum(s["planned_minutes"] for s in monthly_summaries)
    tot_actual_m = sum(s["actual_minutes"] for s in monthly_summaries)

    planned_util = compute_utilization_pct(tot_planned_m, tot_avail_m)
    actual_util = compute_utilization_pct(tot_actual_m, tot_avail_m)

    # Machine monitoring cards
    server_utc_now = datetime.now(timezone.utc)
    active_sessions = (
        {
            s.machine_id: s
            for s in db.scalars(
                select(JobExecutionSession)
                .options(joinedload(JobExecutionSession.job), joinedload(JobExecutionSession.operator))
                .where(
                    JobExecutionSession.machine_id.in_(company_m_ids),
                    JobExecutionSession.session_status.in_(["ACTIVE", "SETUP"]),
                )
            ).unique().all()
        }
        if company_m_ids
        else {}
    )
    prior_elapsed_rows = (
        db.execute(
            select(JobExecutionSession.job_id, func.coalesce(func.sum(JobExecutionSession.elapsed_seconds), 0))
            .where(
                JobExecutionSession.job_id.in_(company_j_ids),
                JobExecutionSession.session_status.notin_(["ACTIVE", "SETUP"]),
            )
            .group_by(JobExecutionSession.job_id)
        ).all()
        if company_j_ids
        else []
    )
    prior_elapsed_by_job = {int(jid): int(secs or 0) for jid, secs in prior_elapsed_rows}

    machine_cards = []
    overloaded_machines = []
    for m in machines:
        day_sum = get_machine_day_summary(db, m, today, settings.COMPANY_TIMEZONE)
        active_sess = active_sessions.get(m.id)
        current_job = active_sess.job if active_sess else None

        q_rows = db.scalars(
            select(MachineJobQueue)
            .options(joinedload(MachineJobQueue.job))
            .where(MachineJobQueue.machine_id == m.id)
            .order_by(MachineJobQueue.queue_position)
        ).unique().all()
        prio_rank = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}
        active_queue_jobs = [
            q.job
            for q in q_rows
            if q.job.status not in ("COMPLETED", "CANCELLED") and q.job.assigned_machine_id == m.id
        ]
        # Also include any assigned active jobs not yet in MachineJobQueue safely
        seen_q_ids = {j.id for j in active_queue_jobs}
        for j in jobs:
            if j.assigned_machine_id == m.id and j.id not in seen_q_ids and j.status not in ("COMPLETED", "CANCELLED"):
                active_queue_jobs.append(j)
                seen_q_ids.add(j.id)

        pos_map = {q.job_id: q.queue_position for q in q_rows}
        active_queue_jobs.sort(
            key=lambda j: (
                0 if j.status == "RUNNING"
                else 1 if ((j.priority == "URGENT" or j.is_urgent) and j.status in ("PENDING", "SCHEDULED"))
                else 2 if (j.priority == "URGENT" or j.is_urgent)
                else 3 if j.status == "PAUSED"
                else 4,
                prio_rank.get(j.priority, 2),
                pos_map.get(j.id, 999999),
                j.id,
            )
        )

        # Next scheduled job should point to highest-priority runnable/schedulable PENDING/SCHEDULED job (not PAUSED/RUNNING/incomplete)
        next_job = next(
            (
                j
                for j in active_queue_jobs
                if j.status in ("PENDING", "SCHEDULED") and j.required_minutes > 0 and (not current_job or j.id != current_job.id)
            ),
            None,
        )
        pending_urgent_job = next(
            (
                j
                for j in active_queue_jobs
                if (j.is_urgent or j.priority == "URGENT") and j.status in ("PENDING", "SCHEDULED") and j.required_minutes > 0 and (not current_job or j.id != current_job.id)
            ),
            None,
        )

        # Paused job awaiting action on this machine
        awaiting_resume_job = next(
            (j for j in jobs if j.assigned_machine_id == m.id and j.status == "PAUSED" and j.awaiting_resume),
            None,
        )
        latest_paused_job = awaiting_resume_job or next(
            (j for j in jobs if j.assigned_machine_id == m.id and j.status == "PAUSED"),
            None,
        )
        blocking_urgent_for_paused = next(
            (
                j
                for j in active_queue_jobs
                if (j.is_urgent or j.priority == "URGENT") and j.status in ("PENDING", "SCHEDULED", "RUNNING")
            ),
            None,
        ) if (latest_paused_job and not (latest_paused_job.is_urgent or latest_paused_job.priority == "URGENT")) else None

        if day_sum.capacity_status == "OVERLOAD":
            overloaded_machines.append(
                {
                    "machine_id": m.id,
                    "machine_code": m.machine_code,
                    "machine_name": m.machine_name,
                    "date": today.isoformat(),
                    "planned_hours": minutes_to_hours(day_sum.planned_minutes),
                    "available_hours": minutes_to_hours(day_sum.available_minutes),
                    "overload_hours": minutes_to_hours(abs(day_sum.balance_minutes)),
                }
            )

        est_comp = None
        current_job_payload = None
        if current_job and active_sess:
            est_comp = current_job.planned_completion_at or (now_local + timedelta(minutes=current_job.remaining_minutes))
            sess_started = (
                active_sess.started_at
                if active_sess.started_at.tzinfo
                else active_sess.started_at.replace(tzinfo=timezone.utc)
            )
            curr_elapsed_secs = max(0, int((server_utc_now - sess_started).total_seconds()))
            prior_secs = prior_elapsed_by_job.get(current_job.id, 0)
            total_elapsed_secs = prior_secs + curr_elapsed_secs
            job_updated = current_job.updated_at if current_job.updated_at.tzinfo else current_job.updated_at.replace(tzinfo=timezone.utc)
            current_job_payload = {
                "id": current_job.id,
                "job_number": current_job.job_number,
                "tool_name": current_job.tool_name,
                "priority": current_job.priority,
                "required_hours": minutes_to_hours(current_job.required_minutes),
                "completed_hours": minutes_to_hours(current_job.completed_minutes),
                "remaining_hours": minutes_to_hours(current_job.remaining_minutes),
                "is_overrun": current_job.is_overrun,
                "overrun_hours": minutes_to_hours(current_job.overrun_minutes),
                "is_unplanned_execution": day_sum.planned_minutes == 0,
                "progress_pct": round((current_job.completed_minutes / current_job.required_minutes) * 100, 1)
                if current_job.required_minutes > 0
                else 0.0,
                "assigned_operator_name": active_sess.operator.full_name if active_sess.operator else None,
                "estimated_completion": _as_utc(est_comp).isoformat() if est_comp else None,
                "session_id": active_sess.id,
                "started_at": sess_started.isoformat(),
                "current_session_elapsed_seconds": curr_elapsed_secs,
                "prior_elapsed_seconds": prior_secs,
                "total_elapsed_seconds": total_elapsed_secs,
                "total_elapsed_hours": round(total_elapsed_secs / 3600, 2),
                "last_updated_at": job_updated.isoformat(),
            }

        m_updated = m.updated_at if m.updated_at.tzinfo else m.updated_at.replace(tzinfo=timezone.utc)
        last_updated_ts = (
            current_job_payload["last_updated_at"]
            if current_job_payload
            else (
                (latest_paused_job.updated_at if latest_paused_job.updated_at.tzinfo else latest_paused_job.updated_at.replace(tzinfo=timezone.utc)).isoformat()
                if latest_paused_job
                else m_updated.isoformat()
            )
        )

        machine_cards.append(
            {
                "machine_id": m.id,
                "machine_code": m.machine_code,
                "machine_name": m.machine_name,
                "category_name": m.category.name if m.category else "",
                "operational_status": m.operational_status,
                "tracking_mode": "OPERATOR_REPORTED",
                "capacity_status": day_sum.capacity_status,
                "today_allocated_hours": minutes_to_hours(day_sum.planned_minutes),
                "today_available_hours": minutes_to_hours(day_sum.available_minutes),
                "today_actual_hours": minutes_to_hours(day_sum.actual_minutes),
                "last_updated_at": last_updated_ts,
                "current_job": current_job_payload,
                "paused_job": (
                    {
                        "id": latest_paused_job.id,
                        "job_number": latest_paused_job.job_number,
                        "tool_name": latest_paused_job.tool_name,
                        "required_hours": minutes_to_hours(latest_paused_job.required_minutes),
                        "completed_hours": minutes_to_hours(latest_paused_job.completed_minutes),
                        "remaining_hours": minutes_to_hours(latest_paused_job.remaining_minutes),
                        "is_overrun": latest_paused_job.is_overrun,
                        "overrun_hours": minutes_to_hours(latest_paused_job.overrun_minutes),
                        "prior_elapsed_seconds": prior_elapsed_by_job.get(latest_paused_job.id, 0),
                    }
                    if not current_job_payload and latest_paused_job
                    else None
                ),
                "next_scheduled_job": (
                    {
                        "id": next_job.id,
                        "job_number": next_job.job_number,
                        "tool_name": next_job.tool_name,
                        "status": next_job.status,
                        "priority": next_job.priority,
                        "is_urgent": next_job.is_urgent or next_job.priority == "URGENT",
                        "remaining_hours": minutes_to_hours(next_job.remaining_minutes),
                    }
                    if next_job
                    else None
                ),
                "pending_urgent_job": (
                    {
                        "id": pending_urgent_job.id,
                        "job_number": pending_urgent_job.job_number,
                        "tool_name": pending_urgent_job.tool_name,
                        "status": pending_urgent_job.status,
                        "priority": pending_urgent_job.priority,
                        "remaining_hours": minutes_to_hours(pending_urgent_job.remaining_minutes),
                    }
                    if pending_urgent_job
                    else None
                ),
                "resume_blocked_by_urgent": (
                    {
                        "job_id": blocking_urgent_for_paused.id,
                        "job_number": blocking_urgent_for_paused.job_number,
                        "tool_name": blocking_urgent_for_paused.tool_name,
                        "status": blocking_urgent_for_paused.status,
                        "remaining_hours": minutes_to_hours(blocking_urgent_for_paused.remaining_minutes),
                    }
                    if blocking_urgent_for_paused
                    else None
                ),
                "awaiting_resume_job": (
                    {
                        "id": awaiting_resume_job.id,
                        "job_number": awaiting_resume_job.job_number,
                        "tool_name": awaiting_resume_job.tool_name,
                        "completed_hours": minutes_to_hours(awaiting_resume_job.completed_minutes),
                        "remaining_hours": minutes_to_hours(awaiting_resume_job.remaining_minutes),
                        "is_overrun": awaiting_resume_job.is_overrun,
                        "overrun_hours": minutes_to_hours(awaiting_resume_job.overrun_minutes),
                        "prior_elapsed_seconds": prior_elapsed_by_job.get(awaiting_resume_job.id, 0),
                    }
                    if awaiting_resume_job
                    else None
                ),
            }
        )

    # Charts: Daily capacity vs planned load for selected month
    daily_chart = []
    if monthly_summaries:
        num_days = len(monthly_summaries[0]["daily"])
        for i in range(num_days):
            d_obj = monthly_summaries[0]["daily"][i].target_date
            avail_h = sum(minutes_to_hours(ms["daily"][i].available_minutes) for ms in monthly_summaries)
            plan_h = sum(minutes_to_hours(ms["daily"][i].planned_minutes) for ms in monthly_summaries)
            act_h = sum(minutes_to_hours(ms["daily"][i].actual_minutes) for ms in monthly_summaries)
            daily_chart.append(
                {
                    "date": d_obj.isoformat(),
                    "day": d_obj.day,
                    "available_hours": round(avail_h, 2),
                    "planned_hours": round(plan_h, 2),
                    "actual_hours": round(act_h, 2),
                }
            )

    # Weekly progress (last 7 days)
    week_start = today - timedelta(days=6)
    progress_rows = (
        db.scalars(
            select(JobProgressEntry).where(
                JobProgressEntry.job_id.in_(company_j_ids),
                JobProgressEntry.work_date >= week_start,
                JobProgressEntry.work_date <= today,
            )
        ).all()
        if company_j_ids
        else []
    )
    prog_by_day: dict[date, int] = defaultdict(int)
    for pr in progress_rows:
        prog_by_day[pr.work_date] += pr.minutes_delta
    weekly_progress = [
        {"date": (week_start + timedelta(days=i)).isoformat(), "actual_hours": minutes_to_hours(max(0, prog_by_day[week_start + timedelta(days=i)]))}
        for i in range(7)
    ]

    # Recently interrupted jobs
    recent_interruptions = (
        db.scalars(
            select(JobInterruption)
            .options(joinedload(JobInterruption.interrupted_job), joinedload(JobInterruption.interrupting_job))
            .where(JobInterruption.machine_id.in_(company_m_ids))
            .order_by(JobInterruption.interrupted_at.desc())
            .limit(8)
        ).unique().all()
        if company_m_ids
        else []
    )

    # Upcoming deadlines
    upcoming_deadlines = [
        {
            "id": j.id,
            "job_number": j.job_number,
            "tool_name": j.tool_name,
            "status": j.status,
            "priority": j.priority,
            "remaining_hours": minutes_to_hours(j.remaining_minutes),
            "delivery_deadline": _as_utc(j.delivery_deadline).isoformat(),
            "is_overdue": _as_utc(j.delivery_deadline) < server_utc_now,
        }
        for j in sorted(
            [j for j in jobs if j.delivery_deadline and j.status not in ("COMPLETED", "CANCELLED")],
            key=lambda x: _as_utc(x.delivery_deadline),
        )[:8]
    ]

    # Heatmap rows (machine x day utilization %)
    heatmap = [
        {
            "machine_code": ms["machine_code"],
            "machine_name": ms["machine_name"],
            "days": [
                {
                    "day": d_res.target_date.day,
                    "date": d_res.target_date.isoformat(),
                    "utilization_pct": d_res.planned_utilization_pct,
                    "capacity_status": d_res.capacity_status,
                }
                for d_res in ms["daily"]
            ],
        }
        for ms in monthly_summaries
    ]

    return {
        "company_name": settings.COMPANY_NAME,
        "timezone": settings.COMPANY_TIMEZONE,
        "server_time": now_local.isoformat(),
        "server_utc_now": server_utc_now.isoformat(),
        "current_shift": _current_shift_label(db, current_user.company_id, now_local),
        "planning_year": plan_year,
        "planning_month": plan_month,
        "kpis": {
            "total_machines": total_machines,
            "running_machines": running_machines,
            "idle_machines": idle_machines,
            "available_machines": available_machines,
            "maintenance_machines": maintenance_machines,
            "breakdown_machines": breakdown_machines,
            "offline_machines": offline_machines,
            "total_jobs": total_jobs,
            "pending_jobs": pending_jobs,
            "running_jobs": running_jobs,
            "paused_jobs": paused_jobs,
            "urgent_jobs": urgent_jobs,
            "completed_jobs": completed_jobs,
            "total_required_hours": minutes_to_hours(total_req_m),
            "completed_hours": minutes_to_hours(total_comp_m),
            "remaining_hours": minutes_to_hours(total_rem_m),
            "planned_utilization_pct": planned_util,
            "actual_utilization_pct": actual_util,
        },
        "machine_cards": machine_cards,
        "charts": {
            "machine_utilization": [
                {
                    "machine_code": ms["machine_code"],
                    "machine_name": ms["machine_name"],
                    "planned_utilization_pct": ms["planned_utilization_pct"] or 0.0,
                    "actual_utilization_pct": ms["actual_utilization_pct"] or 0.0,
                    "available_hours": ms["available_hours"],
                    "planned_hours": ms["planned_hours"],
                    "actual_hours": ms["actual_hours"],
                }
                for ms in monthly_summaries
            ],
            "required_vs_completed": [
                {
                    "job_number": j.job_number,
                    "tool_name": j.tool_name,
                    "required_hours": minutes_to_hours(j.required_minutes),
                    "completed_hours": minutes_to_hours(j.completed_minutes),
                    "remaining_hours": minutes_to_hours(j.remaining_minutes),
                }
                for j in jobs[:15]
            ],
            "job_status_distribution": [
                {"status": st, "count": sum(1 for j in jobs if j.status == st)}
                for st in ["PENDING", "SCHEDULED", "RUNNING", "PAUSED", "COMPLETED"]
            ],
            "weekly_progress": weekly_progress,
            "daily_capacity_vs_load": daily_chart,
            "machine_heatmap": heatmap,
        },
        "upcoming_deadlines": upcoming_deadlines,
        "overloaded_machines": overloaded_machines,
        "recently_interrupted_jobs": [
            {
                "id": i.id,
                "interruption_type": i.interruption_type,
                "interrupted_job_number": i.interrupted_job.job_number if i.interrupted_job else None,
                "interrupted_tool_name": i.interrupted_job.tool_name if i.interrupted_job else None,
                "interrupting_job_number": i.interrupting_job.job_number if i.interrupting_job else None,
                "reason": i.reason,
                "pre_pause_completed_hours": minutes_to_hours(i.pre_pause_completed_minutes),
                "pre_pause_remaining_hours": minutes_to_hours(i.pre_pause_remaining_minutes),
                "interrupted_at": i.interrupted_at.isoformat(),
                "resumed_at": i.resumed_at.isoformat() if i.resumed_at else None,
            }
            for i in recent_interruptions
        ],
    }


@router.get("/utilization")
def get_utilization_report(
    year: int = Query(..., ge=2020, le=2100),
    month: int = Query(..., ge=1, le=12),
    period: str = Query("monthly"),
    start_date: Optional[date] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    tz = ZoneInfo(settings.COMPANY_TIMEZONE)
    today = datetime.now(tz).date()
    p = period.lower()
    if p == "daily":
        s_date = start_date or today
        e_date = s_date
    elif p == "weekly":
        anchor = start_date or today
        s_date = anchor - timedelta(days=anchor.weekday())
        e_date = s_date + timedelta(days=6)
    else:
        p = "monthly"
        s_date = date(year, month, 1)
        e_date = date(year, month, calendar.monthrange(year, month)[1])

    machines = db.scalars(
        select(Machine)
        .options(joinedload(Machine.category))
        .where(
            Machine.company_id == current_user.company_id,
            Machine.is_active.is_(True),
            Machine.deleted_at.is_(None),
        )
        .order_by(Machine.sort_order, Machine.machine_code)
    ).unique().all()

    machine_rows = []
    overloaded_machines = []
    underutilized_machines = []
    cat_totals = defaultdict(lambda: {"avail": 0, "planned": 0, "actual": 0})
    tot_a = tot_p = tot_act = 0

    ctx = build_capacity_context(db, current_user.company_id, s_date, e_date, settings.COMPANY_TIMEZONE)
    for m in machines:
        s = get_machine_period_summary(db, m, s_date, e_date, settings.COMPANY_TIMEZONE, ctx=ctx)
        tot_a += s["available_minutes"]
        tot_p += s["planned_minutes"]
        tot_act += s["actual_minutes"]
        cat_totals[s["category_name"]]["avail"] += s["available_minutes"]
        cat_totals[s["category_name"]]["planned"] += s["planned_minutes"]
        cat_totals[s["category_name"]]["actual"] += s["actual_minutes"]
        row = {
            "machine_id": s["machine_id"],
            "machine_code": s["machine_code"],
            "machine_name": s["machine_name"],
            "category_name": s["category_name"],
            "specifications": s["specifications"],
            "available_hours": s["available_hours"],
            "planned_hours": s["planned_hours"],
            "actual_hours": s["actual_hours"],
            "balance_hours": s["balance_hours"],
            "planned_utilization_pct": s["planned_utilization_pct"],
            "actual_utilization_pct": s["actual_utilization_pct"],
            "capacity_status": s["capacity_status"],
        }
        machine_rows.append(row)
        if s["balance_minutes"] < 0:
            overloaded_machines.append(row)
        elif s["available_minutes"] > 0 and (s["planned_utilization_pct"] or 0.0) < 50.0:
            underutilized_machines.append(row)

    categories = []
    for cat_name, totals in sorted(cat_totals.items()):
        categories.append(
            {
                "category_name": cat_name,
                "available_hours": minutes_to_hours(totals["avail"]),
                "planned_hours": minutes_to_hours(totals["planned"]),
                "actual_hours": minutes_to_hours(totals["actual"]),
                "balance_hours": minutes_to_hours(compute_balance_minutes(totals["avail"], totals["planned"])),
                "planned_utilization_pct": compute_utilization_pct(totals["planned"], totals["avail"]),
                "actual_utilization_pct": compute_utilization_pct(totals["actual"], totals["avail"]),
            }
        )

    return {
        "year": year,
        "month": month,
        "period": p,
        "start_date": s_date.isoformat(),
        "end_date": e_date.isoformat(),
        "machines": machine_rows,
        "categories": categories,
        "overloaded_machines": overloaded_machines,
        "underutilized_machines": underutilized_machines,
        "overall": {
            "available_hours": minutes_to_hours(tot_a),
            "planned_hours": minutes_to_hours(tot_p),
            "actual_hours": minutes_to_hours(tot_act),
            "balance_hours": minutes_to_hours(compute_balance_minutes(tot_a, tot_p)),
            "planned_utilization_pct": compute_utilization_pct(tot_p, tot_a),
            "actual_utilization_pct": compute_utilization_pct(tot_act, tot_a),
            "overloaded_count": len(overloaded_machines),
            "underutilized_count": len(underutilized_machines),
        },
    }


@router.get("/analytics/reports")
def get_operational_analytics(
    report_type: str = Query("planned_vs_actual"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    machine_id: Optional[int] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    today = datetime.now(tz).date()
    s_date = start_date or today.replace(day=1)
    e_date = end_date or today

    company_m_ids = list(
        db.scalars(select(Machine.id).where(Machine.company_id == current_user.company_id)).all()
    )
    company_j_ids = list(
        db.scalars(select(ToolJob.id).where(ToolJob.company_id == current_user.company_id)).all()
    )

    if report_type == "downtime":
        rows = (
            db.scalars(
                select(MachineDowntime)
                .where(MachineDowntime.machine_id.in_(company_m_ids))
                .order_by(MachineDowntime.start_at.desc())
                .limit(200)
            ).all()
            if company_m_ids
            else []
        )
        return {"report_type": report_type, "rows": [
            {"id": r.id, "machine_id": r.machine_id, "downtime_type": r.downtime_type, "start_at": r.start_at, "end_at": r.end_at, "duration_hours": minutes_to_hours(r.duration_minutes), "reason": r.reason, "is_resolved": r.is_resolved}
            for r in rows
        ]}

    if report_type == "interruptions":
        rows = (
            db.scalars(
                select(JobInterruption)
                .options(joinedload(JobInterruption.interrupted_job), joinedload(JobInterruption.interrupting_job))
                .where(JobInterruption.machine_id.in_(company_m_ids))
                .order_by(JobInterruption.interrupted_at.desc())
                .limit(200)
            ).unique().all()
            if company_m_ids
            else []
        )
        return {"report_type": report_type, "rows": [
            {
                "id": r.id,
                "type": r.interruption_type,
                "interrupted_job": r.interrupted_job.job_number if r.interrupted_job else None,
                "interrupting_job": r.interrupting_job.job_number if r.interrupting_job else None,
                "pre_pause_completed_hours": minutes_to_hours(r.pre_pause_completed_minutes),
                "pre_pause_remaining_hours": minutes_to_hours(r.pre_pause_remaining_minutes),
                "reason": r.reason,
                "interrupted_at": r.interrupted_at,
                "resumed_at": r.resumed_at,
            }
            for r in rows
        ]}

    if report_type == "operator_activity":
        entries = (
            db.scalars(
                select(JobProgressEntry)
                .where(
                    JobProgressEntry.job_id.in_(company_j_ids),
                    JobProgressEntry.work_date >= s_date,
                    JobProgressEntry.work_date <= e_date,
                )
                .order_by(JobProgressEntry.recorded_at.desc())
            ).all()
            if company_j_ids
            else []
        )
        return {"report_type": report_type, "rows": [
            {"id": e.id, "job_id": e.job_id, "machine_id": e.machine_id, "recorded_by_id": e.recorded_by_id, "entry_type": e.entry_type, "hours_delta": minutes_to_hours(e.minutes_delta), "work_date": e.work_date.isoformat(), "reason": e.reason}
            for e in entries
        ]}

    # Default job-centric operational reports: planned_vs_actual, pending, paused, urgent, completed, delays
    stmt = (
        select(ToolJob)
        .options(joinedload(ToolJob.assigned_machine))
        .where(
            ToolJob.company_id == current_user.company_id,
            ToolJob.deleted_at.is_(None),
        )
    )
    if machine_id is not None:
        stmt = stmt.where(ToolJob.assigned_machine_id == machine_id)
    jobs = db.scalars(stmt.order_by(ToolJob.created_at.desc())).unique().all()

    if report_type == "pending":
        jobs = [j for j in jobs if j.status in ("PENDING", "SCHEDULED")]
    elif report_type == "paused":
        jobs = [j for j in jobs if j.status == "PAUSED"]
    elif report_type == "urgent":
        jobs = [j for j in jobs if j.is_urgent]
    elif report_type == "completed":
        jobs = [j for j in jobs if j.status == "COMPLETED"]
    elif report_type == "delays":
        now_dt = datetime.now(timezone.utc)
        jobs = [
            j
            for j in jobs
            if j.delivery_deadline
            and (
                (j.actual_completion_at and _as_utc(j.actual_completion_at) > _as_utc(j.delivery_deadline))
                or (j.status != "COMPLETED" and now_dt > _as_utc(j.delivery_deadline))
            )
        ]

    return {
        "report_type": report_type,
        "rows": [
            {
                "id": j.id,
                "job_number": j.job_number,
                "tool_name": j.tool_name,
                "machine_code": j.assigned_machine.machine_code if j.assigned_machine else None,
                "status": j.status,
                "priority": j.priority,
                "required_hours": minutes_to_hours(j.required_minutes),
                "completed_hours": minutes_to_hours(j.completed_minutes),
                "remaining_hours": minutes_to_hours(j.remaining_minutes),
                "is_overrun": j.is_overrun,
                "overrun_hours": minutes_to_hours(j.overrun_minutes),
                "delivery_deadline": j.delivery_deadline.isoformat() if j.delivery_deadline else None,
            }
            for j in jobs
        ],
    }

