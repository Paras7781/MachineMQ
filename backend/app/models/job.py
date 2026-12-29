from datetime import date, datetime
from typing import List, Optional
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    inspect as sa_inspect,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin, utcnow


class ToolJob(Base, TimestampMixin):
    __tablename__ = "tool_jobs"
    __table_args__ = (
        UniqueConstraint("company_id", "job_number", name="uq_company_job_number"),
        CheckConstraint("required_minutes >= 0", name="ck_job_required_nonneg"),
        CheckConstraint("completed_minutes >= 0", name="ck_job_completed_nonneg"),
        CheckConstraint("remaining_minutes >= 0", name="ck_job_remaining_nonneg"),
        CheckConstraint("setup_minutes >= 0", name="ck_job_setup_nonneg"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    job_number: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    serial_number: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    job_order_no: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    item_no: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    tool_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    tool_number: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    customer_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    project_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    operation_type: Mapped[str] = mapped_column(String(100), default="General machining", nullable=False)
    catalog_tool_id: Mapped[Optional[int]] = mapped_column(ForeignKey("catalog_tools.id", ondelete="SET NULL"), nullable=True, index=True)
    catalog_item_description_id: Mapped[Optional[int]] = mapped_column(ForeignKey("catalog_item_descriptions.id", ondelete="SET NULL"), nullable=True, index=True)
    sync_revision: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"), nullable=False)
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    required_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    completed_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    remaining_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    setup_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_overrun: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    overrun_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    assigned_machine_id: Mapped[Optional[int]] = mapped_column(ForeignKey("machines.id"), nullable=True, index=True)
    assigned_operator_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    priority: Mapped[str] = mapped_column(String(24), default="NORMAL", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False, index=True)

    planned_start_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    planned_completion_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    actual_start_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    actual_completion_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_deadline: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    awaiting_resume: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_urgent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    assigned_machine = relationship("Machine", foreign_keys=[assigned_machine_id])
    assigned_operator = relationship("User", foreign_keys=[assigned_operator_id])
    created_by = relationship("User", foreign_keys=[created_by_id])
    catalog_tool = relationship("CatalogTool", foreign_keys=[catalog_tool_id])
    catalog_item_description = relationship("CatalogItemDescription", foreign_keys=[catalog_item_description_id])
    operations: Mapped[List["JobOperation"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    compatible_machines: Mapped[List["JobMachineCompatibility"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class JobOperation(Base, TimestampMixin):
    __tablename__ = "job_operations"
    __table_args__ = (UniqueConstraint("job_id", "sequence_no", name="uq_job_operation_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("tool_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    operation_name: Mapped[str] = mapped_column(String(120), nullable=False)
    operation_type: Mapped[str] = mapped_column(String(100), nullable=False)
    required_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    completed_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)

    job: Mapped["ToolJob"] = relationship(back_populates="operations")


class JobMachineCompatibility(Base):
    __tablename__ = "job_machine_compatibility"
    __table_args__ = (UniqueConstraint("job_id", "machine_id", name="uq_job_compatible_machine"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("tool_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), nullable=False, index=True)

    job: Mapped["ToolJob"] = relationship(back_populates="compatible_machines")
    machine = relationship("Machine")


class MachineJobQueue(Base, TimestampMixin):
    __tablename__ = "machine_job_queue"
    __table_args__ = (
        UniqueConstraint("machine_id", "job_id", name="uq_machine_queue_job"),
        Index("ix_machine_queue_order", "machine_id", "queue_position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[int] = mapped_column(ForeignKey("tool_jobs.id", ondelete="CASCADE"), nullable=False)
    queue_position: Mapped[int] = mapped_column(Integer, nullable=False)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    machine = relationship("Machine")
    job = relationship("ToolJob")


class JobScheduleSegment(Base, TimestampMixin):
    __tablename__ = "job_schedule_segments"
    __table_args__ = (Index("ix_segment_machine_window", "machine_id", "start_at", "end_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("tool_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), nullable=False)
    segment_type: Mapped[str] = mapped_column(String(24), nullable=False)  # PLANNED, SETUP, EXECUTION, PAUSED, URGENT, COMPLETED
    segment_order: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    planned_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    actual_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_actual: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    job = relationship("ToolJob")
    machine = relationship("Machine")


class DailyMachineAllocation(Base, TimestampMixin):
    __tablename__ = "daily_machine_allocations"
    __table_args__ = (
        UniqueConstraint("machine_id", "job_id", "allocation_date", name="uq_daily_machine_job_alloc"),
        CheckConstraint("planned_minutes >= 0", name="ck_alloc_planned_nonneg"),
        Index("ix_daily_alloc_date_machine", "allocation_date", "machine_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[int] = mapped_column(ForeignKey("tool_jobs.id", ondelete="CASCADE"), nullable=False)
    allocation_date: Mapped[date] = mapped_column(Date, nullable=False)
    planned_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    overload_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    overload_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)

    machine = relationship("Machine")
    job = relationship("ToolJob")


class JobExecutionSession(Base, TimestampMixin):
    __tablename__ = "job_execution_sessions"
    __table_args__ = (
        CheckConstraint("actual_machining_minutes >= 0", name="ck_session_actual_nonneg"),
        CheckConstraint("setup_minutes >= 0", name="ck_session_setup_nonneg"),
        CheckConstraint("elapsed_seconds >= 0", name="ck_session_elapsed_nonneg"),
        Index(
            "uq_active_session_per_machine",
            "machine_id",
            unique=True,
            sqlite_where=text("session_status IN ('ACTIVE', 'SETUP')"),
            postgresql_where=text("session_status IN ('ACTIVE', 'SETUP')"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("tool_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), nullable=False, index=True)
    operator_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    stopped_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    actual_machining_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    setup_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    elapsed_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    session_status: Mapped[str] = mapped_column(String(24), default="ACTIVE", nullable=False, index=True)
    pause_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    safe_stop_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    job = relationship("ToolJob")
    machine = relationship("Machine")
    operator = relationship("User", foreign_keys=[operator_id])


class JobInterruption(Base, TimestampMixin):
    __tablename__ = "job_interruptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), nullable=False, index=True)
    interrupted_job_id: Mapped[int] = mapped_column(ForeignKey("tool_jobs.id"), nullable=False, index=True)
    interrupted_session_id: Mapped[Optional[int]] = mapped_column(ForeignKey("job_execution_sessions.id"), nullable=True)
    interrupting_job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("tool_jobs.id"), nullable=True, index=True)
    parent_interruption_id: Mapped[Optional[int]] = mapped_column(ForeignKey("job_interruptions.id"), nullable=True)

    interruption_type: Mapped[str] = mapped_column(String(32), nullable=False)  # URGENT_JOB, BREAKDOWN, SHIFT_END, MANUAL_PAUSE
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    pre_pause_completed_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    pre_pause_remaining_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    safe_stop_confirmed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    interrupted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    resumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    initiated_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    reschedule_summary_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    interrupted_job = relationship("ToolJob", foreign_keys=[interrupted_job_id])
    interrupting_job = relationship("ToolJob", foreign_keys=[interrupting_job_id])


class JobStatusHistory(Base):
    __tablename__ = "job_status_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("tool_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    from_status: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    changed_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class JobProgressEntry(Base):
    __tablename__ = "job_progress_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("tool_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id: Mapped[Optional[int]] = mapped_column(ForeignKey("job_execution_sessions.id"), nullable=True)
    machine_id: Mapped[Optional[int]] = mapped_column(ForeignKey("machines.id"), nullable=True, index=True)
    recorded_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    entry_type: Mapped[str] = mapped_column(String(24), default="PROGRESS", nullable=False)  # PROGRESS, CORRECTION, IMPORT
    minutes_delta: Mapped[int] = mapped_column(Integer, nullable=False)
    cumulative_completed_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


_SYNC_TRACKED_JOB_FIELDS = (
    "job_order_no",
    "item_no",
    "tool_name",
    "required_minutes",
    "completed_minutes",
    "status",
    "assigned_machine_id",
)


@event.listens_for(ToolJob, "before_update")
def _auto_bump_job_sync_revision(_mapper, _connection, target: ToolJob) -> None:
    insp = sa_inspect(target)
    if insp.attrs.sync_revision.history.has_changes():
        return
    if any(getattr(insp.attrs, field).history.has_changes() for field in _SYNC_TRACKED_JOB_FIELDS):
        target.sync_revision = int(target.sync_revision or 1) + 1

