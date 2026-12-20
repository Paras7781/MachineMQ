"""add_machine_families

Revision ID: e5a1b2c3d401
Revises: d4b9f2c1a801
Create Date: 2026-12-20 17:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e5a1b2c3d401"
down_revision: Union[str, None] = "d4b9f2c1a801"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "machine_families",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("code_prefix", sa.String(length=24), nullable=False),
        sa.Column("name_prefix", sa.String(length=120), nullable=False),
        sa.Column("next_sequence", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "code_prefix", name="uq_machine_family_prefix"),
        sa.UniqueConstraint("company_id", "name", name="uq_machine_family_name"),
    )
    op.create_index("ix_machine_families_company_id", "machine_families", ["company_id"])

    with op.batch_alter_table("machines", schema=None) as batch_op:
        batch_op.add_column(sa.Column("machine_family_id", sa.Integer(), nullable=True))
        batch_op.create_index("ix_machines_machine_family_id", ["machine_family_id"])
        batch_op.create_foreign_key(
            "fk_machines_machine_family_id",
            "machine_families",
            ["machine_family_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("machines", schema=None) as batch_op:
        batch_op.drop_constraint("fk_machines_machine_family_id", type_="foreignkey")
        batch_op.drop_index("ix_machines_machine_family_id")
        batch_op.drop_column("machine_family_id")

    op.drop_index("ix_machine_families_company_id", table_name="machine_families")
    op.drop_table("machine_families")
