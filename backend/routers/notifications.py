"""In-app notifications for tasks."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, update

from backend.deps import require_permission
from backend.helpers import _all, _one
from backend.tables import notifications
from db.database import get_connection

router = APIRouter()


@router.get("/notifications")
def list_notifications(
    unread_only: bool = False,
    user: dict[str, Any] = Depends(require_permission),
) -> list[dict[str, Any]]:
    with get_connection() as conn:
        query = (
            select(notifications)
            .where(
                notifications.c.user_type == user["user_type"],
                notifications.c.user_id == user["id"],
            )
            .order_by(notifications.c.id.desc())
        )
        if unread_only:
            query = query.where(notifications.c.is_read.is_(False))
        return _all(conn.execute(query))


@router.post("/notifications/{notification_id}/read")
def read_notification(
    notification_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        row = _one(
            conn.execute(
                select(notifications).where(notifications.c.id == notification_id)
            )
        )
        if (
            row is None
            or row["user_type"] != user["user_type"]
            or row["user_id"] != user["id"]
        ):
            raise HTTPException(status_code=404, detail="Notification not found")
        if row["is_read"]:
            return row
        row = _one(
            conn.execute(
                update(notifications)
                .where(notifications.c.id == notification_id)
                .values(is_read=True, read_at=func.now())
                .returning(notifications)
            )
        )
    return row
