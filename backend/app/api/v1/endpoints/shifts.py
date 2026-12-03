"""
SPT Hospital HRMS — Shift Endpoints
"""
from typing import Annotated, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.core.deps import CurrentUser, require_roles
from app.models.user import UserRole
from app.models.shift import Shift
from app.utils.audit import log_audit
from sqlalchemy.orm import selectinload

router = APIRouter(prefix="/shifts", tags=["Shifts"])

@router.get("/aliases", response_model=dict)
@router.get("/shift-aliases", response_model=dict)
async def list_shift_aliases(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
):
    from app.models.shift import ShiftCodeAlias
    result = await db.execute(
        select(ShiftCodeAlias).options(selectinload(ShiftCodeAlias.shift))
    )
    aliases = result.scalars().all()
    return {
        "items": [
            {
                "id": a.id,
                "device_code": a.device_code,
                "shift_id": a.shift_id,
                "shift_name": a.shift.name if a.shift else None,
                "shift_code": a.shift.code if a.shift else None,
            }
            for a in aliases
        ]
    }

@router.post("/aliases", response_model=dict)
@router.post("/shift-aliases", response_model=dict)
async def create_shift_alias(
    data: dict,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[object, Depends(require_roles(UserRole.SUPER_ADMIN, UserRole.HR_ADMIN))],
):
    from app.models.shift import ShiftCodeAlias
    alias = ShiftCodeAlias(
        device_code=data["device_code"].upper().strip(),
        shift_id=data["shift_id"],
    )
    db.add(alias)
    await db.commit()
    return {"id": alias.id, "message": f"Alias '{alias.device_code}' created"}

@router.delete("/aliases/{alias_id}", response_model=dict)
@router.delete("/shift-aliases/{alias_id}", response_model=dict)
async def delete_shift_alias(
    alias_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[object, Depends(require_roles(UserRole.SUPER_ADMIN, UserRole.HR_ADMIN))],
):
    from app.models.shift import ShiftCodeAlias
    result = await db.execute(select(ShiftCodeAlias).where(ShiftCodeAlias.id == alias_id))
    alias = result.scalar_one_or_none()
    if not alias:
        raise HTTPException(status_code=404, detail="Alias not found")
    await db.delete(alias)
    await db.commit()
    return {"message": "Alias deleted"}


def _parse_time_str(t_str: str):
    """Parse HH:MM or HH:MM:SS string into datetime.time."""
    from datetime import time as dt_time
    if not isinstance(t_str, str) or ":" not in t_str:
        raise HTTPException(status_code=400, detail=f"Invalid time format '{t_str}'. Expected HH:MM.")
    parts = t_str.strip().split(":")
    try:
        h, m = int(parts[0]), int(parts[1])
        return dt_time(h, m)
    except (ValueError, IndexError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid time value '{t_str}'. Expected HH:MM.") from exc


def _shift_dict(s: Shift) -> dict:
    return {
        "id": s.id,
        "name": s.name,
        "code": s.code,
        "description": s.description,
        "start_time": s.start_time.strftime("%H:%M") if s.start_time else None,
        "end_time": s.end_time.strftime("%H:%M") if s.end_time else None,
        "is_overnight": s.is_overnight,
        "is_split": s.is_split,
        "start_time_2": s.start_time_2.strftime("%H:%M") if s.start_time_2 else None,
        "end_time_2": s.end_time_2.strftime("%H:%M") if s.end_time_2 else None,
        "is_overnight_2": s.is_overnight_2,
        "grace_period_minutes": s.grace_period_minutes,
        "expected_working_minutes": s.expected_working_minutes,
        "ot_threshold_minutes": s.ot_threshold_minutes,
        "is_active": s.is_active,
    }


@router.get("", response_model=dict)
async def list_shifts(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
    include_inactive: bool = False,
):
    query = select(Shift)
    if not include_inactive:
        query = query.where(Shift.is_active == True)
    query = query.order_by(Shift.id)
    result = await db.execute(query)
    shifts = result.scalars().all()
    return {"items": [_shift_dict(s) for s in shifts], "total": len(shifts)}


@router.post("", response_model=dict, status_code=status.HTTP_201_CREATED)
async def create_shift(
    data: dict,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[object, Depends(require_roles(UserRole.SUPER_ADMIN, UserRole.HR_ADMIN))],
):
    code = data["code"].upper().strip()
    existing = await db.execute(select(Shift).where(Shift.code == code))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"Shift code '{code}' already exists.")

    is_split = bool(data.get("is_split", False))
    start_time_2 = None
    end_time_2 = None
    is_overnight_2 = False
    if is_split:
        raw_st2 = data.get("start_time_2")
        raw_et2 = data.get("end_time_2")
        if not raw_st2 or not raw_et2:
            raise HTTPException(status_code=400, detail="Split shifts require both Window 2 start and end times.")
        start_time_2 = _parse_time_str(raw_st2)
        end_time_2 = _parse_time_str(raw_et2)
        if data.get("is_overnight_2") is not None:
            is_overnight_2 = bool(data["is_overnight_2"])
        else:
            is_overnight_2 = end_time_2 <= start_time_2

    shift = Shift(
        name=data["name"],
        code=code,
        description=data.get("description"),
        start_time=_parse_time_str(data["start_time"]),
        end_time=_parse_time_str(data["end_time"]),
        is_overnight=bool(data.get("is_overnight", False)),
        is_split=is_split,
        start_time_2=start_time_2,
        end_time_2=end_time_2,
        is_overnight_2=is_overnight_2,
        grace_period_minutes=data.get("grace_period_minutes", 0),
        expected_working_minutes=data.get("expected_working_minutes", 480),
        ot_threshold_minutes=data.get("ot_threshold_minutes", 480),
    )
    db.add(shift)
    await db.flush()
    await log_audit(db, current_user.id, "CREATE", "Shift", str(shift.id), f"Created shift {shift.code}: {shift.name}")
    await db.commit()
    await db.refresh(shift)
    return _shift_dict(shift)


