"""Small shared helpers: row conversion, lookups and access checks."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import insert, select

from backend.tables import (
    audit_log,
    bookings,
    branches,
    ceos,
    customers,
    employees,
    floors,
    resources,
    rooms,
    stays,
)


def _one(result) -> dict[str, Any] | None:
    row = result.mappings().first()
    return dict(row) if row else None


def _all(result) -> list[dict[str, Any]]:
    return [dict(row) for row in result.mappings().all()]


def _clean(data: dict[str, Any]) -> dict[str, Any]:
    data = dict(data)
    data.pop("password", None)
    return data


def _unauthorized(detail: str = "Invalid or missing token") -> HTTPException:
    return HTTPException(
        status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def _get_ceo(conn, ceo_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(ceos).where(ceos.c.id == ceo_id)))


def _get_employee(conn, employee_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(employees).where(employees.c.id == employee_id)))


def _get_branch(conn, branch_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(branches).where(branches.c.id == branch_id)))


def _get_customer(conn, customer_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(customers).where(customers.c.id == customer_id)))


def _get_stay(conn, stay_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(stays).where(stays.c.id == stay_id)))


def _get_floor(conn, floor_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(floors).where(floors.c.id == floor_id)))


def _get_room(conn, room_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(rooms).where(rooms.c.id == room_id)))


def _get_booking(conn, booking_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(bookings).where(bookings.c.id == booking_id)))


def _get_resource(conn, resource_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(resources).where(resources.c.id == resource_id)))


def _validate_model(model, raw: dict[str, Any] | None):
    try:
        return model.model_validate(raw or {})
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _utcnow() -> datetime:
    """Naive UTC time, matching the timestamp columns in this project."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _branch_timezone(branch: dict[str, Any] | None) -> str:
    """Timezone name of a branch, defaulting to UTC."""
    if not branch:
        return "UTC"
    value = branch.get("timezone")
    return value if isinstance(value, str) and value.strip() else "UTC"


def _branch_today(branch: dict[str, Any] | None = None) -> date:
    """Today's date in the branch's timezone (falls back to UTC)."""
    from datetime import date as _date
    try:
        from zoneinfo import ZoneInfo
    except Exception:  # pragma: no cover
        ZoneInfo = None  # type: ignore
    tz_name = _branch_timezone(branch)
    if ZoneInfo is not None:
        try:
            return datetime.now(ZoneInfo(tz_name)).date()
        except Exception:
            pass
    return _date.today()


def _audit(
    conn,
    user: dict[str, Any],
    action: str,
    target_type: str | None = None,
    target_id: int | None = None,
    branch_id: int | None = None,
    before: Any = None,
    after: Any = None,
    note: str | None = None,
) -> None:
    """Write one immutable audit entry. Never raises on audit failure."""
    try:
        conn.execute(
            insert(audit_log).values(
                branch_id=branch_id,
                user_type=user.get("user_type") or "unknown",
                user_id=int(user.get("id") or 0),
                action=action,
                target_type=target_type,
                target_id=target_id,
                before=before if before is not None else {},
                after=after if after is not None else {},
                note=note,
                created_at=_utcnow(),
            )
        )
    except Exception:
        pass


def _token_response(token: str, user_type: str, role: str, user: dict[str, Any]) -> dict[str, Any]:
    response = {
        "access_token": token,
        "token_type": "bearer",
        "user_type": user_type,
        "role": role,
        "id": user["id"],
        "name": user["name"],
    }
    if "branch_id" in user:
        response["branch_id"] = user["branch_id"]
    return response


def _is_ceo(user: dict[str, Any]) -> bool:
    return user.get("user_type") == "ceo"


def _require_branch_access(user: dict[str, Any], branch_id: int) -> None:
    """Non-CEO users can only touch data that belongs to their own branch."""
    if _is_ceo(user):
        return
    if user.get("branch_id") != branch_id:
        raise HTTPException(status_code=403, detail="You can only access your own branch")


def _require_ceo(user: dict[str, Any], action: str) -> None:
    if not _is_ceo(user):
        raise HTTPException(status_code=403, detail=f"Only a CEO can {action}")


def _is_subset(allowed: list[str] | None, requested: list[str] | None) -> bool:
    allowed_set = set(allowed or [])
    if "*" in allowed_set:
        return True
    return set(requested or []).issubset(allowed_set)
