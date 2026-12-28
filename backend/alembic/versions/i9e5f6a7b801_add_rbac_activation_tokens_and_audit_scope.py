"""add RBAC role/activation fields, account_tokens table, and audit_scope separation

Revision ID: i9e5f6a7b801
Revises: h8d4e5f6a701
Create Date: 2026-12-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "i9e5f6a7b801"
down_revision: Union[str, None] = "h8d4e5f6a701"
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

    # 1. Extend users with RBAC role & email activation lifecycle (existing users stay ACTIVE / CLIENT_ADMIN)
    user_cols = _col_names(bind, "users")
    new_user_cols = [
        ("role", sa.Column("role", sa.String(length=32), nullable=False, server_default="CLIENT_ADMIN")),
        ("activation_status", sa.Column("activation_status", sa.String(length=32), nullable=False, server_default="ACTIVE")),
        ("email_verified_at", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True)),
        ("pending_email", sa.Column("pending_email", sa.String(length=200), nullable=True)),
        ("activated_at", sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True)),
        ("deactivated_at", sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True)),
    ]
    with op.batch_alter_table("users") as batch:
        for col_name, col_def in new_user_cols:
            if col_name not in user_cols:
                batch.add_column(col_def)

    u_idxs = _index_names(bind, "users")
    if "ix_users_role" not in u_idxs:
        op.create_index("ix_users_role", "users", ["role"])
    if "ix_users_activation_status" not in u_idxs:
        op.create_index("ix_users_activation_status", "users", ["activation_status"])

    # Backfill existing Super Admin & Client Admin roles safely
    op.execute("UPDATE users SET role = 'SUPER_ADMIN' WHERE is_super_admin = true")
    op.execute("UPDATE users SET role = 'CLIENT_ADMIN' WHERE is_super_admin = false AND (role IS NULL OR role = '')")

    # 2. Single-use hashed account_tokens table
    if not _has_table(bind, "account_tokens"):
        op.create_table(
            "account_tokens",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=True),
            sa.Column("purpose", sa.String(length=32), nullable=False),
            sa.Column("token_hash", sa.String(length=128), nullable=False, unique=True),
            sa.Column("target_email", sa.String(length=200), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_account_tokens_user_id", "account_tokens", ["user_id"])
        op.create_index("ix_account_tokens_company_id", "account_tokens", ["company_id"])
        op.create_index("ix_account_tokens_purpose", "account_tokens", ["purpose"])
        op.create_index("ix_account_tokens_token_hash", "account_tokens", ["token_hash"], unique=True)
        op.create_index("ix_account_tokens_expires_at", "account_tokens", ["expires_at"])

    # 3. Separate PLATFORM vs CLIENT audit logs
    audit_cols = _col_names(bind, "audit_logs")
    if "audit_scope" not in audit_cols:
        with op.batch_alter_table("audit_logs") as batch:
            batch.add_column(sa.Column("audit_scope", sa.String(length=16), nullable=False, server_default="CLIENT"))
    a_idxs = _index_names(bind, "audit_logs")
    if "ix_audit_logs_audit_scope" not in a_idxs:
        op.create_index("ix_audit_logs_audit_scope", "audit_logs", ["audit_scope"])

    op.execute(
        """
        UPDATE audit_logs
        SET audit_scope = 'PLATFORM'
        WHERE action LIKE 'ADMIN_%'
           OR action IN (
               'OWNER_LOGIN',
               'LOGIN_BLOCKED_LICENSE',
               'ACCOUNT_ACTIVATION_SENT',
               'ACCOUNT_ACTIVATION_RESENT',
               'ACCOUNT_ACTIVATED',
               'PASSWORD_RESET_REQUESTED',
               'PASSWORD_RESET_COMPLETED',
               'EMAIL_CHANGE_REQUESTED',
               'EMAIL_CHANGE_VERIFIED',
               'WORKSPACE_SECURITY_UPDATE'
           )
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    a_idxs = _index_names(bind, "audit_logs")
    if "ix_audit_logs_audit_scope" in a_idxs:
        op.drop_index("ix_audit_logs_audit_scope", table_name="audit_logs")
    if "audit_scope" in _col_names(bind, "audit_logs"):
        with op.batch_alter_table("audit_logs") as batch:
            batch.drop_column("audit_scope")

    if _has_table(bind, "account_tokens"):
        op.drop_table("account_tokens")

    u_idxs = _index_names(bind, "users")
    if "ix_users_activation_status" in u_idxs:
        op.drop_index("ix_users_activation_status", table_name="users")
    if "ix_users_role" in u_idxs:
        op.drop_index("ix_users_role", table_name="users")
    u_cols = _col_names(bind, "users")
    with op.batch_alter_table("users") as batch:
        for col_name in ("deactivated_at", "activated_at", "pending_email", "email_verified_at", "activation_status", "role"):
            if col_name in u_cols:
                batch.drop_column(col_name)
