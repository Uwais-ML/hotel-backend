"""Room locking. A CEO lock always beats an employee lock.

Locking and unlocking are immediate actions (no ticket), so a manager can lock
a room at once. A manager can never change or remove a CEO lock. When a CEO
locks a room that a manager already locked, the manager lock ends and the CEO
lock takes its place.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import insert, select, update

from backend.deps import require_permission
from backend.helpers import (
    _all,
    _audit,
    _get_room,
    _is_ceo,
    _one,
    _require_branch_access,
    _utcnow,
)
from backend.models import RoomLockCreate, RoomUnlock
from backend.services.hotel import _room_lock_view
from backend.tables import room_locks, rooms
from db.database import get_connection

router = APIRouter()


def _active_lock(conn, room_id: int) -> dict[str, Any] | None:
    return _one(
        conn.execute(
            select(room_locks)
            .where(
                room_locks.c.room_id == room_id,
                room_locks.c.released_at.is_(None),
            )
            .order_by(room_locks.c.id.desc())
            .limit(1)
        )
    )


def _lock_room_row(conn, room_id: int) -> dict[str, Any] | None:
    """Lock the room row so two lock or unlock calls run one after the other."""
    return _one(
        conn.execute(
            select(rooms).where(rooms.c.id == room_id).with_for_update()
        )
    )


def _actor_type(user: dict[str, Any]) -> str:
    return "ceo" if _is_ceo(user) else "employee"


@router.get("/rooms/{room_id}/locks")
def list_room_locks(
    room_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        room = _get_room(conn, room_id)
        if room is None:
            raise HTTPException(status_code=404, detail="Room not found")
        _require_branch_access(user, room["branch_id"])
        rows = _all(
            conn.execute(
                select(room_locks)
                .where(room_locks.c.room_id == room_id)
                .order_by(room_locks.c.id.desc())
            )
        )
    history = [_room_lock_view(row) for row in rows]
    active = next((item for item in history if item["released_at"] is None), None)
    return {"room_id": room_id, "active": active, "history": history}


@router.post("/rooms/{room_id}/lock", status_code=201)
def lock_room(
    room_id: int,
    payload: RoomLockCreate | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    reason = payload.reason if payload else None
    with get_connection() as conn:
        room = _lock_room_row(conn, room_id)
        if room is None:
            raise HTTPException(status_code=404, detail="Room not found")
        _require_branch_access(user, room["branch_id"])
        now = _utcnow()
        ceo = _is_ceo(user)
        active = _active_lock(conn, room_id)
        if active is not None:
            if active["locked_by_type"] == "ceo" and not ceo:
                raise HTTPException(
                    status_code=409,
                    detail="This room is locked by the CEO. Only a CEO can change or remove this lock.",
                )
            if active["locked_by_type"] == "employee" and not ceo:
                raise HTTPException(
                    status_code=409,
                    detail=f"This room is already locked by {active['locked_by_name']}. A CEO can override it.",
                )
            # A CEO lock takes priority: end the old lock (employee lock or an
            # older CEO lock) and start the new CEO lock.
            note = (
                "Overridden by a CEO lock"
                if active["locked_by_type"] == "employee"
                else "Replaced by a newer CEO lock"
            )
            conn.execute(
                update(room_locks)
                .where(room_locks.c.id == active["id"])
                .values(
                    released_at=now,
                    released_by_type="ceo",
                    released_by_id=user["id"],
                    release_note=note,
                )
            )
        row = _one(
            conn.execute(
                insert(room_locks)
                .values(
                    room_id=room["id"],
                    branch_id=room["branch_id"],
                    locked_by_type=_actor_type(user),
                    locked_by_id=user["id"],
                    locked_by_name=user["name"],
                    reason=reason,
                    locked_at=now,
                )
                .returning(room_locks)
            )
        )
        _audit(
            conn,
            user,
            "lock_room",
            "room",
            room_id,
            room["branch_id"],
            None,
            dict(row),
        )
    return _room_lock_view(row)


@router.post("/rooms/{room_id}/unlock")
def unlock_room(
    room_id: int,
    payload: RoomUnlock | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    note = payload.note if payload else None
    with get_connection() as conn:
        room = _lock_room_row(conn, room_id)
        if room is None:
            raise HTTPException(status_code=404, detail="Room not found")
        _require_branch_access(user, room["branch_id"])
        active = _active_lock(conn, room_id)
        if active is None:
            raise HTTPException(status_code=409, detail="This room is not locked")
        ceo = _is_ceo(user)
        if active["locked_by_type"] == "ceo" and not ceo:
            raise HTTPException(
                status_code=409,
                detail="This room is locked by the CEO. Only a CEO can remove this lock.",
            )
        if (
            active["locked_by_type"] == "employee"
            and not ceo
            and active["locked_by_id"] != user["id"]
        ):
            raise HTTPException(
                status_code=409,
                detail=f"This room is locked by {active['locked_by_name']}. Only that employee or a CEO can unlock it.",
            )
        row = _one(
            conn.execute(
                update(room_locks)
                .where(room_locks.c.id == active["id"])
                .values(
                    released_at=_utcnow(),
                    released_by_type=_actor_type(user),
                    released_by_id=user["id"],
                    release_note=note,
                )
                .returning(room_locks)
            )
        )
        _audit(
            conn,
            user,
            "unlock_room",
            "room",
            room_id,
            room["branch_id"],
            None,
            dict(row),
        )
    return {"unlocked": True, "room_id": room_id, "lock": _room_lock_view(row)}
