"""Branch inventory resources.

The CEO picks a branch and sees its resources. A CEO can add, edit and delete
resources directly. A non-CEO write goes through a ticket. The CEO can also
ask the branch manager to fill a resource up: that makes a task, and the new
quantity is applied only when the CEO approves the task.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, insert, select, update

from backend.deps import require_permission
from backend.helpers import (
    _all,
    _audit,
    _get_branch,
    _get_employee,
    _get_resource,
    _is_ceo,
    _one,
    _require_branch_access,
    _require_ceo,
    _utcnow,
)
from backend.models import ResourceCreate, ResourceRequest, ResourceUpdate
from backend.services.tasks import _create_task, _task_view_for
from backend.services.tickets import _clean_ticket, _ticket_gate
from backend.tables import branches, resources
from db.database import get_connection

router = APIRouter()


def _resource_query():
    return select(
        resources,
        branches.c.location.label("branch_location"),
    ).select_from(resources.join(branches, resources.c.branch_id == branches.c.id))


def _fetch_resource(conn, resource_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(_resource_query().where(resources.c.id == resource_id)))


def _name_in_use(
    conn, branch_id: int, name: str, exclude_id: int | None = None
) -> bool:
    query = select(resources.c.id).where(
        resources.c.branch_id == branch_id,
        func.lower(resources.c.name) == name.lower(),
    )
    if exclude_id is not None:
        query = query.where(resources.c.id != exclude_id)
    return conn.execute(query).first() is not None


@router.get("/resources")
def list_resources(
    branch_id: int | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> list[dict[str, Any]]:
    if branch_id is not None and not _is_ceo(user) and branch_id != user["branch_id"]:
        raise HTTPException(status_code=403, detail="You can only access your own branch")
    with get_connection() as conn:
        query = _resource_query().order_by(
            resources.c.branch_id, func.lower(resources.c.name), resources.c.id
        )
        if not _is_ceo(user):
            query = query.where(resources.c.branch_id == user["branch_id"])
        elif branch_id is not None:
            query = query.where(resources.c.branch_id == branch_id)
        return _all(conn.execute(query))


@router.get("/resources/{resource_id}")
def get_resource(
    resource_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        row = _fetch_resource(conn, resource_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    _require_branch_access(user, row["branch_id"])
    return row


@router.post("/resources", status_code=201)
def create_resource(
    request: Request,
    payload: ResourceCreate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        raw = payload.model_dump(exclude_unset=True, mode="json")
        ticket = _ticket_gate(conn, request, user, raw, payload.reason or reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        if _get_branch(conn, payload.branch_id) is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        _require_branch_access(user, payload.branch_id)
        if _name_in_use(conn, payload.branch_id, payload.name):
            raise HTTPException(
                status_code=409, detail="This resource already exists in the branch"
            )
        now = _utcnow()
        row = _one(
            conn.execute(
                insert(resources)
                .values(
                    branch_id=payload.branch_id,
                    name=payload.name,
                    quantity=payload.quantity,
                    unit=payload.unit,
                    notes=payload.notes,
                    created_at=now,
                    updated_at=now,
                )
                .returning(resources.c.id)
            )
        )
        _audit(
            conn,
            user,
            "create_resource",
            "resource",
            row["id"],
            payload.branch_id,
            None,
            payload.model_dump(mode="json"),
        )
        return _fetch_resource(conn, row["id"])


@router.patch("/resources/{resource_id}")
def update_resource(
    resource_id: int,
    request: Request,
    payload: ResourceUpdate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        raw = payload.model_dump(exclude_unset=True, mode="json")
        ticket = _ticket_gate(conn, request, user, raw, payload.reason or reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        current = _get_resource(conn, resource_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Resource not found")
        _require_branch_access(user, current["branch_id"])
        values = payload.model_dump(exclude_unset=True)
        values.pop("reason", None)
        for key in ("name", "quantity"):
            if key in values and values[key] is None:
                values.pop(key)
        if not values:
            return _fetch_resource(conn, resource_id) or current
        if "name" in values and values["name"].lower() != current["name"].lower():
            if _name_in_use(conn, current["branch_id"], values["name"], resource_id):
                raise HTTPException(
                    status_code=409, detail="This resource already exists in the branch"
                )
        values["updated_at"] = _utcnow()
        conn.execute(
            update(resources).where(resources.c.id == resource_id).values(**values)
        )
        _audit(
            conn,
            user,
            "update_resource",
            "resource",
            resource_id,
            current["branch_id"],
            dict(current),
            values,
        )
        return _fetch_resource(conn, resource_id)


@router.delete("/resources/{resource_id}")
def delete_resource(
    resource_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, {}, reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        current = _get_resource(conn, resource_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Resource not found")
        _require_branch_access(user, current["branch_id"])
        conn.execute(delete(resources).where(resources.c.id == resource_id))
        _audit(
            conn,
            user,
            "delete_resource",
            "resource",
            resource_id,
            current["branch_id"],
            dict(current),
            None,
        )
    return {"deleted": True, "id": resource_id}


@router.post("/resources/{resource_id}/request", status_code=201)
def request_resource_fill(
    resource_id: int,
    payload: ResourceRequest,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    """CEO asks the branch manager to fill a resource up, as a task."""
    _require_ceo(user, "ask a manager to fill a resource")
    with get_connection() as conn:
        resource = _get_resource(conn, resource_id)
        if resource is None:
            raise HTTPException(status_code=404, detail="Resource not found")
        branch = _get_branch(conn, resource["branch_id"])
        if branch is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        manager = (
            _get_employee(conn, branch["manager_id"])
            if branch.get("manager_id")
            else None
        )
        if manager is None:
            raise HTTPException(
                status_code=409,
                detail="This branch has no manager. Set a manager on the Branches page first.",
            )
        unit = f" {resource['unit']}" if resource.get("unit") else ""
        title = f"Fill up {resource['name']} to {payload.quantity}{unit}"
        description = (
            f"Inventory task for {branch['location']} (branch #{branch['id']}). "
            f"Current quantity: {resource['quantity']}{unit}. "
            f"Fill it up to: {payload.quantity}{unit}."
        )
        if payload.note:
            description += f" Note: {payload.note}"
        task = _create_task(
            conn,
            user,
            title=title,
            description=description,
            assignee=manager,
            timer_minutes=payload.timer_minutes,
        )
        _audit(
            conn,
            user,
            "request_resource_fill",
            "resource",
            resource["id"],
            resource["branch_id"],
            {"quantity": resource["quantity"]},
            {"quantity": payload.quantity},
        )
        return {
            "resource_id": resource["id"],
            "task": _task_view_for(conn, task, user),
        }
