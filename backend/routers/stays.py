"""Stay endpoints, including check-in and check-out. Non-CEO writes go through tickets."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, insert, select, update

from backend.deps import require_permission
from backend.helpers import (
    _all,
    _audit,
    _branch_today,
    _get_branch,
    _get_customer,
    _get_room,
    _get_stay,
    _is_ceo,
    _one,
    _require_branch_access,
)
from backend.services.hotel import _active_locks_by_room
from backend.models import StayCreate, StayUpdate
from backend.services.hotel import (
    STAY_STATUSES,
    _fetch_stay_view,
    _room_conflicts,
    _stay_query,
    _stay_view,
)
from backend.services.tickets import _clean_ticket, _ticket_gate
from backend.tables import rooms, stays
from db.database import get_connection

router = APIRouter()


@router.post("/stays", status_code=201)
def create_stay(
    request: Request,
    payload: StayCreate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    data = payload.model_dump()
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, payload.model_dump(mode="json"), reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        customer = _get_customer(conn, data["customer_id"])
        if customer is None:
            raise HTTPException(status_code=404, detail="Customer not found")
        branch_id = data["branch_id"] or customer["branch_id"]
        if branch_id != customer["branch_id"]:
            raise HTTPException(
                status_code=400, detail="Stay branch must match the customer's branch"
            )
        _require_branch_access(user, branch_id)
        data["branch_id"] = branch_id
        room_id = data.get("room_id")
        if room_id is not None:
            room = _get_room(conn, room_id)
            if room is None:
                raise HTTPException(status_code=404, detail="Room not found")
            if room["branch_id"] != branch_id:
                raise HTTPException(
                    status_code=400, detail="Room must belong to the stay branch"
                )
            locks = _active_locks_by_room(conn, [room_id])
            if locks:
                raise HTTPException(
                    status_code=409, detail="This room is locked and cannot be used"
                )
            conflicts = _room_conflicts(
                conn, [room_id], data["check_in_date"], data["check_out_date"]
            )
            if conflicts:
                raise HTTPException(
                    status_code=409,
                    detail="This room already has another active stay in these dates",
                )
            if data.get("room_type") is None:
                data["room_type"] = room["room_type"]
            if data.get("room_number") is None:
                data["room_number"] = room["room_number"]
        row = _one(conn.execute(insert(stays).values(**data).returning(stays)))
        _audit(
            conn,
            user,
            "create_stay",
            "stay",
            row["id"],
            branch_id,
            None,
            dict(row),
        )
        view = _fetch_stay_view(conn, row["id"])
    return view or _stay_view(row)


@router.get("/stays")
def list_stays(
    customer_id: int | None = None,
    branch_id: int | None = None,
    status: str | None = None,
    room_id: int | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> list[dict[str, Any]]:
    if branch_id is not None and not _is_ceo(user) and branch_id != user["branch_id"]:
        raise HTTPException(status_code=403, detail="You can only access your own branch")
    if status is not None and status not in STAY_STATUSES:
        raise HTTPException(
            status_code=400,
            detail="status must be upcoming, check_in_pending, checked_in, check_out_pending or checked_out",
        )
    query = _stay_query().order_by(stays.c.id)
    if not _is_ceo(user):
        query = query.where(stays.c.branch_id == user["branch_id"])
    elif branch_id is not None:
        query = query.where(stays.c.branch_id == branch_id)
    if customer_id is not None:
        query = query.where(stays.c.customer_id == customer_id)
    if room_id is not None:
        query = query.where(stays.c.room_id == room_id)
    with get_connection() as conn:
        rows = _all(conn.execute(query))
    views = [_stay_view(row) for row in rows]
    if status is not None:
        views = [view for view in views if view["status"] == status]
    return views


@router.get("/stays/{stay_id}")
def get_stay(
    stay_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        row = _one(conn.execute(_stay_query().where(stays.c.id == stay_id)))
    if row is None:
        raise HTTPException(status_code=404, detail="Stay not found")
    _require_branch_access(user, row["branch_id"])
    return _stay_view(row)


@router.patch("/stays/{stay_id}")
def update_stay(
    stay_id: int,
    request: Request,
    payload: StayUpdate,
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
        locked_stay = _one(
            conn.execute(
                select(stays).where(stays.c.id == stay_id).with_for_update()
            )
        )
        if locked_stay is None:
            raise HTTPException(status_code=404, detail="Stay not found")
        current = locked_stay
        _require_branch_access(user, current["branch_id"])
        for key in ("check_in_date", "check_out_date"):
            if key in values and values[key] is None:
                values.pop(key)
        new_in = values.get("check_in_date", current["check_in_date"])
        new_out = values.get("check_out_date", current["check_out_date"])
        if new_out < new_in:
            raise HTTPException(
                status_code=400, detail="check_out_date must not be before check_in_date"
            )
        if current["room_id"] is not None:
            _one(
                conn.execute(
                    select(rooms).where(rooms.c.id == current["room_id"]).with_for_update()
                )
            )
            locks = _active_locks_by_room(conn, [current["room_id"]])
            if locks:
                raise HTTPException(
                    status_code=409, detail="This room is locked and cannot be changed"
                )
            conflicts = _room_conflicts(
                conn, [current["room_id"]], new_in, new_out, exclude_stay_id=stay_id
            )
            if conflicts:
                raise HTTPException(
                    status_code=409,
                    detail="This room already has another active stay in these dates",
                )
        if not values:
            return _fetch_stay_view(conn, stay_id) or _stay_view(current)
        row = _one(
            conn.execute(
                update(stays).where(stays.c.id == stay_id).values(**values).returning(stays)
            )
        )
        _audit(
            conn,
            user,
            "update_stay",
            "stay",
            stay_id,
            current["branch_id"],
            dict(current),
            dict(row) if row else None,
        )
        view = _fetch_stay_view(conn, stay_id)
    return view or _stay_view(row)


@router.delete("/stays/{stay_id}")
def delete_stay(
    stay_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, {}, reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        current = _get_stay(conn, stay_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Stay not found")
        _require_branch_access(user, current["branch_id"])
        row = _one(
            conn.execute(delete(stays).where(stays.c.id == stay_id).returning(stays.c.id))
        )
    return {"deleted": True, "id": row["id"]}


@router.post("/stays/{stay_id}/check-in")
def check_in_stay(
    stay_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, {}, reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        locked_stay = _one(
            conn.execute(
                select(stays).where(stays.c.id == stay_id).with_for_update()
            )
        )
        if locked_stay is None:
            raise HTTPException(status_code=404, detail="Stay not found")
        current = locked_stay
        _require_branch_access(user, current["branch_id"])
        branch = _get_branch(conn, current["branch_id"])
        today = _branch_today(branch)
        if current["check_out_at"] is not None:
            raise HTTPException(status_code=409, detail="This stay is already checked out")
        if current["check_in_at"] is not None:
            raise HTTPException(status_code=409, detail="This stay is already checked in")
        if today < current["check_in_date"]:
            raise HTTPException(
                status_code=400,
                detail=f"Check-in is allowed from {current['check_in_date']}",
            )
        if current["check_out_date"] > current["check_in_date"] and today >= current["check_out_date"]:
            raise HTTPException(
                status_code=400,
                detail="The check-out date has passed. Update the stay dates before check-in.",
            )
        conn.execute(
            update(stays).where(stays.c.id == stay_id).values(check_in_at=func.now())
        )
        _audit(
            conn,
            user,
            "check_in_stay",
            "stay",
            stay_id,
            current["branch_id"],
            dict(current),
            {"check_in_at": "now"},
        )
        view = _fetch_stay_view(conn, stay_id)
    return view


@router.post("/stays/{stay_id}/check-out")
def check_out_stay(
    stay_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, {}, reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        locked_stay = _one(
            conn.execute(
                select(stays).where(stays.c.id == stay_id).with_for_update()
            )
        )
        if locked_stay is None:
            raise HTTPException(status_code=404, detail="Stay not found")
        current = locked_stay
        _require_branch_access(user, current["branch_id"])
        if current["check_out_at"] is not None:
            raise HTTPException(status_code=409, detail="This stay is already checked out")
        if current["check_in_at"] is None:
            raise HTTPException(status_code=400, detail="The guest has not checked in yet")
        conn.execute(
            update(stays).where(stays.c.id == stay_id).values(check_out_at=func.now())
        )
        _audit(
            conn,
            user,
            "check_out_stay",
            "stay",
            stay_id,
            current["branch_id"],
            dict(current),
            {"check_out_at": "now"},
        )
        view = _fetch_stay_view(conn, stay_id)
    return view
