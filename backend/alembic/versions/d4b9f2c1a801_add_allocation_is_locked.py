"""add_allocation_is_locked

Revision ID: d4b9f2c1a801
Revises: ca93751823b7
Create Date: 2026-12-17 21:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d4b9f2c1a801"
down_revision: Union[str, None] = "ca93751823b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("daily_machine_allocations", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("is_locked", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("daily_machine_allocations", schema=None) as batch_op:
        batch_op.drop_column("is_locked")
