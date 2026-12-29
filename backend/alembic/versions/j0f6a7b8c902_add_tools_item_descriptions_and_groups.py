"""add Tools, Item Descriptions, manual Job Item Groups, and nullable tool_jobs FKs

Revision ID: j0f6a7b8c902
Revises: i9e5f6a7b801
Create Date: 2026-12-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "j0f6a7b8c902"
down_revision: Union[str, None] = "i9e5f6a7b801"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INITIAL_TOOL = "Draw"
INITIAL_DESCRIPTIONS = (
    "Lower casting",
    "Upper casting",
    "Blank holder",
    "Lower buck",
    "Upper buck",
    "Lower die with D2",
    "Upper die with D2",
    "Blank holder with D2",
)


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

    if not _has_table(bind, "catalog_tools"):
        op.create_table(
            "catalog_tools",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("normalized_name", sa.String(length=120), nullable=False),
            sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("company_id", "normalized_name", name="uq_catalog_tool_company_norm"),
        )
        op.create_index("ix_catalog_tools_company_id", "catalog_tools", ["company_id"])
        op.create_index("ix_catalog_tools_normalized_name", "catalog_tools", ["normalized_name"])

    if not _has_table(bind, "catalog_item_descriptions"):
        op.create_table(
            "catalog_item_descriptions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
            sa.Column("tool_id", sa.Integer(), sa.ForeignKey("catalog_tools.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("normalized_name", sa.String(length=120), nullable=False),
            sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("company_id", "tool_id", "normalized_name", name="uq_catalog_item_desc_tool_norm"),
        )
        op.create_index("ix_catalog_item_descriptions_company_id", "catalog_item_descriptions", ["company_id"])
        op.create_index("ix_catalog_item_descriptions_tool_id", "catalog_item_descriptions", ["tool_id"])
        op.create_index("ix_catalog_item_descriptions_normalized_name", "catalog_item_descriptions", ["normalized_name"])

    if not _has_table(bind, "job_item_groups"):
        op.create_table(
            "job_item_groups",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
            sa.Column("job_order_no", sa.String(length=64), nullable=False),
            sa.Column("normalized_job_order_no", sa.String(length=64), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("normalized_name", sa.String(length=120), nullable=False),
            sa.Column("created_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint(
                "company_id",
                "normalized_job_order_no",
                "normalized_name",
                name="uq_job_item_group_order_norm",
            ),
        )
        op.create_index("ix_job_item_groups_company_id", "job_item_groups", ["company_id"])
        op.create_index("ix_job_item_groups_normalized_job_order_no", "job_item_groups", ["normalized_job_order_no"])
        op.create_index("ix_job_item_groups_normalized_name", "job_item_groups", ["normalized_name"])

    if not _has_table(bind, "job_item_group_members"):
        op.create_table(
            "job_item_group_members",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
            sa.Column("group_id", sa.Integer(), sa.ForeignKey("job_item_groups.id", ondelete="CASCADE"), nullable=False),
            sa.Column("job_id", sa.Integer(), sa.ForeignKey("tool_jobs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("group_id", "job_id", name="uq_job_item_group_member"),
        )
        op.create_index("ix_job_item_group_members_company_id", "job_item_group_members", ["company_id"])
        op.create_index("ix_job_item_group_members_group_id", "job_item_group_members", ["group_id"])
        op.create_index("ix_job_item_group_members_job_id", "job_item_group_members", ["job_id"])

    # Nullable optional FKs on tool_jobs (all historical jobs stay valid!)
    job_cols = _col_names(bind, "tool_jobs")
    with op.batch_alter_table("tool_jobs") as batch:
        if "catalog_tool_id" not in job_cols:
            batch.add_column(sa.Column("catalog_tool_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(
                "fk_tool_jobs_catalog_tool_id",
                "catalog_tools",
                ["catalog_tool_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if "catalog_item_description_id" not in job_cols:
            batch.add_column(sa.Column("catalog_item_description_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(
                "fk_tool_jobs_catalog_item_desc_id",
                "catalog_item_descriptions",
                ["catalog_item_description_id"],
                ["id"],
                ondelete="SET NULL",
            )

    job_idxs = _index_names(bind, "tool_jobs")
    for idx_name, col_name in (
        ("ix_tool_jobs_catalog_tool_id", "catalog_tool_id"),
        ("ix_tool_jobs_catalog_item_description_id", "catalog_item_description_id"),
    ):
        if idx_name not in job_idxs:
            op.create_index(idx_name, "tool_jobs", [col_name])

    # Seed ONLY Tool 'Draw' and its exact 8 descriptions for DEFAULT workspace (NO pre-created groups!)
    default_cid = bind.execute(sa.text("SELECT id FROM companies WHERE code = 'DEFAULT'")).scalar()
    if default_cid is not None:
        t_norm = INITIAL_TOOL.lower()
        t_id = bind.execute(
            sa.text("SELECT id FROM catalog_tools WHERE company_id = :c AND normalized_name = :n"),
            {"c": default_cid, "n": t_norm},
        ).scalar()
        if t_id is None:
            bind.execute(
                sa.text(
                    "INSERT INTO catalog_tools (company_id, name, normalized_name, created_at, updated_at) "
                    "VALUES (:c, :name, :n, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {"c": default_cid, "name": INITIAL_TOOL, "n": t_norm},
            )
            t_id = bind.execute(
                sa.text("SELECT id FROM catalog_tools WHERE company_id = :c AND normalized_name = :n"),
                {"c": default_cid, "n": t_norm},
            ).scalar()

        for d_name in INITIAL_DESCRIPTIONS:
            d_norm = d_name.lower()
            exists = bind.execute(
                sa.text(
                    "SELECT id FROM catalog_item_descriptions "
                    "WHERE company_id = :c AND tool_id = :t AND normalized_name = :n"
                ),
                {"c": default_cid, "t": t_id, "n": d_norm},
            ).scalar()
            if exists is None:
                bind.execute(
                    sa.text(
                        "INSERT INTO catalog_item_descriptions (company_id, tool_id, name, normalized_name, created_at, updated_at) "
                        "VALUES (:c, :t, :name, :n, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    ),
                    {"c": default_cid, "t": t_id, "name": d_name, "n": d_norm},
                )


def downgrade() -> None:
    bind = op.get_bind()
    job_idxs = _index_names(bind, "tool_jobs")
    for idx_name in ("ix_tool_jobs_catalog_item_description_id", "ix_tool_jobs_catalog_tool_id"):
        if idx_name in job_idxs:
            op.drop_index(idx_name, table_name="tool_jobs")

    job_cols = _col_names(bind, "tool_jobs")
    with op.batch_alter_table("tool_jobs") as batch:
        if "catalog_item_description_id" in job_cols:
            batch.drop_constraint("fk_tool_jobs_catalog_item_desc_id", type_="foreignkey")
            batch.drop_column("catalog_item_description_id")
        if "catalog_tool_id" in job_cols:
            batch.drop_constraint("fk_tool_jobs_catalog_tool_id", type_="foreignkey")
            batch.drop_column("catalog_tool_id")

    for tbl in ("job_item_group_members", "job_item_groups", "catalog_item_descriptions", "catalog_tools"):
        if _has_table(bind, tbl):
            op.drop_table(tbl)
