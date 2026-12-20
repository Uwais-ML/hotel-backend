"""Hotel layout: floors, rooms and room history. Only a CEO can change it."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from backend.deps import require_permission
from backend.helpers import (
    _all,
    _get_branch,
    _get_floor,
    _get_room,
    _is_ceo,
    _one,
    _require_branch_access,
    _require_ceo,
)
from backend.models import FloorCreate, FloorUpdate, RoomCreate, RoomUpdate
from backend.services.hotel import _room_query, _room_view, _stay_query, _stay_view
from backend.tables import floors, rooms, stays
from db.database import get_connection

router = APIRouter()


@router.get("/branches/{branch_id}/layout")
def get_layout(
    branch_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        branch = _get_branch(conn, branch_id)
        if branch is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        _require_branch_access(user, branch_id)
        floor_rows = _all(
            conn.execute(
                select(floors)
                .where(floors.c.branch_id == branch_id)
                .order_by(floors.c.floor_number, floors.c.id)
            )
        )
        room_rows = _all(
            conn.execute(
                _room_query()
                .where(rooms.c.branch_id == branch_id)
                .order_by(floors.c.floor_number, rooms.c.room_number, rooms.c.id)
            )
        )
    rooms_by_floor: dict[int, list[dict[str, Any]]] = {floor["id"]: [] for floor in floor_rows}
    for room in room_rows:
        rooms_by_floor.setdefault(room["floor_id"], []).append(_room_view(room))
    floor_list = []
    for floor in floor_rows:
        item = dict(floor)
        item["rooms"] = rooms_by_floor.get(floor["id"], [])
        floor_list.append(item)
    return {
        "branch_id": branch["id"],
        "location": branch["location"],
        "floors": floor_list,
        "room_count": len(room_rows),
    }


@router.get("/floors")
def list_floors(
    branch_id: int | None = None, user: dict[str, Any] = Depends(require_permission)
) -> list[dict[str, Any]]:
    if branch_id is not None and not _is_ceo(user) and branch_id != user["branch_id"]:
        raise HTTPException(status_code=403, detail="You can only access your own branch")
    with get_connection() as conn:
        query = select(floors).order_by(floors.c.branch_id, floors.c.floor_number, floors.c.id)
        if not _is_ceo(user):
            query = query.where(floors.c.branch_id == user["branch_id"])
        elif branch_id is not None:
            query = query.where(floors.c.branch_id == branch_id)
        return _all(conn.execute(query))


@router.post("/floors", status_code=201)
def create_floor(
    payload: FloorCreate, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    _require_ceo(user, "change the hotel layout")
    with get_connection() as conn:
        if _get_branch(conn, payload.branch_id) is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        exists = conn.execute(
            select(floors.c.id).where(
                floors.c.branch_id == payload.branch_id,
                floors.c.floor_number == payload.floor_number,
            )
        ).first()
        if exists:
            raise HTTPException(
                status_code=409, detail="This floor number already exists in the branch"
            )
        values = {
            "branch_id": payload.branch_id,
            "floor_number": payload.floor_number,
            "name": payload.name or f"Floor {payload.floor_number}",
        }
        row = _one(conn.execute(insert(floors).values(**values).returning(floors)))
    return row


@router.patch("/floors/{floor_id}")
def update_floor(
    floor_id: int,
    payload: FloorUpdate,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    _require_ceo(user, "change the hotel layout")
    values = payload.model_dump(exclude_unset=True)
    with get_connection() as conn:
        current = _get_floor(conn, floor_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Floor not found")
        if "name" in values and values["name"] is None:
            values.pop("name")
        new_number = values.get("floor_number", current["floor_number"])
        if new_number != current["floor_number"]:
            exists = conn.execute(
                select(floors.c.id).where(
                    floors.c.branch_id == current["branch_id"],
                    floors.c.floor_number == new_number,
                    floors.c.id != floor_id,
                )
            ).first()
            if exists:
                raise HTTPException(
                    status_code=409, detail="This floor number already exists in the branch"
                )
        if not values:
            return current
        row = _one(
            conn.execute(
                update(floors).where(floors.c.id == floor_id).values(**values).returning(floors)
            )
        )
    return row


@router.delete("/floors/{floor_id}")
def delete_floor(
    floor_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    _require_ceo(user, "change the hotel layout")
    with get_connection() as conn:
        current = _get_floor(conn, floor_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Floor not found")
        room_exists = conn.execute(
            select(rooms.c.id).where(rooms.c.floor_id == floor_id).limit(1)
        ).first()
        if room_exists:
            raise HTTPException(
                status_code=409, detail="Floor still has rooms. Move or delete the rooms first."
            )
        row = _one(
            conn.execute(delete(floors).where(floors.c.id == floor_id).returning(floors.c.id))
        )
    return {"deleted": True, "id": row["id"]}


@router.get("/rooms")
def list_rooms(
    branch_id: int | None = None,
    floor_id: int | None = None,
    room_type: str | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> list[dict[str, Any]]:
    if branch_id is not None and not _is_ceo(user) and branch_id != user["branch_id"]:
        raise HTTPException(status_code=403, detail="You can only access your own branch")
    with get_connection() as conn:
        query = _room_query().order_by(
            rooms.c.branch_id, floors.c.floor_number, rooms.c.room_number, rooms.c.id
        )
        if not _is_ceo(user):
            query = query.where(rooms.c.branch_id == user["branch_id"])
        elif branch_id is not None:
            query = query.where(rooms.c.branch_id == branch_id)
        if floor_id is not None:
            query = query.where(rooms.c.floor_id == floor_id)
        if room_type is not None and room_type.strip():
            query = query.where(func.lower(rooms.c.room_type) == room_type.strip().lower())
        rows = _all(conn.execute(query))
    return [_room_view(row) for row in rows]


@router.post("/rooms", status_code=201)
def create_room(
    payload: RoomCreate, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    _require_ceo(user, "change the hotel layout")
    with get_connection() as conn:
        floor = _get_floor(conn, payload.floor_id)
        if floor is None:
            raise HTTPException(status_code=404, detail="Floor not found")
        exists = conn.execute(
            select(rooms.c.id).where(
                rooms.c.branch_id == floor["branch_id"],
                rooms.c.room_number == payload.room_number,
            )
        ).first()
        if exists:
            raise HTTPException(
                status_code=409, detail="This room number already exists in the branch"
            )
        values = payload.model_dump()
        values["branch_id"] = floor["branch_id"]
        row = _one(conn.execute(insert(rooms).values(**values).returning(rooms)))
        view = _one(conn.execute(_room_query().where(rooms.c.id == row["id"])))
    return _room_view(view)


@router.patch("/rooms/{room_id}")
def update_room(
    room_id: int,
    payload: RoomUpdate,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    _require_ceo(user, "change the hotel layout")
    values = payload.model_dump(exclude_unset=True)
    with get_connection() as conn:
        current = _get_room(conn, room_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Room not found")
        if "floor_id" in values:
            if values["floor_id"] is None:
                values.pop("floor_id")
            else:
                new_floor = _get_floor(conn, values["floor_id"])
                if new_floor is None:
                    raise HTTPException(status_code=404, detail="Floor not found")
                if new_floor["branch_id"] != current["branch_id"]:
                    raise HTTPException(
                        status_code=400, detail="The floor must belong to the same branch"
                    )
        new_number = values.get("room_number", current["room_number"])
        if new_number != current["room_number"]:
            exists = conn.execute(
                select(rooms.c.id).where(
                    rooms.c.branch_id == current["branch_id"],
                    rooms.c.room_number == new_number,
                    rooms.c.id != room_id,
                )
            ).first()
            if exists:
                raise HTTPException(
                    status_code=409, detail="This room number already exists in the branch"
                )
        if not values:
            view = _one(conn.execute(_room_query().where(rooms.c.id == room_id)))
            return _room_view(view)
        conn.execute(update(rooms).where(rooms.c.id == room_id).values(**values))
        if new_number != current["room_number"]:
            conn.execute(
                update(stays).where(stays.c.room_id == room_id).values(room_number=new_number)
            )
        if "room_type" in values and values["room_type"] != current["room_type"]:
            conn.execute(
                update(stays)
                .where(stays.c.room_id == room_id)
                .values(room_type=values["room_type"])
            )
        view = _one(conn.execute(_room_query().where(rooms.c.id == room_id)))
    return _room_view(view)


@router.delete("/rooms/{room_id}")
def delete_room(
    room_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    _require_ceo(user, "change the hotel layout")
    with get_connection() as conn:
        current = _get_room(conn, room_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Room not found")
        try:
            row = _one(
                conn.execute(delete(rooms).where(rooms.c.id == room_id).returning(rooms.c.id))
            )
        except IntegrityError:
            raise HTTPException(
                status_code=409,
                detail="This room has stays. Keep the room, or delete its stays first.",
            )
    return {"deleted": True, "id": row["id"]}


@router.get("/rooms/{room_id}/history")
def room_history(
    room_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        room_row = _one(conn.execute(_room_query().where(rooms.c.id == room_id)))
        if room_row is None:
            raise HTTPException(status_code=404, detail="Room not found")
        _require_branch_access(user, room_row["branch_id"])
        stay_rows = _all(
            conn.execute(
                _stay_query()
                .where(stays.c.room_id == room_id)
                .order_by(stays.c.check_in_date.desc(), stays.c.id.desc())
            )
        )
    history = []
    for row in stay_rows:
        stay = _stay_view(row)
        history.append(
            {
                "stay_id": stay["id"],
                "customer_id": stay["customer_id"],
                "customer_name": stay["customer_name"],
                "customer_phone": stay["customer_phone"],
                "customer_review": stay["customer_review"],
                "check_in_date": stay["check_in_date"],
                "check_out_date": stay["check_out_date"],
                "check_in_at": stay["check_in_at"],
                "check_out_at": stay["check_out_at"],
                "status": stay["status"],
            }
        )
    return {"room": _room_view(room_row), "history": history}
