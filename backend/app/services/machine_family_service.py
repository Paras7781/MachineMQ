import re
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import apply_row_lock
from app.models.machine import Machine, MachineFamily


def derive_code_prefix(family_name: str) -> str:
    """Derive a clean uppercase machine-code prefix from a family name without hardcoding families."""
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", (family_name or "").strip().upper()).strip("-")
    if not cleaned:
        return "MCH"
    return cleaned[:16]


def derive_name_prefix(family_name: str) -> str:
    s = " ".join((family_name or "").strip().split())
    return s or "Machine"


def _extract_code_seq(code: str, prefix: str) -> Optional[int]:
    c_up = (code or "").strip().upper()
    p_up = (prefix or "").strip().upper()
    if not c_up or not p_up:
        return None
    m = re.match(rf"^{re.escape(p_up)}[-_]?(\d+)$", c_up)
    if m:
        return int(m.group(1))
    return None


def _max_sequence_for_prefix(db: Session, company_id: int, prefix: str) -> int:
    """Inspect ALL machines (active + deactivated/retired) to ensure retired codes are never reused."""
    codes = db.scalars(
        select(Machine.machine_code).where(Machine.company_id == company_id)
    ).all()
    max_seq = 0
    for code in codes:
        seq = _extract_code_seq(code, prefix)
        if seq is not None and seq > max_seq:
            max_seq = seq
    return max_seq


def _infer_family_from_machine(machine: Machine) -> Optional[Tuple[str, str, str, int]]:
    """Infer (family_name, code_prefix, name_prefix, seq_num) from an existing unlinked machine without altering its code."""
    code = (machine.machine_code or "").strip()
    name = (machine.machine_name or "").strip()
    if not code and not name:
        return None

    m_code = re.match(r"^([A-Za-z][A-Za-z0-9_-]*?)[-_]?(\d+)$", code)
    m_name = re.match(r"^([A-Za-z][A-Za-z0-9 &/_-]*?)\s+(\d+)$", name)

    if m_code and len(re.sub(r"[^A-Za-z]", "", m_code.group(1))) >= 2:
        prefix = m_code.group(1).upper().rstrip("-_")
        seq = int(m_code.group(2))
        name_prefix = m_name.group(1).strip() if m_name else (name or prefix.title())
        family_name = name_prefix
        return family_name, prefix, name_prefix, seq

    if m_name:
        name_prefix = m_name.group(1).strip()
        seq = int(m_name.group(2))
        prefix = derive_code_prefix(name_prefix)
        return name_prefix, prefix, name_prefix, seq

    # Standalone single name like "SNK" or "Hardford"
    stem = derive_name_prefix(name or code)
    prefix = derive_code_prefix(stem)
    return stem, prefix, stem, 1


def ensure_families_for_existing_machines(db: Session, company_id: int) -> None:
    """Dynamically populate MachineFamily entries from machines already in DB (no-op on empty DB)."""
    unlinked = db.scalars(
        select(Machine)
        .where(Machine.company_id == company_id, Machine.machine_family_id.is_(None))
        .order_by(Machine.id.asc())
    ).all()
    if not unlinked:
        return

    existing_families = db.scalars(
        select(MachineFamily).where(MachineFamily.company_id == company_id)
    ).all()
    by_prefix: Dict[str, MachineFamily] = {f.code_prefix.upper(): f for f in existing_families}
    by_name: Dict[str, MachineFamily] = {f.name.strip().lower(): f for f in existing_families}

    for machine in unlinked:
        inferred = _infer_family_from_machine(machine)
        if not inferred:
            continue
        fam_name, code_prefix, name_prefix, seq = inferred
        fam = by_prefix.get(code_prefix.upper()) or by_name.get(fam_name.lower())
        if not fam:
            fam = MachineFamily(
                company_id=company_id,
                name=fam_name,
                code_prefix=code_prefix,
                name_prefix=name_prefix,
                next_sequence=seq + 1,
            )
            db.add(fam)
            db.flush()
            by_prefix[code_prefix.upper()] = fam
            by_name[fam_name.lower()] = fam
        else:
            if fam.next_sequence <= seq:
                fam.next_sequence = seq + 1
        machine.machine_family_id = fam.id
    db.flush()


def next_available_sequence(db: Session, family: MachineFamily) -> int:
    max_existing = _max_sequence_for_prefix(db, family.company_id, family.code_prefix)
    seq = max(int(family.next_sequence or 1), max_existing + 1)
    while db.scalar(
        select(Machine.id).where(
            Machine.company_id == family.company_id,
            func.upper(Machine.machine_code) == format_machine_code(family.code_prefix, seq).upper(),
        )
    ):
        seq += 1
    return seq


def format_machine_code(code_prefix: str, seq: int) -> str:
    return f"{code_prefix}-{seq:02d}"


def format_machine_name(name_prefix: str, seq: int) -> str:
    return f"{name_prefix} {seq}"


