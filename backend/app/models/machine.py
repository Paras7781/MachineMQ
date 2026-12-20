from datetime import datetime
from typing import List, Optional
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class MachineCategory(Base, TimestampMixin):
    __tablename__ = "machine_categories"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_machine_category_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    machines: Mapped[List["Machine"]] = relationship(back_populates="category")


class MachineFamily(Base, TimestampMixin):
    __tablename__ = "machine_families"
    __table_args__ = (
        UniqueConstraint("company_id", "code_prefix", name="uq_machine_family_prefix"),
        UniqueConstraint("company_id", "name", name="uq_machine_family_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code_prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    name_prefix: Mapped[str] = mapped_column(String(120), nullable=False)
    next_sequence: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    machines: Mapped[List["Machine"]] = relationship(back_populates="family")


class Machine(Base, TimestampMixin):
    __tablename__ = "machines"
    __table_args__ = (UniqueConstraint("company_id", "machine_code", name="uq_company_machine_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("machine_categories.id"), nullable=False, index=True)
    machine_family_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("machine_families.id", ondelete="SET NULL"), nullable=True, index=True
    )
    machine_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    machine_name: Mapped[str] = mapped_column(String(150), nullable=False)
    manufacturer: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    specifications: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    machining_dimensions: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    daily_available_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    default_shift_config: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    location: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    operational_status: Mapped[str] = mapped_column(String(32), default="IDLE", nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    category: Mapped["MachineCategory"] = relationship(back_populates="machines")
    family: Mapped[Optional["MachineFamily"]] = relationship(back_populates="machines")
    capabilities: Mapped[List["MachineCapability"]] = relationship(
        back_populates="machine", cascade="all, delete-orphan"
    )


class MachineCapability(Base):
    __tablename__ = "machine_capabilities"
    __table_args__ = (UniqueConstraint("machine_id", "operation_type", name="uq_machine_operation"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), nullable=False, index=True)
    operation_type: Mapped[str] = mapped_column(String(100), nullable=False)

    machine: Mapped["Machine"] = relationship(back_populates="capabilities")