@router.get("/{shift_id}", response_model=dict)
async def get_shift(shift_id: int, db: Annotated[AsyncSession, Depends(get_db)], current_user: CurrentUser):
    result = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = result.scalar_one_or_none()
    if not shift:
        raise HTTPException(status_code=404, detail="Shift not found")
    return _shift_dict(shift)


@router.put("/{shift_id}", response_model=dict)
async def update_shift(
    shift_id: int,
    data: dict,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[object, Depends(require_roles(UserRole.SUPER_ADMIN, UserRole.HR_ADMIN))],
):
    result = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = result.scalar_one_or_none()
    if not shift:
        raise HTTPException(status_code=404, detail="Shift not found")

    if "code" in data and data["code"]:
        new_code = str(data["code"]).upper().strip()
        if new_code != shift.code:
            dup = await db.execute(select(Shift).where(Shift.code == new_code, Shift.id != shift_id))
            if dup.scalar_one_or_none():
                raise HTTPException(status_code=400, detail=f"Shift code '{new_code}' already exists.")
            shift.code = new_code

    for field in ["name", "description", "is_overnight", "is_split", "grace_period_minutes",
                  "expected_working_minutes", "ot_threshold_minutes", "is_active"]:
        if field in data:
            setattr(shift, field, data[field])
    if "start_time" in data and data["start_time"]:
        shift.start_time = _parse_time_str(data["start_time"])
    if "end_time" in data and data["end_time"]:
        shift.end_time = _parse_time_str(data["end_time"])

    if "start_time_2" in data:
        shift.start_time_2 = _parse_time_str(data["start_time_2"]) if data["start_time_2"] else None
    if "end_time_2" in data:
        shift.end_time_2 = _parse_time_str(data["end_time_2"]) if data["end_time_2"] else None

    if not shift.is_split:
        shift.start_time_2 = None
        shift.end_time_2 = None
        shift.is_overnight_2 = False
    else:
        if not shift.start_time_2 or not shift.end_time_2:
            raise HTTPException(status_code=400, detail="Split shifts require both Window 2 start and end times.")
        if "is_overnight_2" in data and data["is_overnight_2"] is not None:
            shift.is_overnight_2 = bool(data["is_overnight_2"])
        elif "start_time_2" in data or "end_time_2" in data:
            shift.is_overnight_2 = shift.end_time_2 <= shift.start_time_2

    await log_audit(db, current_user.id, "UPDATE", "Shift", str(shift.id), f"Updated shift {shift.code}")
    await db.commit()
    await db.refresh(shift)
    return _shift_dict(shift)


@router.delete("/{shift_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_shift(
    shift_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[object, Depends(require_roles(UserRole.SUPER_ADMIN))],
    reassign_to_id: Optional[int] = Query(None),
):
    from app.models.employee import Employee
    from sqlalchemy import update, func

    result = await db.execute(select(Shift).where(Shift.id == shift_id))
    shift = result.scalar_one_or_none()
    if not shift:
        raise HTTPException(status_code=404, detail="Shift not found")

    # Check for active employees referencing this shift
    emp_count_res = await db.execute(
        select(func.count()).select_from(Employee).where(Employee.shift_id == shift_id, Employee.is_active == True)
    )
    emp_count = emp_count_res.scalar() or 0

    if emp_count > 0:
        if not reassign_to_id:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot delete shift '{shift.code}': {emp_count} active employees are assigned to it. Reassign employees first or specify ?reassign_to_id={shift_id}."
            )
        # Verify target shift exists and is active
        target_res = await db.execute(select(Shift).where(Shift.id == reassign_to_id, Shift.is_active == True))
        target_shift = target_res.scalar_one_or_none()
        if not target_shift:
            raise HTTPException(status_code=400, detail="Target reassign shift not found or inactive")
        if target_shift.id == shift.id:
            raise HTTPException(status_code=400, detail="Cannot reassign to the shift being deleted")

        await db.execute(
            update(Employee)
            .where(Employee.shift_id == shift_id)
            .values(shift_id=reassign_to_id)
        )

    shift.is_active = False
    await log_audit(db, current_user.id, "DELETE", "Shift", str(shift.id), f"Deactivated shift {shift.code} (Reassigned {emp_count} staff)")
    await db.commit()