def resolve_or_create_family(
    db: Session,
    *,
    company_id: int,
    family_id: Optional[int] = None,
    new_family_name: Optional[str] = None,
    new_family_code_prefix: Optional[str] = None,
) -> Optional[MachineFamily]:
    if family_id is not None:
        stmt = apply_row_lock(
            select(MachineFamily).where(
                MachineFamily.id == family_id,
                MachineFamily.company_id == company_id,
            ),
            db,
        )
        fam = db.scalar(stmt)
        if not fam:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine family not found")
        return fam

    if new_family_name and new_family_name.strip():
        clean_name = derive_name_prefix(new_family_name)
        existing = db.scalar(
            apply_row_lock(
                select(MachineFamily).where(
                    MachineFamily.company_id == company_id,
                    func.lower(MachineFamily.name) == clean_name.lower(),
                ),
                db,
            )
        )
        if existing:
            return existing

        prefix = (
            re.sub(r"[^A-Za-z0-9-]+", "", new_family_code_prefix.strip().upper())[:16]
            if new_family_code_prefix and new_family_code_prefix.strip()
            else derive_code_prefix(clean_name)
        )
        if not prefix:
            prefix = derive_code_prefix(clean_name)

        # Ensure prefix uniqueness
        base_prefix = prefix
        suffix_num = 2
        while db.scalar(
            select(MachineFamily.id).where(
                MachineFamily.company_id == company_id,
                func.upper(MachineFamily.code_prefix) == prefix.upper(),
            )
        ):
            prefix = f"{base_prefix[:12]}{suffix_num}"
            suffix_num += 1

        max_existing = _max_sequence_for_prefix(db, company_id, prefix)
        fam = MachineFamily(
            company_id=company_id,
            name=clean_name,
            code_prefix=prefix,
            name_prefix=clean_name,
            next_sequence=max_existing + 1,
        )
        db.add(fam)
        try:
            db.flush()
            return fam
        except IntegrityError:
            db.rollback()
            existing = db.scalar(
                select(MachineFamily).where(
                    MachineFamily.company_id == company_id,
                    func.lower(MachineFamily.name) == clean_name.lower(),
                )
            )
            if existing:
                return existing
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Machine family already exists")

    return None


def suggest_next_machine_identity(
    db: Session,
    *,
    company_id: int,
    family_id: Optional[int] = None,
    new_family_name: Optional[str] = None,
    new_family_code_prefix: Optional[str] = None,
) -> Dict[str, Any]:
    ensure_families_for_existing_machines(db, company_id)
    if family_id is not None:
        fam = db.scalar(
            select(MachineFamily).where(
                MachineFamily.id == family_id,
                MachineFamily.company_id == company_id,
            )
        )
        if not fam:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine family not found")
        seq = next_available_sequence(db, fam)
        return {
            "family_id": fam.id,
            "family_name": fam.name,
            "code_prefix": fam.code_prefix,
            "name_prefix": fam.name_prefix,
            "next_sequence": seq,
            "suggested_code": format_machine_code(fam.code_prefix, seq),
            "suggested_name": format_machine_name(fam.name_prefix, seq),
        }

    clean_name = derive_name_prefix(new_family_name or "")
    existing = db.scalar(
        select(MachineFamily).where(
            MachineFamily.company_id == company_id,
            func.lower(MachineFamily.name) == clean_name.lower(),
        )
    )
    if existing:
        seq = next_available_sequence(db, existing)
        return {
            "family_id": existing.id,
            "family_name": existing.name,
            "code_prefix": existing.code_prefix,
            "name_prefix": existing.name_prefix,
            "next_sequence": seq,
            "suggested_code": format_machine_code(existing.code_prefix, seq),
            "suggested_name": format_machine_name(existing.name_prefix, seq),
        }

    prefix = (
        re.sub(r"[^A-Za-z0-9-]+", "", new_family_code_prefix.strip().upper())[:16]
        if new_family_code_prefix and new_family_code_prefix.strip()
        else derive_code_prefix(clean_name)
    )
    seq = _max_sequence_for_prefix(db, company_id, prefix) + 1
    while db.scalar(
        select(Machine.id).where(
            Machine.company_id == company_id,
            func.upper(Machine.machine_code) == format_machine_code(prefix, seq).upper(),
        )
    ):
        seq += 1
    return {
        "family_id": None,
        "family_name": clean_name,
        "code_prefix": prefix,
        "name_prefix": clean_name,
        "next_sequence": seq,
        "suggested_code": format_machine_code(prefix, seq),
        "suggested_name": format_machine_name(clean_name, seq),
    }


def list_machine_families_with_suggestions(db: Session, company_id: int) -> List[Dict[str, Any]]:
    ensure_families_for_existing_machines(db, company_id)
    fams = db.scalars(
        select(MachineFamily)
        .where(MachineFamily.company_id == company_id)
        .order_by(MachineFamily.name.asc())
    ).all()
    out: List[Dict[str, Any]] = []
    for fam in fams:
        seq = next_available_sequence(db, fam)
        count = int(
            db.scalar(
                select(func.count(Machine.id)).where(
                    Machine.machine_family_id == fam.id,
                    Machine.deleted_at.is_(None),
                )
            )
            or 0
        )
        out.append(
            {
                "id": fam.id,
                "name": fam.name,
                "code_prefix": fam.code_prefix,
                "name_prefix": fam.name_prefix,
                "next_sequence": seq,
                "suggested_code": format_machine_code(fam.code_prefix, seq),
                "suggested_name": format_machine_name(fam.name_prefix, seq),
                "machines_count": count,
            }
        )
    return out
