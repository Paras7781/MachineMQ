"""add multi-tenant licensing, auth_sessions, and company_id scoping

Revision ID: h8d4e5f6a701
Revises: g7c3d4e5f601
Create Date: 2026-12-21
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "h8d4e5f6a701"
down_revision: Union[str, None] = "g7c3d4e5f601"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col_names(bind, table: str) -> set[str]:
    insp = sa.inspect(bind)
    if table not in insp.get_table_names():
        return set()
    return {c["name"] for c in insp.get_columns(table)}


def _has_table(bind, table: str) -> bool:
    return table in sa.inspect(bind).get_table_names()


def _index_names(bind, table: str) -> set[str]:
    insp = sa.inspect(bind)
    if table not in insp.get_table_names():
        return set()
    return {i["name"] for i in insp.get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    # 1. Extend companies with commercial license & lifecycle metadata
    company_cols = _col_names(bind, "companies")
    add_company_cols = [
        ("license_type", sa.Column("license_type", sa.String(length=24), nullable=False, server_default="PURCHASED")),
        ("license_status", sa.Column("license_status", sa.String(length=24), nullable=False, server_default="ACTIVE")),
        ("is_lifetime", sa.Column("is_lifetime", sa.Boolean(), nullable=False, server_default=sa.text("true"))),
        ("trial_started_at", sa.Column("trial_started_at", sa.DateTime(timezone=True), nullable=True)),
        ("license_starts_at", sa.Column("license_starts_at", sa.DateTime(timezone=True), nullable=True)),
        ("expires_at", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True)),
        ("suspended_at", sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True)),
        ("suspension_reason", sa.Column("suspension_reason", sa.Text(), nullable=True)),
        ("contact_name", sa.Column("contact_name", sa.String(length=150), nullable=True)),
        ("contact_email", sa.Column("contact_email", sa.String(length=200), nullable=True)),
        ("contact_phone", sa.Column("contact_phone", sa.String(length=64), nullable=True)),
        ("retention_days", sa.Column("retention_days", sa.Integer(), nullable=False, server_default="90")),
        ("max_machines", sa.Column("max_machines", sa.Integer(), nullable=True)),
        ("notes", sa.Column("notes", sa.Text(), nullable=True)),
        ("last_activity_at", sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=True)),
    ]
    with op.batch_alter_table("companies") as batch:
        for name, col in add_company_cols:
            if name not in company_cols:
                batch.add_column(col)

    comp_idx = _index_names(bind, "companies")
    if "ix_companies_license_status" not in comp_idx:
        op.create_index("ix_companies_license_status", "companies", ["license_status"])
    if "ix_companies_expires_at" not in comp_idx:
        op.create_index("ix_companies_expires_at", "companies", ["expires_at"])

    # 2. Add is_super_admin flag on users
    user_cols = _col_names(bind, "users")
    if "is_super_admin" not in user_cols:
        with op.batch_alter_table("users") as batch:
            batch.add_column(
                sa.Column("is_super_admin", sa.Boolean(), nullable=False, server_default=sa.text("false"))
            )
    user_idx = _index_names(bind, "users")
    if "ix_users_is_super_admin" not in user_idx:
        op.create_index("ix_users_is_super_admin", "users", ["is_super_admin"])

    # 3. Create server-authoritative auth_sessions table
    if not _has_table(bind, "auth_sessions"):
        op.create_table(
            "auth_sessions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("token_hash", sa.String(length=128), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=True),
            sa.Column("is_super_admin", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ip_address", sa.String(length=64), nullable=True),
            sa.Column("user_agent", sa.String(length=300), nullable=True),
        )
        op.create_index("ix_auth_sessions_token_hash", "auth_sessions", ["token_hash"], unique=True)
        op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
        op.create_index("ix_auth_sessions_company_id", "auth_sessions", ["company_id"])
        op.create_index("ix_auth_sessions_is_super_admin", "auth_sessions", ["is_super_admin"])
        op.create_index("ix_auth_sessions_expires_at", "auth_sessions", ["expires_at"])
        op.create_index("ix_auth_sessions_revoked_at", "auth_sessions", ["revoked_at"])

    # 4. Find existing DEFAULT company id (to backfill every existing production row!)
    default_company_id = bind.execute(
        sa.text("SELECT id FROM companies WHERE code = 'DEFAULT' LIMIT 1")
    ).scalar()

    scoped_tables = [
        ("notifications", "CASCADE"),
        ("audit_logs", "SET NULL"),
        ("realtime_events", "CASCADE"),
        ("report_templates", "CASCADE"),
        ("report_generation_jobs", "CASCADE"),
        ("generated_reports", "CASCADE"),
        ("import_batches", "CASCADE"),
    ]
    for tbl, ondel in scoped_tables:
        if not _has_table(bind, tbl):
            continue
        cols = _col_names(bind, tbl)
        if "company_id" not in cols:
            if dialect == "postgresql":
                op.add_column(
                    tbl,
                    sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", name=f"fk_{tbl}_company_id", ondelete=ondel), nullable=True),
                )
            else:
                op.add_column(tbl, sa.Column("company_id", sa.Integer(), nullable=True))
        idx = _index_names(bind, tbl)
        idx_name = f"ix_{tbl}_company_id"
        if idx_name not in idx:
            op.create_index(idx_name, tbl, ["company_id"])
        if default_company_id is not None:
            bind.execute(
                sa.text(f"UPDATE {tbl} SET company_id = :cid WHERE company_id IS NULL"),
                {"cid": int(default_company_id)},
            )

    # 5. application_settings: add company_id & replace global unique(key) with unique(company_id, key)
    if _has_table(bind, "application_settings"):
        cols = _col_names(bind, "application_settings")
        if "company_id" not in cols:
            if dialect == "postgresql":
                # Drop old unique index on key if present
                for idx_info in sa.inspect(bind).get_indexes("application_settings"):
                    if idx_info.get("unique") and idx_info.get("column_names") == ["key"]:
                        op.drop_index(idx_info["name"], table_name="application_settings")
                for uq in sa.inspect(bind).get_unique_constraints("application_settings"):
                    if uq.get("column_names") == ["key"] and uq.get("name"):
                        op.drop_constraint(uq["name"], "application_settings", type_="unique")
                op.add_column(
                    "application_settings",
                    sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=True),
                )
                op.create_index("ix_application_settings_company_id", "application_settings", ["company_id"])
                op.create_index("ix_application_settings_key", "application_settings", ["key"], unique=False) if "ix_application_settings_key" not in _index_names(bind, "application_settings") else None
                op.create_unique_constraint("uq_company_setting_key", "application_settings", ["company_id", "key"])
            else:
                op.add_column("application_settings", sa.Column("company_id", sa.Integer(), nullable=True))
                idx = _index_names(bind, "application_settings")
                if "ix_application_settings_company_id" not in idx:
                    op.create_index("ix_application_settings_company_id", "application_settings", ["company_id"])
                # Replace unique index on key with composite unique index (company_id, key) for SQLite
                for idx_info in sa.inspect(bind).get_indexes("application_settings"):
                    if idx_info.get("unique") and idx_info.get("column_names") == ["key"]:
                        op.drop_index(idx_info["name"], table_name="application_settings")
                if "uq_company_setting_key" not in _index_names(bind, "application_settings"):
                    op.create_index("uq_company_setting_key", "application_settings", ["company_id", "key"], unique=True)
        if default_company_id is not None:
            bind.execute(
                sa.text("UPDATE application_settings SET company_id = :cid WHERE company_id IS NULL"),
                {"cid": int(default_company_id)},
            )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind, "application_settings"):
        with op.batch_alter_table("application_settings") as batch:
            try:
                batch.drop_constraint("uq_company_setting_key", type_="unique")
            except Exception:
                pass
            if "company_id" in _col_names(bind, "application_settings"):
                batch.drop_column("company_id")

    for tbl in (
        "import_batches",
        "generated_reports",
        "report_generation_jobs",
        "report_templates",
        "realtime_events",
        "audit_logs",
        "notifications",
    ):
        if _has_table(bind, tbl) and "company_id" in _col_names(bind, tbl):
            with op.batch_alter_table(tbl) as batch:
                batch.drop_column("company_id")

    if _has_table(bind, "auth_sessions"):
        op.drop_table("auth_sessions")

    if _has_table(bind, "users") and "is_super_admin" in _col_names(bind, "users"):
        with op.batch_alter_table("users") as batch:
            batch.drop_column("is_super_admin")

    company_cols = _col_names(bind, "companies")
    with op.batch_alter_table("companies") as batch:
        for name in (
            "last_activity_at",
            "notes",
            "max_machines",
            "retention_days",
            "contact_phone",
            "contact_email",
            "contact_name",
            "suspension_reason",
            "suspended_at",
            "expires_at",
            "license_starts_at",
            "trial_started_at",
            "is_lifetime",
            "license_status",
            "license_type",
        ):
            if name in company_cols:
                batch.drop_column(name)
