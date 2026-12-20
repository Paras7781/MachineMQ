"""add_client_format_and_sync_tables

Revision ID: f6b2c3d4e501
Revises: e5a1b2c3d401
Create Date: 2026-12-20 17:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f6b2c3d4e501"
down_revision: Union[str, None] = "e5a1b2c3d401"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("tool_jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("job_order_no", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("item_no", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("sync_revision", sa.Integer(), server_default=sa.text("1"), nullable=False))
        batch_op.add_column(sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_tool_jobs_job_order_no", ["job_order_no"])
        batch_op.create_index("ix_tool_jobs_item_no", ["item_no"])

    op.create_table(
        "sync_clients",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("client_name", sa.String(length=120), nullable=False),
        sa.Column("device_name", sa.String(length=120), nullable=True),
        sa.Column("token_prefix", sa.String(length=24), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("workbook_path_hint", sa.String(length=500), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sync_status", sa.String(length=32), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_sync_clients_company_id", "sync_clients", ["company_id"])
    op.create_index("ix_sync_clients_token_prefix", "sync_clients", ["token_prefix"])
    op.create_index("ix_sync_clients_is_active", "sync_clients", ["is_active"])

    op.create_table(
        "sync_operation_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("sync_client_id", sa.Integer(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("file_checksum", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("summary_json", sa.Text(), nullable=True),
        sa.Column("response_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["sync_client_id"], ["sync_clients.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sync_client_id", "idempotency_key", name="uq_sync_client_idem_key"),
    )
    op.create_index("ix_sync_operation_logs_sync_client_id", "sync_operation_logs", ["sync_client_id"])
    op.create_index("ix_sync_operation_logs_created_at", "sync_operation_logs", ["created_at"])

    op.create_table(
        "sync_conflicts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("sync_client_id", sa.Integer(), nullable=True),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("job_order_no", sa.String(length=64), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("local_payload_json", sa.Text(), nullable=False),
        sa.Column("server_payload_json", sa.Text(), nullable=False),
        sa.Column("conflicting_fields_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.ForeignKeyConstraint(["job_id"], ["tool_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["sync_client_id"], ["sync_clients.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sync_conflicts_company_id", "sync_conflicts", ["company_id"])
    op.create_index("ix_sync_conflicts_sync_client_id", "sync_conflicts", ["sync_client_id"])
    op.create_index("ix_sync_conflicts_job_id", "sync_conflicts", ["job_id"])
    op.create_index("ix_sync_conflicts_status", "sync_conflicts", ["status"])


def downgrade() -> None:
    op.drop_index("ix_sync_conflicts_status", table_name="sync_conflicts")
    op.drop_index("ix_sync_conflicts_job_id", table_name="sync_conflicts")
    op.drop_index("ix_sync_conflicts_sync_client_id", table_name="sync_conflicts")
    op.drop_index("ix_sync_conflicts_company_id", table_name="sync_conflicts")
    op.drop_table("sync_conflicts")

    op.drop_index("ix_sync_operation_logs_created_at", table_name="sync_operation_logs")
    op.drop_index("ix_sync_operation_logs_sync_client_id", table_name="sync_operation_logs")
    op.drop_table("sync_operation_logs")

    op.drop_index("ix_sync_clients_is_active", table_name="sync_clients")
    op.drop_index("ix_sync_clients_token_prefix", table_name="sync_clients")
    op.drop_index("ix_sync_clients_company_id", table_name="sync_clients")
    op.drop_table("sync_clients")

    with op.batch_alter_table("tool_jobs", schema=None) as batch_op:
        batch_op.drop_index("ix_tool_jobs_item_no")
        batch_op.drop_index("ix_tool_jobs_job_order_no")
        batch_op.drop_column("last_synced_at")
        batch_op.drop_column("sync_revision")
        batch_op.drop_column("item_no")
        batch_op.drop_column("job_order_no")
