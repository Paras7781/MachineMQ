"""Company-scoped Tools, Item Descriptions, and manual Job Item Grouping models."""
from datetime import datetime
from typing import List, Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin, utcnow


class CatalogTool(Base, TimestampMixin):
    __tablename__ = "catalog_tools"
    __table_args__ = (
        UniqueConstraint("company_id", "normalized_name", name="uq_catalog_tool_company_norm"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    created_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    descriptions: Mapped[List["CatalogItemDescription"]] = relationship(
        back_populates="tool",
        cascade="all, delete-orphan",
        order_by="CatalogItemDescription.id",
    )


class CatalogItemDescription(Base, TimestampMixin):
    __tablename__ = "catalog_item_descriptions"
    __table_args__ = (
        UniqueConstraint("company_id", "tool_id", "normalized_name", name="uq_catalog_item_desc_tool_norm"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    tool_id: Mapped[int] = mapped_column(ForeignKey("catalog_tools.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    created_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    tool: Mapped["CatalogTool"] = relationship(back_populates="descriptions")


class JobItemGroup(Base, TimestampMixin):
    """Organizational metadata grouping catalog item descriptions (and/or ToolJobs) manually under a Job Order."""

    __tablename__ = "job_item_groups"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "normalized_job_order_no",
            "normalized_name",
            name="uq_job_item_group_order_norm",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    catalog_tool_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("catalog_tools.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    job_order_no: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_job_order_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    created_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    catalog_tool: Mapped[Optional["CatalogTool"]] = relationship(foreign_keys=[catalog_tool_id])
    description_links: Mapped[List["JobItemGroupDescription"]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
        order_by="JobItemGroupDescription.id",
    )
    members: Mapped[List["JobItemGroupMember"]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
        order_by="JobItemGroupMember.id",
    )


class JobItemGroupDescription(Base):
    """Join row linking a manual group definition to a CatalogItemDescription (can exist before any jobs)."""

    __tablename__ = "job_item_group_descriptions"
    __table_args__ = (
        UniqueConstraint("group_id", "catalog_item_description_id", name="uq_job_item_group_description"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("job_item_groups.id", ondelete="CASCADE"), nullable=False, index=True)
    catalog_item_description_id: Mapped[int] = mapped_column(
        ForeignKey("catalog_item_descriptions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    group: Mapped["JobItemGroup"] = relationship(back_populates="description_links")
    catalog_item_description: Mapped["CatalogItemDescription"] = relationship(
        foreign_keys=[catalog_item_description_id]
    )


class JobItemGroupMember(Base):
    """Join row linking a manual group to an individual ToolJob by ID (never deletes the job)."""

    __tablename__ = "job_item_group_members"
    __table_args__ = (
        UniqueConstraint("group_id", "job_id", name="uq_job_item_group_member"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("job_item_groups.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("tool_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    group: Mapped["JobItemGroup"] = relationship(back_populates="members")
    job = relationship("ToolJob", foreign_keys=[job_id])
