"""Employee endpoints. Access comes from the endpoint list, not from the role name.

Non-CEO changes go through tickets.
"""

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
    _clean,
    _get_branch,
    _get_employee,
    _is_ceo,
    _is_subset,
    _one,
    _require_branch_access,
)
from backend.models import EmployeeCreate, EmployeeUpdate
from backend.security import hash_password
from backend.services.tickets import _clean_ticket, _ticket_gate
from backend.tables import employees
from db.database import get_connection

router = APIRouter()


@router.post("/employees", status_code=201)
def create_employee(
    request: Request,
    payload: EmployeeCreate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    data = payload.model_dump()
    body_reason = data.pop("reason", None)
    email = data["email"].strip().lower()
    manager_id = data["manager_id"]

    with get_connection() as conn:
        raw = payload.model_dump(exclude_unset=True, mode="json")
        ticket = _ticket_gate(conn, request, user, raw, body_reason or reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))

        if not _is_ceo(user):
            if data["branch_id"] != user["branch_id"]:
                raise HTTPException(
                    status_code=403, detail="You can only add employees to your own branch"
                )
            requested = data["permissions"] or []
            if not _is_subset(user["permissions"], requested):
                raise HTTPException(
                    status_code=403, detail="You cannot grant permissions you do not have"
                )

        branch = _get_branch(conn, data["branch_id"])
        if branch is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        if "manager_id" not in payload.model_fields_set:
            manager_id = branch["manager_id"]
        if manager_id is not None:
            manager = _get_employee(conn, manager_id)
            if manager is None:
                raise HTTPException(status_code=404, detail="Manager employee not found")
            if not _is_ceo(user) and manager["branch_id"] != user["branch_id"]:
                raise HTTPException(
                    status_code=403, detail="Manager must be an employee of your branch"
                )
        # The role is only a free name for the person. Access is the endpoint list.
        data["permissions"] = list(data["permissions"] or [])
        data["email"] = email
        data["manager_id"] = manager_id
        data["password"] = hash_password(data["password"])
        try:
            row = _one(conn.execute(insert(employees).values(**data).returning(employees)))
        except IntegrityError:
            raise HTTPException(status_code=409, detail="Employee email already exists")
    return _clean(row)


@router.get("/employees")
def list_employees(user: dict[str, Any] = Depends(require_permission)) -> list[dict[str, Any]]:
    with get_connection() as conn:
        query = select(employees).order_by(employees.c.id)
        if not _is_ceo(user):
            query = query.where(employees.c.branch_id == user["branch_id"])
        rows = _all(conn.execute(query))
    return [_clean(row) for row in rows]


@router.get("/employees/{employee_id}")
def get_employee(
    employee_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        row = _get_employee(conn, employee_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    _require_branch_access(user, row["branch_id"])
    return _clean(row)


@router.patch("/employees/{employee_id}")
def update_employee(
    employee_id: int,
    request: Request,
    payload: EmployeeUpdate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    raw = payload.model_dump(exclude_unset=True, mode="json")
    values = dict(raw)
    body_reason = values.pop("reason", None)
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, raw, body_reason or reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        current = _get_employee(conn, employee_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Employee not found")
        if not _is_ceo(user):
            raise HTTPException(status_code=403, detail="This change needs a CEO ticket")

        if "branch_id" in values and values["branch_id"] is not None:
            if _get_branch(conn, values["branch_id"]) is None:
                raise HTTPException(status_code=404, detail="Branch not found")
        if values.get("manager_id") is not None:
            if values["manager_id"] == employee_id:
                raise HTTPException(status_code=400, detail="An employee cannot be their own manager")
            manager = _get_employee(conn, values["manager_id"])
            if manager is None:
                raise HTTPException(status_code=404, detail="Manager employee not found")
        if "email" in values:
            values["email"] = values["email"].strip().lower()
        if "password" in values:
            values["password"] = hash_password(values["password"])
        for key in ("name", "email", "role", "salary", "password", "branch_id"):
            if key in values and values[key] is None:
                values.pop(key)
        if "permissions" in values and values["permissions"] is None:
            values["permissions"] = current["permissions"] or []
        if not values:
            return _clean(current)
        try:
            row = _one(
                conn.execute(
                    update(employees)
                    .where(employees.c.id == employee_id)
                    .values(**values)
                    .returning(employees)
                )
            )
        except IntegrityError:
            raise HTTPException(status_code=409, detail="Employee email already exists")
    return _clean(row)


@router.delete("/employees/{employee_id}")
def delete_employee(
    employee_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, {}, reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        current = _get_employee(conn, employee_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Employee not found")
        if not _is_ceo(user):
            raise HTTPException(status_code=403, detail="This change needs a CEO ticket")
        row = _one(
            conn.execute(
                delete(employees).where(employees.c.id == employee_id).returning(employees.c.id)
            )
        )
    return {"deleted": True, "id": row["id"]}
