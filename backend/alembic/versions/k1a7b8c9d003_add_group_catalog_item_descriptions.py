"""add catalog_tool_id to job_item_groups and job_item_group_descriptions table

Revision ID: k1a7b8c9d003
Revises: j0f6a7b8c902
Create Date: 2026-12-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "k1a7b8c9d003"
down_revision: Union[str, None] = "j0f6a7b8c902"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(bind, table: str) -> bool:
    return table in sa.inspect(bind).get_table_names()


def _col_names(bind, table: str) -> set[str]:
    insp = sa.inspect(bind)
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def _index_names(bind, table: str) -> set[str]:
    insp = sa.inspect(bind)
    if table not in insp.get_table_names():
        return set()
    return {i["name"] for i in insp.get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()

    # Nullable FK on job_item_groups so all historical groups remain valid
    grp_cols = _col_names(bind, "job_item_groups")
    with op.batch_alter_table("job_item_groups") as batch:
        if "catalog_tool_id" not in grp_cols:
            batch.add_column(sa.Column("catalog_tool_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(
                "fk_job_item_groups_catalog_tool_id",
                "catalog_tools",
                ["catalog_tool_id"],
                ["id"],
                ondelete="SET NULL",
            )

    grp_idxs = _index_names(bind, "job_item_groups")
    if "ix_job_item_groups_catalog_tool_id" not in grp_idxs:
        op.create_index("ix_job_item_groups_catalog_tool_id", "job_item_groups", ["catalog_tool_id"])

    # Store group definitions using catalog item description IDs (while keeping job_item_group_members intact)
    if not _has_table(bind, "job_item_group_descriptions"):
        op.create_table(
            "job_item_group_descriptions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
            sa.Column("group_id", sa.Integer(), sa.ForeignKey("job_item_groups.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "catalog_item_description_id",
                sa.Integer(),
                sa.ForeignKey("catalog_item_descriptions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("group_id", "catalog_item_description_id", name="uq_job_item_group_description"),
        )
        op.create_index("ix_job_item_group_descriptions_company_id", "job_item_group_descriptions", ["company_id"])
        op.create_index("ix_job_item_group_descriptions_group_id", "job_item_group_descriptions", ["group_id"])
        op.create_index(
            "ix_job_item_group_descriptions_catalog_item_description_id",
            "job_item_group_descriptions",
            ["catalog_item_description_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()

    if _has_table(bind, "job_item_group_descriptions"):
        op.drop_table("job_item_group_descriptions")

    grp_idxs = _index_names(bind, "job_item_groups")
    if "ix_job_item_groups_catalog_tool_id" in grp_idxs:
        op.drop_index("ix_job_item_groups_catalog_tool_id", table_name="job_item_groups")

    grp_cols = _col_names(bind, "job_item_groups")
    with op.batch_alter_table("job_item_groups") as batch:
        if "catalog_tool_id" in grp_cols:
            batch.drop_constraint("fk_job_item_groups_catalog_tool_id", type_="foreignkey")
            batch.drop_column("catalog_tool_id")
