"""Room availability for a branch and date range."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func

from backend.deps import require_permission
from backend.helpers import _all, _get_branch, _require_branch_access
from backend.services.hotel import (
    _active_locks_by_room,
    _room_conflicts,
    _room_query,
    _room_view,
)
from backend.tables import floors, rooms
from db.database import get_connection

router = APIRouter()


@router.get("/availability")
def get_availability(
    branch_id: int,
    check_in_date: date,
    check_out_date: date,
    room_type: str | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    if check_out_date <= check_in_date:
        raise HTTPException(status_code=400, detail="check_out_date must be after check_in_date")
    with get_connection() as conn:
        branch = _get_branch(conn, branch_id)
        if branch is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        _require_branch_access(user, branch_id)
        query = _room_query().where(rooms.c.branch_id == branch_id).order_by(
            floors.c.floor_number, rooms.c.room_number, rooms.c.id
        )
        if room_type is not None and room_type.strip():
            query = query.where(func.lower(rooms.c.room_type) == room_type.strip().lower())
        room_list = [_room_view(row) for row in _all(conn.execute(query))]
        conflicts = _room_conflicts(
            conn, [room["id"] for room in room_list], check_in_date, check_out_date
        )
        locks = _active_locks_by_room(conn, [room["id"] for room in room_list])

    items: list[dict[str, Any]] = []
    available_rooms: list[int] = []
    for room in room_list:
        blockers = conflicts.get(room["id"], [])
        lock = locks.get(room["id"])
        item = dict(room)
        item["locked"] = lock is not None
        item["lock"] = lock
        item["available"] = not blockers and lock is None
        item["booked_by"] = [
            {
                "stay_id": blocker["id"],
                "customer_id": blocker["customer_id"],
                "customer_name": blocker["customer_name"],
                "check_in_date": blocker["check_in_date"],
                "check_out_date": blocker["check_out_date"],
                "status": blocker["status"],
            }
            for blocker in blockers
        ]
        if item["available"]:
            available_rooms.append(room["id"])
        items.append(item)

    return {
        "branch_id": branch_id,
        "branch_location": branch["location"],
        "check_in_date": check_in_date,
        "check_out_date": check_out_date,
        "total_rooms": len(items),
        "available_count": len(available_rooms),
        "booked_count": len(items) - len(available_rooms),
        "locked_count": sum(1 for item in items if item["locked"]),
        "available_rooms": available_rooms,
        "rooms": items,
    }
