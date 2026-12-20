"""add_deletion_and_tombstone_support

Revision ID: g7c3d4e5f601
Revises: f6b2c3d4e501
Create Date: 2026-12-20 20:35:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "g7c3d4e5f601"
down_revision: Union[str, None] = "f6b2c3d4e501"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("machine_categories", schema=None) as batch_op:
        batch_op.add_column(sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_machine_categories_deleted_at", ["deleted_at"])

    with op.batch_alter_table("machines", schema=None) as batch_op:
        batch_op.add_column(sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_machines_deleted_at", ["deleted_at"])

    with op.batch_alter_table("tool_jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_tool_jobs_deleted_at", ["deleted_at"])

    op.create_table(
        "sync_deleted_jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("job_order_no", sa.String(length=64), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("job_number", sa.String(length=64), nullable=False),
        sa.Column("deleted_revision", sa.Integer(), nullable=False),
        sa.Column("deleted_source", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("server_snapshot_json", sa.Text(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "job_order_no", "item_no", name="uq_sync_deleted_order_item"),
    )
    op.create_index("ix_sync_deleted_jobs_company_id", "sync_deleted_jobs", ["company_id"])
    op.create_index("ix_sync_deleted_jobs_job_order_no", "sync_deleted_jobs", ["job_order_no"])
    op.create_index("ix_sync_deleted_jobs_deleted_at", "sync_deleted_jobs", ["deleted_at"])


def downgrade() -> None:
    op.drop_index("ix_sync_deleted_jobs_deleted_at", table_name="sync_deleted_jobs")
    op.drop_index("ix_sync_deleted_jobs_job_order_no", table_name="sync_deleted_jobs")
    op.drop_index("ix_sync_deleted_jobs_company_id", table_name="sync_deleted_jobs")
    op.drop_table("sync_deleted_jobs")

    with op.batch_alter_table("tool_jobs", schema=None) as batch_op:
        batch_op.drop_index("ix_tool_jobs_deleted_at")
        batch_op.drop_column("deleted_at")

    with op.batch_alter_table("machines", schema=None) as batch_op:
        batch_op.drop_index("ix_machines_deleted_at")
        batch_op.drop_column("deleted_at")

    with op.batch_alter_table("machine_categories", schema=None) as batch_op:
        batch_op.drop_index("ix_machine_categories_deleted_at")
        batch_op.drop_column("deleted_at")
