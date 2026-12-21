"""Ticket endpoints: employees raise them, CEOs accept or decline."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from backend.deps import require_permission
from backend.helpers import _all, _is_ceo
from backend.models import TicketCreate, TicketReview
from backend.services.tickets import (
    TICKET_STATUSES,
    _clean_ticket,
    _get_ticket,
    _raise_ticket,
    _review_ticket,
)
from backend.tables import tickets
from db.database import get_connection

router = APIRouter()


@router.post("/tickets", status_code=201)
def create_ticket(
    payload: TicketCreate, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        row = _raise_ticket(
            conn, user, payload.action, payload.target_id, payload.payload, payload.reason
        )
    return _clean_ticket(row)


@router.get("/tickets")
def list_tickets(
    status: str | None = None, user: dict[str, Any] = Depends(require_permission)
) -> list[dict[str, Any]]:
    if status is not None and status not in TICKET_STATUSES:
        raise HTTPException(status_code=400, detail="status must be pending, accepted or declined")
    with get_connection() as conn:
        query = select(tickets).order_by(tickets.c.id)
        if not _is_ceo(user):
            query = query.where(tickets.c.requested_by == user["id"])
        if status is not None:
            query = query.where(tickets.c.status == status)
        rows = _all(conn.execute(query))
    return [_clean_ticket(row) for row in rows]


@router.get("/tickets/{ticket_id}")
def get_ticket(
    ticket_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        row = _get_ticket(conn, ticket_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if not _is_ceo(user) and row["requested_by"] != user["id"]:
        raise HTTPException(status_code=403, detail="You can only view your own tickets")
    return _clean_ticket(row)


@router.post("/tickets/{ticket_id}/accept")
def accept_ticket(
    ticket_id: int,
    payload: TicketReview | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    return _review_ticket(ticket_id, payload, user, accept=True)


@router.post("/tickets/{ticket_id}/decline")
def decline_ticket(
    ticket_id: int,
    payload: TicketReview | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    return _review_ticket(ticket_id, payload, user, accept=False)
