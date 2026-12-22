"""Stay, room and booking views used by several routers."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import and_, or_, select

from backend.helpers import _all, _get_branch, _one
from backend.tables import branches, customers, floors, room_locks, rooms, stays


STAY_STATUSES = ("upcoming", "check_in_pending", "checked_in", "check_out_pending", "checked_out")


def _stay_view(row: dict[str, Any]) -> dict[str, Any]:
    """Add check-in/check-out state to a stay row.

    Status values:
    - upcoming: check-in date is in the future
    - check_in_pending: arrival date reached, guest has not checked in yet
    - checked_in: guest checked in, check-out date not reached
    - check_out_pending: guest checked in and the check-out date is today or past
    - checked_out: guest checked out, or the stay dates are in the past
    """
    data = dict(row)
    today = date.today()
    check_in_at = data.get("check_in_at")
    check_out_at = data.get("check_out_at")
    if check_out_at is not None:
        status = "checked_out"
    elif check_in_at is not None:
        status = "check_out_pending" if today >= data["check_out_date"] else "checked_in"
    elif data["check_out_date"] <= today:
        status = "checked_out"
    elif today < data["check_in_date"]:
        status = "upcoming"
    else:
        status = "check_in_pending"
    data["status"] = status
    data["check_in_pending"] = status in ("upcoming", "check_in_pending")
    data["check_out_pending"] = status == "check_out_pending"
    data["checked_in"] = status in ("checked_in", "check_out_pending")
    data["checked_out"] = status == "checked_out"
    data["can_check_in"] = (
        check_in_at is None
        and check_out_at is None
        and data["check_in_date"] <= today < data["check_out_date"]
    )
    data["can_check_out"] = check_in_at is not None and check_out_at is None
    return data


def _stay_query():
    return (
        select(
            stays,
            customers.c.name.label("customer_name"),
            customers.c.phone_number.label("customer_phone"),
            customers.c.review.label("customer_review"),
            branches.c.location.label("branch_location"),
            floors.c.name.label("floor_name"),
        )
        .select_from(
            stays.join(customers, stays.c.customer_id == customers.c.id)
            .join(branches, stays.c.branch_id == branches.c.id)
            .join(rooms, stays.c.room_id == rooms.c.id, isouter=True)
            .join(floors, rooms.c.floor_id == floors.c.id, isouter=True)
        )
    )


def _fetch_stay_view(conn, stay_id: int) -> dict[str, Any] | None:
    row = _one(conn.execute(_stay_query().where(stays.c.id == stay_id)))
    return _stay_view(row) if row else None


def _room_query():
    return select(
        rooms,
        floors.c.name.label("floor_name"),
        floors.c.floor_number.label("floor_number"),
    ).select_from(rooms.join(floors, rooms.c.floor_id == floors.c.id))


def _room_view(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["facilities"] = data.get("facilities") or []
    data["packages"] = data.get("packages") or []
    return data


def _room_lock_view(row: dict[str, Any]) -> dict[str, Any]:
    return dict(row)


def _active_locks_by_room(conn, room_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Return the active lock (if any) for each room id."""
    if not room_ids:
        return {}
    rows = _all(
        conn.execute(
            select(room_locks)
            .where(
                room_locks.c.room_id.in_(room_ids),
                room_locks.c.released_at.is_(None),
            )
            .order_by(room_locks.c.id.desc())
        )
    )
    locks: dict[int, dict[str, Any]] = {}
    for row in rows:
        locks.setdefault(row["room_id"], _room_lock_view(row))
    return locks


def _room_conflicts(
    conn,
    room_ids: list[int],
    check_in_date: date,
    check_out_date: date,
    exclude_stay_id: int | None = None,
) -> dict[int, list[dict[str, Any]]]:
    """Find active stays that block the given rooms for the date range."""
    if not room_ids:
        return {}
    query = (
        select(
            stays.c.room_id,
            stays.c.id,
            stays.c.customer_id,
            stays.c.check_in_date,
            stays.c.check_out_date,
            stays.c.check_in_at,
            stays.c.check_out_at,
            customers.c.name.label("customer_name"),
        )
        .select_from(stays.join(customers, stays.c.customer_id == customers.c.id))
        .where(
            stays.c.room_id.in_(room_ids),
            stays.c.check_out_at.is_(None),
            or_(
                and_(
                    stays.c.check_in_date < check_out_date,
                    stays.c.check_out_date > check_in_date,
                ),
                stays.c.check_in_at.is_not(None),
            ),
        )
    )
    if exclude_stay_id is not None:
        query = query.where(stays.c.id != exclude_stay_id)
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in _all(conn.execute(query)):
        grouped.setdefault(row["room_id"], []).append(_stay_view(row))
    return grouped


def _booking_view(conn, booking: dict[str, Any]) -> dict[str, Any]:
    stay_rows = [
        _stay_view(row)
        for row in _all(
            conn.execute(
                _stay_query().where(stays.c.booking_id == booking["id"]).order_by(stays.c.id)
            )
        )
    ]
    customer_ids = list(dict.fromkeys(stay["customer_id"] for stay in stay_rows))
    guests: list[dict[str, Any]] = []
    if customer_ids:
        guests = _all(
            conn.execute(
                select(customers).where(customers.c.id.in_(customer_ids)).order_by(customers.c.id)
            )
        )
    room_ids = list(dict.fromkeys(stay["room_id"] for stay in stay_rows if stay["room_id"]))
    room_list: list[dict[str, Any]] = []
    if room_ids:
        room_rows = _all(
            conn.execute(
                _room_query()
                .where(rooms.c.id.in_(room_ids))
                .order_by(floors.c.floor_number, rooms.c.room_number)
            )
        )
        room_by_id = {row["id"]: _room_view(row) for row in room_rows}
        room_list = [room_by_id[room_id] for room_id in room_ids if room_id in room_by_id]

    statuses = [stay["status"] for stay in stay_rows]
    if statuses and all(status == "checked_out" for status in statuses):
        booking_status = "completed"
    elif any(status != "upcoming" for status in statuses):
        booking_status = "in_progress"
    else:
        booking_status = "booked"

    branch = _get_branch(conn, booking["branch_id"])
    data = dict(booking)
    data["branch_location"] = branch["location"] if branch else None
    data["guests"] = guests
    data["rooms"] = room_list
    data["stays"] = stay_rows
    data["status"] = booking_status
    return data
