"""Branch endpoints. Non-CEO changes go through tickets."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from backend.deps import require_permission
from backend.helpers import (
    _all,
    _get_branch,
    _get_employee,
    _is_ceo,
    _one,
    _require_branch_access,
    _require_ceo,
)
from backend.models import BranchCreate, BranchUpdate
from backend.services.tickets import _clean_ticket, _ticket_gate
from backend.tables import branches
from db.database import get_connection

router = APIRouter()


@router.post("/branches", status_code=201)
def create_branch(
    request: Request,
    payload: BranchCreate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    data = payload.model_dump()
    body_reason = data.pop("reason", None)
    with get_connection() as conn:
        raw = payload.model_dump(exclude_unset=True)
        ticket = _ticket_gate(conn, request, user, None, raw, body_reason or reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        _require_ceo(user, "create branches")
        if data.get("manager_id") is not None and _get_employee(conn, data["manager_id"]) is None:
            raise HTTPException(status_code=404, detail="Manager employee not found")
        row = _one(conn.execute(insert(branches).values(**data).returning(branches)))
    return row


@router.get("/branches")
def list_branches(user: dict[str, Any] = Depends(require_permission)) -> list[dict[str, Any]]:
    with get_connection() as conn:
        query = select(branches).order_by(branches.c.id)
        if not _is_ceo(user):
            query = query.where(branches.c.id == user["branch_id"])
        return _all(conn.execute(query))


@router.get("/branches/{branch_id}")
def get_branch(
    branch_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        row = _get_branch(conn, branch_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Branch not found")
    _require_branch_access(user, row["id"])
    return row


@router.patch("/branches/{branch_id}")
def update_branch(
    branch_id: int,
    request: Request,
    payload: BranchUpdate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    values = payload.model_dump(exclude_unset=True)
    body_reason = values.pop("reason", None)
    with get_connection() as conn:
        ticket = _ticket_gate(
            conn, request, user, branch_id, values, body_reason or reason
        )
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        current = _get_branch(conn, branch_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        _require_branch_access(user, current["id"])
        if values.get("manager_id") is not None:
            manager = _get_employee(conn, values["manager_id"])
            if manager is None:
                raise HTTPException(status_code=404, detail="Manager employee not found")
            if not _is_ceo(user) and manager["branch_id"] != current["id"]:
                raise HTTPException(
                    status_code=403, detail="Manager must be an employee of your branch"
                )
        if not values:
            return current
        row = _one(
            conn.execute(
                update(branches)
                .where(branches.c.id == branch_id)
                .values(**values)
                .returning(branches)
            )
        )
    return row


@router.delete("/branches/{branch_id}")
def delete_branch(
    branch_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, branch_id, {}, reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        _require_ceo(user, "delete branches")
        try:
            row = _one(
                conn.execute(
                    delete(branches).where(branches.c.id == branch_id).returning(branches.c.id)
                )
            )
        except IntegrityError:
            raise HTTPException(
                status_code=409, detail="Branch still has employees, customers, stays or bookings. Move or delete them first."
            )
    if row is None:
        raise HTTPException(status_code=404, detail="Branch not found")
    return {"deleted": True, "id": row["id"]}
