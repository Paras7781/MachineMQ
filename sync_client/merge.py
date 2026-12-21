"""Pure three-way (base snapshot / local file / server) per-row, per-field merge for MachinaIQ sync.

Why: pushing the *whole* sheet with stale base revisions turns every website change to a row the
user never touched into a spurious conflict, and a resolved conflict re-appears on the next Excel
re-save.  With a per-row base snapshot we only send what the user actually edited, take the server
value for everything else, and only raise a conflict when BOTH sides changed the SAME field to
DIFFERENT values.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

EDIT_FIELDS = ("item_description", "required_hr", "completed_hrs", "work_status", "machine_name")


def row_key(order_no: Any, item_no: Any) -> str:
    return f"{str(order_no).strip().lower()}::{str(item_no).strip().lower()}"


def _num(v: Any) -> Any:
    if v is None or str(v).strip() == "":
        return None
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return str(v).strip()


def norm_vals(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "item_description": str(row.get("item_description") or "").strip(),
        "required_hr": _num(row.get("required_hr")),
        "completed_hrs": _num(row.get("completed_hrs")) if _num(row.get("completed_hrs")) is not None else 0.0,
        "work_status": str(row.get("work_status") or "").strip().upper(),
        "machine_name": str(row.get("machine_name") or "").strip().lower(),
    }


def field_equal(name: str, a: Any, b: Any) -> bool:
    if name == "work_status" and (not a or not b):
        return True  # blank status means "not set by the user"; never a change
    if name in ("required_hr", "completed_hrs"):
        if a is None or b is None:
            return a is None and b is None
        try:
            return abs(float(a) - float(b)) < 0.005
        except (TypeError, ValueError):
            return a == b
    return a == b


def vals_equal(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    return all(field_equal(f, a.get(f), b.get(f)) for f in EDIT_FIELDS)


@dataclass
class PushPlan:
    rows: List[Dict[str, Any]] = field(default_factory=list)
    base_revisions: Dict[str, int] = field(default_factory=dict)
    edited: Dict[str, Dict[str, Any]] = field(default_factory=dict)  # key -> normalized local vals sent as an edit
    row_number_keys: Dict[str, str] = field(default_factory=dict)
    missing_keys: Set[str] = field(default_factory=set)
    known_keys: List[str] = field(default_factory=list)
    field_conflict_keys: Set[str] = field(default_factory=set)


def build_push_plan(
    local_rows: List[Dict[str, Any]],
    snapshots: Dict[str, Dict[str, Any]],
    known_revs: Dict[str, int],
    server_rows: List[Dict[str, Any]],
) -> PushPlan:
    plan = PushPlan()
    srv_by_key = {row_key(r["job_order_no"], r["item_no"]): r for r in server_rows}
    local_keys: Set[str] = set()
    dup_counts: Dict[str, int] = {}
    for lr in local_rows:
        k = row_key(lr.get("job_order_no", ""), lr.get("item_no", "1"))
        dup_counts[k] = dup_counts.get(k, 0) + 1

    for lr in local_rows:
        key = row_key(lr.get("job_order_no", ""), lr.get("item_no", "1"))
        local_keys.add(key)
        rn = lr.get("row_number")
        if rn is not None:
            plan.row_number_keys[str(rn)] = key
        lv = norm_vals(lr)
        snap = snapshots.get(key)
        srv = srv_by_key.get(key)

        # duplicates / blank order numbers: send untouched so the backend reports them per row
        if dup_counts.get(key, 0) > 1 or not str(lr.get("job_order_no", "")).strip():
            plan.rows.append(dict(lr))
            plan.edited.setdefault(key, lv)
            continue

        if srv is None:
            if snap is not None and vals_equal(lv, snap["vals"]):
                continue  # deleted on the website and untouched locally -> drop silently (pull removes it)
            plan.rows.append(dict(lr))  # brand-new local row (or edited after website deletion -> backend conflict)
            plan.edited[key] = lv
            if snap is not None:
                plan.base_revisions[key] = int(snap["rev"])
            continue

        sv = norm_vals(srv)
        srv_rev = int(srv.get("sync_revision", 1))

        if snap is None:
            if vals_equal(lv, sv):
                plan.rows.append(_server_noop_row(lr, srv))
                plan.base_revisions[key] = srv_rev
            else:
                # exists on both sides, differing, and we have no common ancestor -> explicit conflict
                plan.rows.append(dict(lr))
                plan.edited[key] = lv
                plan.field_conflict_keys.add(key)
                if key in known_revs:
                    plan.base_revisions[key] = int(known_revs[key])
            continue

        base = snap["vals"]
        merged: Dict[str, Any] = {}
        user_changed = False
        conflict = False
        for f in EDIT_FIELDS:
            l, b, s = lv.get(f), base.get(f), sv.get(f)
            if field_equal(f, l, b):
                merged[f] = ("server", s)          # user did not touch this field -> server wins
            elif field_equal(f, s, b) or field_equal(f, l, s):
                merged[f] = ("local", l)           # only the user changed it (or both made the same change)
                user_changed = True
            else:
                conflict = True                    # both sides changed it, differently
                user_changed = True
        if conflict:
            plan.rows.append(dict(lr))
            plan.edited[key] = lv
            plan.field_conflict_keys.add(key)
            plan.base_revisions[key] = int(snap["rev"])
            continue
        if not user_changed:
            plan.rows.append(_server_noop_row(lr, srv))
            plan.base_revisions[key] = srv_rev
            continue

        out = _server_noop_row(lr, srv)
        for f, (origin, _val) in merged.items():
            if origin == "local":
                out[f] = lr.get(f) if f != "work_status" else str(lr.get(f) or "").strip()
        plan.rows.append(out)
        plan.base_revisions[key] = srv_rev
        plan.edited[key] = lv

    snap_keys = set(snapshots.keys()) if snapshots else set(known_revs.keys())
    plan.known_keys = sorted(snap_keys)
    plan.missing_keys = {k for k in snap_keys if k not in local_keys and k in srv_by_key}
    return plan


def _server_noop_row(local_row: Dict[str, Any], srv: Dict[str, Any]) -> Dict[str, Any]:
    """Row that leaves the server unchanged: server values, blank status (= 'do not touch status')."""
    return {
        "row_number": local_row.get("row_number"),
        "sr_no": local_row.get("sr_no"),
        "job_order_no": srv.get("job_order_no"),
        "item_no": srv.get("item_no"),
        "item_description": srv.get("item_description"),
        "required_hr": srv.get("required_hr"),
        "completed_hrs": srv.get("completed_hrs"),
        "balance_hrs": srv.get("balance_hrs"),
        "work_status": "",
        "machine_name": srv.get("machine_name") or "",
    }


def compute_file_rows(
    local_rows: Optional[List[Dict[str, Any]]],
    snapshots: Dict[str, Dict[str, Any]],
    server_rows: List[Dict[str, Any]],
    *,
    server_pending_conflicts: int,
    conflict_keys: Set[str],
    conflict_local_vals: Dict[str, Dict[str, Any]],
) -> tuple[List[Dict[str, Any]], Set[str]]:
    """Rows to write into the file = server rows, except locally edited (not yet accepted) rows,
    which are protected so a pull can never overwrite an unsent / rejected / conflicting edit."""
    local_by_key: Dict[str, Dict[str, Any]] = {}
    for lr in local_rows or []:
        local_by_key.setdefault(row_key(lr.get("job_order_no", ""), lr.get("item_no", "1")), lr)
    srv_by_key = {row_key(r["job_order_no"], r["item_no"]): r for r in server_rows}

    protected: Set[str] = set()
    for key, lr in local_by_key.items():
        lv = norm_vals(lr)
        snap = snapshots.get(key)
        srv = srv_by_key.get(key)
        if snap is not None:
            edited = not vals_equal(lv, snap["vals"])
        elif srv is not None:
            edited = not vals_equal(lv, norm_vals(srv))
        else:
            edited = True
        if not edited:
            continue
        resolved_clean = (
            key in conflict_keys
            and server_pending_conflicts == 0
            and (key not in conflict_local_vals or vals_equal(lv, conflict_local_vals[key]))
        )
        if not resolved_clean:
            protected.add(key)

    merged: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    # Rows the user deleted from the sheet while the job still exists on the website: keep them out of the
    # file until the deletion is confirmed (or the row is re-added) -- never silently resurrect them.
    hidden: Set[str] = set()
    if local_rows is not None:
        hidden = {k for k in snapshots if k not in local_by_key and k in srv_by_key}
        protected |= hidden
    for sr in server_rows:
        key = row_key(sr["job_order_no"], sr["item_no"])
        seen.add(key)
        if key in hidden:
            continue
        if key in protected and key in local_by_key:
            lr = local_by_key[key]
            req = lr.get("required_hr")
            comp = lr.get("completed_hrs")
            try:
                bal = round(max(0.0, float(req or 0) - float(comp or 0)), 2)
            except (TypeError, ValueError):
                bal = 0.0
            merged.append(
                {
                    **sr,
                    "item_description": lr.get("item_description") or sr.get("item_description", ""),
                    "required_hr": req,
                    "completed_hrs": comp if comp not in (None, "") else 0,
                    "balance_hrs": bal,
                    "work_status": str(lr.get("work_status") or "").strip() or sr.get("work_status", ""),
                    "machine_name": str(lr.get("machine_name") or "").strip(),
                }
            )
        else:
            merged.append(dict(sr))
    for key in sorted(protected):
        if key in seen:
            continue
        lr = local_by_key[key]
        try:
            bal = round(max(0.0, float(lr.get("required_hr") or 0) - float(lr.get("completed_hrs") or 0)), 2)
        except (TypeError, ValueError):
            bal = 0.0
        merged.append(
            {
                "job_order_no": lr.get("job_order_no", ""),
                "item_no": lr.get("item_no", "1"),
                "item_description": lr.get("item_description", ""),
                "required_hr": lr.get("required_hr"),
                "completed_hrs": lr.get("completed_hrs") if lr.get("completed_hrs") not in (None, "") else 0,
                "balance_hrs": bal,
                "work_status": str(lr.get("work_status") or "").strip() or "PENDING",
                "machine_name": str(lr.get("machine_name") or "").strip(),
                "sync_revision": 1,
            }
        )
    for idx, row in enumerate(merged, start=1):
        row["sr_no"] = idx
    return merged, protected
