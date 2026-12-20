from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin, utcnow


class SyncClient(Base, TimestampMixin):
    __tablename__ = "sync_clients"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    client_name: Mapped[str] = mapped_column(String(120), nullable=False)
    device_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    token_prefix: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    workbook_path_hint: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class SyncOperationLog(Base):
    __tablename__ = "sync_operation_logs"
    __table_args__ = (UniqueConstraint("sync_client_id", "idempotency_key", name="uq_sync_client_idem_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sync_client_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sync_clients.id", ondelete="SET NULL"), nullable=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)  # PUSH, PULL
    file_checksum: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="SUCCESS", nullable=False)
    summary_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    response_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class SyncConflict(Base, TimestampMixin):
    __tablename__ = "sync_conflicts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    sync_client_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sync_clients.id", ondelete="SET NULL"), nullable=True, index=True)
    job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("tool_jobs.id", ondelete="SET NULL"), nullable=True, index=True)
    job_order_no: Mapped[str] = mapped_column(String(64), nullable=False)
    item_no: Mapped[str] = mapped_column(String(64), nullable=False)
    local_payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    server_payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    conflicting_fields_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False, index=True)
    resolution_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    job = relationship("ToolJob")


class SyncDeletedJob(Base):
    """Tombstone markers preventing stale offline Excel rows from recreating deleted jobs."""

    __tablename__ = "sync_deleted_jobs"
    __table_args__ = (
        UniqueConstraint("company_id", "job_order_no", "item_no", name="uq_sync_deleted_order_item"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    job_order_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    item_no: Mapped[str] = mapped_column(String(64), nullable=False)
    job_number: Mapped[str] = mapped_column(String(64), nullable=False)
    deleted_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    deleted_source: Mapped[str] = mapped_column(String(32), default="WEBSITE", nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    server_snapshot_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
