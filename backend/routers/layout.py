"""Hotel layout: room categories, floors, rooms and room history.

Layout writes need the matching endpoint permission. Non-CEO writes go
through a ticket and apply only after the CEO accepts it.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, insert, or_, select, update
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
)
from backend.models import (
    FloorCreate,
    FloorUpdate,
    RoomBulkCreate,
    RoomCategoryCreate,
    RoomCategoryUpdate,
    RoomCreate,
    RoomUpdate,
)
from backend.services.hotel import (
    _active_locks_by_room,
    _room_query,
    _room_view,
    _stay_query,
    _stay_view,
)
from backend.services.tickets import _clean_ticket, _ticket_gate
from backend.tables import customers, floors, room_categories, rooms, stays
from db.database import get_connection

router = APIRouter()


# ---------------------------------------------------------------------------
# Room categories (for example Standard, Deluxe, Suite)
# ---------------------------------------------------------------------------


@router.get("/branches/{branch_id}/room-categories")
def list_room_categories(
    branch_id: int, user: dict[str, Any] = Depends(require_permission)
) -> list[dict[str, Any]]:
    with get_connection() as conn:
        if _get_branch(conn, branch_id) is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        _require_branch_access(user, branch_id)
        rows = _all(
            conn.execute(
                select(room_categories)
                .where(room_categories.c.branch_id == branch_id)
                .order_by(func.lower(room_categories.c.name), room_categories.c.id)
            )
        )
    return rows


def _category_name_in_use(conn, branch_id: int, name: str, exclude_id: int | None = None):
    query = select(room_categories.c.id).where(
        room_categories.c.branch_id == branch_id,
        func.lower(room_categories.c.name) == name.lower(),
    )
    if exclude_id is not None:
        query = query.where(room_categories.c.id != exclude_id)
    return conn.execute(query).first()


@router.post("/branches/{branch_id}/room-categories", status_code=201)
def create_room_category(
    branch_id: int,
    request: Request,
    payload: RoomCategoryCreate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, payload.model_dump(mode="json"), reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        if _get_branch(conn, branch_id) is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        if _category_name_in_use(conn, branch_id, payload.name):
            raise HTTPException(
                status_code=409, detail="This room category already exists in the branch"
            )
        row = _one(
            conn.execute(
                insert(room_categories)
                .values(branch_id=branch_id, name=payload.name, description=payload.description)
                .returning(room_categories)
            )
        )
    return row


@router.patch("/room-categories/{category_id}")
def update_room_category(
    category_id: int,
    request: Request,
    payload: RoomCategoryUpdate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    values = payload.model_dump(exclude_unset=True)
    with get_connection() as conn:
        ticket = _ticket_gate(
            conn, request, user, payload.model_dump(exclude_unset=True, mode="json"), reason
        )
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        current = _one(
            conn.execute(
                select(room_categories).where(room_categories.c.id == category_id)
            )
        )
        if current is None:
            raise HTTPException(status_code=404, detail="Room category not found")
        if "name" in values and values["name"] is None:
            values.pop("name")
        if "description" in values and values["description"] is None:
            values["description"] = ""
        if not values:
            return current
        new_name = values.get("name", current["name"])
        if new_name.lower() != current["name"].lower():
            if _category_name_in_use(conn, current["branch_id"], new_name, category_id):
                raise HTTPException(
                    status_code=409, detail="This room category already exists in the branch"
                )
        row = _one(
            conn.execute(
                update(room_categories)
                .where(room_categories.c.id == category_id)
                .values(**values)
                .returning(room_categories)
            )
        )
        if new_name != current["name"]:
            # Keep rooms and stays in step with the new category name.
            conn.execute(
                update(rooms)
                .where(
                    rooms.c.branch_id == current["branch_id"],
                    rooms.c.room_type == current["name"],
                )
                .values(room_type=new_name)
            )
            conn.execute(
                update(stays)
                .where(
                    stays.c.branch_id == current["branch_id"],
                    stays.c.room_type == current["name"],
                )
                .values(room_type=new_name)
            )
    return row


@router.delete("/room-categories/{category_id}")
def delete_room_category(
    category_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, {}, reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        current = _one(
            conn.execute(
                select(room_categories).where(room_categories.c.id == category_id)
            )
        )
        if current is None:
            raise HTTPException(status_code=404, detail="Room category not found")
        used = conn.execute(
            select(rooms.c.id)
            .where(
                rooms.c.branch_id == current["branch_id"],
                rooms.c.room_type == current["name"],
            )
            .limit(1)
        ).first()
        if used:
            raise HTTPException(
                status_code=409,
                detail="Rooms still use this category. Change or delete those rooms first.",
            )
        conn.execute(
            delete(room_categories).where(room_categories.c.id == category_id)
        )
    return {"deleted": True, "id": category_id}


# ---------------------------------------------------------------------------
# Floors and the full layout view
# ---------------------------------------------------------------------------


@router.get("/branches/{branch_id}/layout")
def get_layout(
    branch_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        branch = _get_branch(conn, branch_id)
        if branch is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        _require_branch_access(user, branch_id)
        category_rows = _all(
            conn.execute(
                select(room_categories)
                .where(room_categories.c.branch_id == branch_id)
                .order_by(func.lower(room_categories.c.name), room_categories.c.id)
            )
        )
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
        locks = _active_locks_by_room(conn, [room["id"] for room in room_rows])
    rooms_by_floor: dict[int, list[dict[str, Any]]] = {floor["id"]: [] for floor in floor_rows}
    for room in room_rows:
        view = _room_view(room)
        view["active_lock"] = locks.get(room["id"])
        rooms_by_floor.setdefault(room["floor_id"], []).append(view)
    floor_list = []
    for floor in floor_rows:
        item = dict(floor)
        item["rooms"] = rooms_by_floor.get(floor["id"], [])
        floor_list.append(item)
    return {
        "branch_id": branch["id"],
        "location": branch["location"],
        "categories": category_rows,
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
    request: Request,
    payload: FloorCreate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, payload.model_dump(mode="json"), reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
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
    request: Request,
    payload: FloorUpdate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    values = payload.model_dump(exclude_unset=True)
    with get_connection() as conn:
        ticket = _ticket_gate(
            conn, request, user, payload.model_dump(exclude_unset=True, mode="json"), reason
        )
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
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
    floor_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, {}, reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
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


# ---------------------------------------------------------------------------
# Rooms
# ---------------------------------------------------------------------------


@router.get("/rooms")
def list_rooms(
    branch_id: int | None = None,
    floor_id: int | None = None,
    room_type: str | None = None,
    q: str | None = None,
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
        if q is not None and q.strip():
            term = q.strip().lower()
            query = query.where(
                or_(
                    func.lower(rooms.c.room_number).like(f"%{term}%"),
                    func.lower(rooms.c.room_type).like(f"%{term}%"),
                    func.lower(floors.c.name).like(f"%{term}%"),
                )
            )
        rows = _all(conn.execute(query))
        locks = _active_locks_by_room(conn, [row["id"] for row in rows])
    views = []
    for row in rows:
        view = _room_view(row)
        view["active_lock"] = locks.get(row["id"])
        views.append(view)
    return views


def _next_room_numbers(start: str, count: int, existing: set[str]) -> list[str]:
    """Build room numbers that count up from start, skipping numbers in use."""
    match = re.match(r"^(.*?)(\d+)$", start)
    numbers: list[str] = []
    if match:
        prefix, digits = match.group(1), match.group(2)
        width = len(digits)
        value = int(digits)
        while len(numbers) < count:
            candidate = f"{prefix}{value:0{width}d}"
            if candidate not in existing:
                numbers.append(candidate)
            value += 1
        return numbers
    index = 1
    while len(numbers) < count:
        candidate = start if index == 1 else f"{start}-{index}"
        if candidate not in existing:
            numbers.append(candidate)
        index += 1
    return numbers


@router.post("/rooms", status_code=201)
def create_room(
    request: Request,
    payload: RoomCreate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, payload.model_dump(mode="json"), reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        floor = _get_floor(conn, payload.floor_id)
        if floor is None:
            raise HTTPException(status_code=404, detail="Floor not found")
        if payload.room_type != "normal":
            category = conn.execute(
                select(room_categories.c.id).where(
                    room_categories.c.branch_id == floor["branch_id"],
                    func.lower(room_categories.c.name) == payload.room_type.lower(),
                )
            ).first()
            if category is None:
                raise HTTPException(
                    status_code=400,
                    detail="Room category not found in this branch. Add the category first.",
                )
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


@router.post("/rooms/bulk", status_code=201)
def create_rooms_bulk(
    request: Request,
    payload: RoomBulkCreate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    """Create one room plus the same room repeated count times (similar rooms)."""
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, payload.model_dump(mode="json"), reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        floor = _get_floor(conn, payload.floor_id)
        if floor is None:
            raise HTTPException(status_code=404, detail="Floor not found")
        existing = {
            row["room_number"]
            for row in _all(
                conn.execute(
                    select(rooms.c.room_number).where(
                        rooms.c.branch_id == floor["branch_id"]
                    )
                )
            )
        }
        numbers = _next_room_numbers(payload.room_number, payload.count, existing)
        values = payload.model_dump(exclude={"count"})
        values["branch_id"] = floor["branch_id"]
        created: list[dict[str, Any]] = []
        for number in numbers:
            room_values = dict(values)
            room_values["room_number"] = number
            row = _one(
                conn.execute(insert(rooms).values(**room_values).returning(rooms.c.id))
            )
            created.append(row["id"])
        views = [
            _room_view(row)
            for row in _all(
                conn.execute(
                    _room_query()
                    .where(rooms.c.id.in_(created))
                    .order_by(rooms.c.room_number)
                )
            )
        ]
    return views


@router.get("/rooms/{room_id}")
def get_room(
    room_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        row = _one(conn.execute(_room_query().where(rooms.c.id == room_id)))
        if row is None:
            raise HTTPException(status_code=404, detail="Room not found")
        _require_branch_access(user, row["branch_id"])
        branch = _get_branch(conn, row["branch_id"])
        locks = _active_locks_by_room(conn, [row["id"]])
    view = _room_view(row)
    view["branch_location"] = branch["location"] if branch else None
    view["active_lock"] = locks.get(row["id"])
    return view


@router.patch("/rooms/{room_id}")
def update_room(
    room_id: int,
    request: Request,
    payload: RoomUpdate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    values = payload.model_dump(exclude_unset=True)
    with get_connection() as conn:
        ticket = _ticket_gate(
            conn, request, user, payload.model_dump(exclude_unset=True, mode="json"), reason
        )
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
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
        if "room_type" in values and values["room_type"] != current["room_type"]:
            if values["room_type"] != "normal":
                category = conn.execute(
                    select(room_categories.c.id).where(
                        room_categories.c.branch_id == current["branch_id"],
                        func.lower(room_categories.c.name) == values["room_type"].lower(),
                    )
                ).first()
                if category is None:
                    raise HTTPException(
                        status_code=400,
                        detail="Room category not found in this branch. Add the category first.",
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
    room_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, {}, reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        current = _get_room(conn, room_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Room not found")
        has_stays = conn.execute(
            select(stays.c.id).where(stays.c.room_id == room_id).limit(1)
        ).first()
        if has_stays:
            raise HTTPException(
                status_code=409,
                detail="This room has stays. Keep the room, or delete its stays first.",
            )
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
    room_id: int,
    q: str | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    with get_connection() as conn:
        room_row = _one(conn.execute(_room_query().where(rooms.c.id == room_id)))
        if room_row is None:
            raise HTTPException(status_code=404, detail="Room not found")
        _require_branch_access(user, room_row["branch_id"])
        query = (
            _stay_query()
            .where(stays.c.room_id == room_id)
            .order_by(stays.c.check_in_date.desc(), stays.c.id.desc())
        )
        if q is not None and q.strip():
            term = f"%{q.strip().lower()}%"
            query = query.where(
                or_(
                    func.lower(customers.c.name).like(term),
                    func.lower(customers.c.phone_number).like(term),
                    func.lower(customers.c.review).like(term),
                    func.lower(stays.c.notes).like(term),
                )
            )
        stay_rows = _all(conn.execute(query))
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
                "notes": stay.get("notes"),
                "status": stay["status"],
            }
        )
    return {"room": _room_view(room_row), "history": history}
