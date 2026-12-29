"""Service helpers for company-scoped Tools, Item Descriptions, and manual Job Item Grouping."""
from __future__ import annotations

from typing import Iterable, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models.job import ToolJob
from app.models.tools_catalog import (
    CatalogItemDescription,
    CatalogTool,
    JobItemGroup,
    JobItemGroupDescription,
)

# Exact initial hierarchy seeded ONLY for the DEFAULT workspace (zero pre-created groups!)
INITIAL_DEFAULT_TOOL = "Draw"
INITIAL_DEFAULT_ITEM_DESCRIPTIONS: Tuple[str, ...] = (
    "Lower casting",
    "Upper casting",
    "Blank holder",
    "Lower buck",
    "Upper buck",
    "Lower die with D2",
    "Upper die with D2",
    "Blank holder with D2",
)


def normalize_label(raw: str, *, field_name: str = "Name", max_length: int = 120) -> Tuple[str, str]:
    """Collapse surrounding/repeated whitespace, return (display_name, lowercase_normalized_key)."""
    cleaned = " ".join((raw or "").strip().split())
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} cannot be empty or whitespace.",
        )
    if len(cleaned) > max_length:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} must be {max_length} characters or fewer.",
        )
    return cleaned, cleaned.lower()


def ensure_default_tools_catalog(db: Session, company_id: int) -> None:
    """Idempotently seed ONLY Tool 'Draw' and its exact 8 descriptions for DEFAULT workspace."""
    t_name, t_norm = normalize_label(INITIAL_DEFAULT_TOOL, field_name="Tool name")
    tool = db.scalar(
        select(CatalogTool).where(
            CatalogTool.company_id == company_id,
            CatalogTool.normalized_name == t_norm,
        )
    )
    if not tool:
        tool = CatalogTool(company_id=company_id, name=t_name, normalized_name=t_norm)
        db.add(tool)
        db.flush()

    for desc in INITIAL_DEFAULT_ITEM_DESCRIPTIONS:
        d_name, d_norm = normalize_label(desc, field_name="Item description")
        exists = db.scalar(
            select(CatalogItemDescription.id).where(
                CatalogItemDescription.company_id == company_id,
                CatalogItemDescription.tool_id == tool.id,
                CatalogItemDescription.normalized_name == d_norm,
            )
        )
        if not exists:
            db.add(
                CatalogItemDescription(
                    company_id=company_id,
                    tool_id=tool.id,
                    name=d_name,
                    normalized_name=d_norm,
                )
            )
    db.flush()


def validate_tool_and_description(
    db: Session,
    *,
    company_id: int,
    catalog_tool_id: Optional[int],
    catalog_item_description_id: Optional[int],
) -> Tuple[Optional[int], Optional[int]]:
    """Enforce company ownership and tool->description parent match (both optional)."""
    if catalog_tool_id is None and catalog_item_description_id is None:
        return None, None

    tool: Optional[CatalogTool] = None
    desc: Optional[CatalogItemDescription] = None

    if catalog_tool_id is not None:
        tool = db.scalar(
            select(CatalogTool).where(
                CatalogTool.id == catalog_tool_id,
                CatalogTool.company_id == company_id,
            )
        )
        if not tool:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected Tool was not found in your workspace.",
            )

    if catalog_item_description_id is not None:
        desc = db.scalar(
            select(CatalogItemDescription).where(
                CatalogItemDescription.id == catalog_item_description_id,
                CatalogItemDescription.company_id == company_id,
            )
        )
        if not desc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected Item Description was not found in your workspace.",
            )
        if tool is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Select a Tool before selecting an Item Description.",
            )
        if desc.tool_id != tool.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Selected Item Description does not belong to the selected Tool.",
            )

    return (tool.id if tool else None, desc.id if desc else None)


def validate_group_job_ids(
    db: Session,
    *,
    company_id: int,
    job_ids: Iterable[int],
) -> List[int]:
    """Validate no duplicate IDs in request and every job exists, is active, and belongs to company."""
    raw_list = [int(x) for x in job_ids]
    if len(raw_list) != len(set(raw_list)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Duplicate items cannot be added to the same group.",
        )
    if not raw_list:
        return []
    found_ids = set(
        db.scalars(
            select(ToolJob.id).where(
                ToolJob.id.in_(raw_list),
                ToolJob.company_id == company_id,
                ToolJob.deleted_at.is_(None),
            )
        ).all()
    )
    if len(found_ids) != len(raw_list):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more selected job items were not found in your workspace.",
        )
    return raw_list


def validate_group_catalog_selection(
    db: Session,
    *,
    company_id: int,
    catalog_tool_id: Optional[int],
    catalog_item_description_ids: Iterable[int],
) -> Tuple[Optional[int], List[int]]:
    """Validate optional catalog tool and description IDs belong to company and match the selected tool."""
    raw_ids = [int(x) for x in catalog_item_description_ids]
    if len(raw_ids) != len(set(raw_ids)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Duplicate item descriptions cannot be added to the same group.",
        )

    tool: Optional[CatalogTool] = None
    if catalog_tool_id is not None:
        tool = db.scalar(
            select(CatalogTool).where(
                CatalogTool.id == catalog_tool_id,
                CatalogTool.company_id == company_id,
            )
        )
        if not tool:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected Tool was not found in your workspace.",
            )

    if not raw_ids:
        return (tool.id if tool else None, [])

    if tool is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Select a Tool before selecting Item Descriptions for a group.",
        )

    descs = db.scalars(
        select(CatalogItemDescription).where(
            CatalogItemDescription.id.in_(raw_ids),
            CatalogItemDescription.company_id == company_id,
        )
    ).all()
    if len(descs) != len(raw_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more selected Item Descriptions were not found in your workspace.",
        )
    if any(d.tool_id != tool.id for d in descs):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One or more selected Item Descriptions do not belong to the selected Tool.",
        )

    return tool.id, raw_ids


def validate_existing_group_for_company(
    db: Session,
    *,
    company_id: int,
    group_id: int,
    job_order_no: Optional[str] = None,
    catalog_tool_id: Optional[int] = None,
    catalog_item_description_id: Optional[int] = None,
) -> JobItemGroup:
    grp = (
        db.scalars(
            select(JobItemGroup)
            .options(
                joinedload(JobItemGroup.catalog_tool),
                joinedload(JobItemGroup.description_links),
            )
            .where(
                JobItemGroup.id == group_id,
                JobItemGroup.company_id == company_id,
            )
        )
        .unique()
        .first()
    )
    if not grp:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Selected Group was not found in your workspace.",
        )
    if job_order_no is not None:
        _, order_norm = normalize_label(job_order_no, field_name="Job Order", max_length=64)
        if grp.normalized_job_order_no != order_norm:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Selected Group belongs to a different Job Order.",
            )

    # Preserve backward compatibility for historical job-membership-only groups (no tool & no descriptions)
    allowed_desc_ids = {
        dl.catalog_item_description_id
        for dl in grp.description_links
        if dl.company_id == company_id
    }
    if grp.catalog_tool_id is not None:
        if catalog_tool_id is None or catalog_tool_id != grp.catalog_tool_id:
            expected_tool = grp.catalog_tool.name if grp.catalog_tool else f"#{grp.catalog_tool_id}"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Selected Tool does not match Group '{grp.name}' "
                    f"(expected Tool '{expected_tool}')."
                ),
            )
    if allowed_desc_ids:
        if catalog_item_description_id is None or catalog_item_description_id not in allowed_desc_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Selected Item Description is not included in Group '{grp.name}'."
                ),
            )
    return grp
