"""Tickets: managers raise them, any CEO can accept or decline."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from backend.helpers import (
    _get_branch,
    _get_employee,
    _is_ceo,
    _is_subset,
    _one,
    _require_ceo,
    _validate_model,
)
from backend.models import (
    BranchCreate,
    BranchUpdate,
    EmployeeCreate,
    EmployeeUpdate,
    TicketReview,
)
from backend.security import hash_password
from backend.tables import branches, employees, tickets
from db.database import (
    endpoint_matches,
    get_connection,
    major_endpoint_action,
    role_permissions,
)


# ---------------------------------------------------------------------------
# Tickets: managers raise them, any CEO can accept or decline
# ---------------------------------------------------------------------------

TICKET_STATUSES = ("pending", "accepted", "declined")
TICKET_ACTIONS = (
    "create_branch",
    "update_branch",
    "delete_branch",
    "create_employee",
    "update_employee",
    "delete_employee",
)


def _ticket_gate(
    conn,
    request: Request,
    user: dict[str, Any],
    target_id: int | None,
    raw_payload: dict[str, Any] | None,
    reason: str | None,
) -> dict[str, Any] | None:
    """Central check for major endpoints listed in db.schema.json.

    1. A CEO acts directly.
    2. Only an endpoint listed under major_endpoints needs CEO approval.
    3. The caller must hold permission for that endpoint (given by a CEO).
    4. Only then the branch is checked and a pending ticket is raised.
    """
    if _is_ceo(user):
        return None
    route = request.scope.get("route")
    template = getattr(route, "path", request.url.path)
    action = major_endpoint_action(request.method, template)
    if action is None:
        return None
    if not endpoint_matches(user["permissions"], request.method, template):
        return None
    return _raise_ticket(conn, user, action, target_id, raw_payload, reason)

def _get_ticket(conn, ticket_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(tickets).where(tickets.c.id == ticket_id)))


def _clean_ticket(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    payload = data.get("payload")
    if isinstance(payload, dict) and "password" in payload:
        payload = dict(payload)
        payload.pop("password", None)
        data["payload"] = payload
    return data


def _validate_ticket_request(
    conn,
    user: dict[str, Any],
    action: str,
    target_id: int | None,
    raw_payload: dict[str, Any] | None,
) -> tuple[int | None, dict[str, Any]]:
    """Validate the manager's request and return (target_id, stored payload)."""
    if action not in TICKET_ACTIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported ticket action: {action}")
    raw = dict(raw_payload or {})
    raw.pop("reason", None)
    branch_id = user["branch_id"]

    if action == "create_branch":
        model = _validate_model(BranchCreate, raw)
        data = model.model_dump()
        data.pop("reason", None)
        if data.get("manager_id") is not None:
            manager = _get_employee(conn, data["manager_id"])
            if manager is None:
                raise HTTPException(status_code=404, detail="Manager employee not found")
            if manager["branch_id"] != branch_id:
                raise HTTPException(
                    status_code=403, detail="Manager must be an employee of your branch"
                )
        return None, data

    if action in ("update_branch", "delete_branch"):
        if target_id is None:
            raise HTTPException(status_code=400, detail="target_id (branch id) is required")
        if target_id != branch_id:
            raise HTTPException(
                status_code=403, detail="You can only raise tickets for your own branch"
            )
        if _get_branch(conn, target_id) is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        if action == "delete_branch":
            return target_id, {}
        model = _validate_model(BranchUpdate, raw)
        data = model.model_dump(exclude_unset=True)
        data.pop("reason", None)
        if not data:
            raise HTTPException(status_code=400, detail="No changes given for the branch")
        if data.get("manager_id") is not None:
            manager = _get_employee(conn, data["manager_id"])
            if manager is None:
                raise HTTPException(status_code=404, detail="Manager employee not found")
            if manager["branch_id"] != branch_id:
                raise HTTPException(
                    status_code=403, detail="Manager must be an employee of your branch"
                )
        return target_id, data

    if action == "create_employee":
        model = _validate_model(EmployeeCreate, raw)
        data = model.model_dump()
        data.pop("reason", None)
        if data["branch_id"] != branch_id:
            raise HTTPException(
                status_code=403, detail="You can only add employees to your own branch"
            )
        if data["role"] == "ceo":
            raise HTTPException(status_code=403, detail="Only a CEO can assign the CEO role")
        requested = (
            data["permissions"]
            if data["permissions"] is not None
            else role_permissions(data["role"])
        )
        if not _is_subset(user["permissions"], requested):
            raise HTTPException(
                status_code=403, detail="You cannot grant permissions you do not have"
            )
        branch = _get_branch(conn, branch_id)
        if branch is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        if "manager_id" not in model.model_fields_set:
            data["manager_id"] = branch["manager_id"]
        if data["manager_id"] is not None:
            manager = _get_employee(conn, data["manager_id"])
            if manager is None:
                raise HTTPException(status_code=404, detail="Manager employee not found")
            if manager["branch_id"] != branch_id:
                raise HTTPException(
                    status_code=403, detail="Manager must be an employee of your branch"
                )
        if data["permissions"] is None:
            data["permissions"] = role_permissions(data["role"])
        data["email"] = data["email"].strip().lower()
        data["password"] = hash_password(data["password"])
        return None, data

    if action == "update_employee":
        if target_id is None:
            raise HTTPException(status_code=400, detail="target_id (employee id) is required")
        current = _get_employee(conn, target_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Employee not found")
        if current["branch_id"] != branch_id:
            raise HTTPException(
                status_code=403,
                detail="You can only raise tickets for employees in your own branch",
            )
        model = _validate_model(EmployeeUpdate, raw)
        data = model.model_dump(exclude_unset=True)
        data.pop("reason", None)
        if not data:
            raise HTTPException(status_code=400, detail="No changes given for the employee")
        if current["role"] == "ceo" or data.get("role") == "ceo":
            raise HTTPException(
                status_code=403, detail="Only a CEO can assign or change the CEO role"
            )
        if "branch_id" in data and data["branch_id"] != branch_id:
            raise HTTPException(
                status_code=403, detail="You can only keep employees in your own branch"
            )
        if "permissions" in data:
            requested = data["permissions"] or []
        elif "role" in data:
            requested = role_permissions(data["role"])
        else:
            requested = None
        if requested is not None and not _is_subset(user["permissions"], requested):
            raise HTTPException(
                status_code=403, detail="You cannot grant permissions you do not have"
            )
        if data.get("manager_id") is not None:
            if data["manager_id"] == target_id:
                raise HTTPException(status_code=400, detail="An employee cannot be their own manager")
            manager = _get_employee(conn, data["manager_id"])
            if manager is None:
                raise HTTPException(status_code=404, detail="Manager employee not found")
            if manager["branch_id"] != branch_id:
                raise HTTPException(
                    status_code=403, detail="Manager must be an employee of your branch"
                )
        if "email" in data:
            data["email"] = data["email"].strip().lower()
        if "password" in data:
            data["password"] = hash_password(data["password"])
        if "role" in data and "permissions" not in data:
            data["permissions"] = role_permissions(data["role"])
        for key in ("name", "email", "role", "salary", "password", "branch_id"):
            if key in data and data[key] is None:
                data.pop(key)
        if "permissions" in data and data["permissions"] is None:
            data["permissions"] = role_permissions(data.get("role") or current["role"])
        return target_id, data

    if target_id is None:
        raise HTTPException(status_code=400, detail="target_id (employee id) is required")
    current = _get_employee(conn, target_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    if current["branch_id"] != branch_id:
        raise HTTPException(
            status_code=403, detail="You can only raise tickets for employees in your own branch"
        )
    if current["role"] == "ceo":
        raise HTTPException(status_code=403, detail="Only a CEO can delete a CEO account")
    return target_id, {}


def _raise_ticket(
    conn,
    user: dict[str, Any],
    action: str,
    target_id: int | None,
    raw_payload: dict[str, Any] | None,
    reason: str | None,
) -> dict[str, Any]:
    if _is_ceo(user):
        raise HTTPException(status_code=400, detail="CEOs approve tickets and do not raise them")
    if not reason or not reason.strip():
        raise HTTPException(status_code=400, detail="A reason is required to raise a ticket")
    target_id, data = _validate_ticket_request(conn, user, action, target_id, raw_payload)
    row = _one(
        conn.execute(
            insert(tickets)
            .values(
                requested_by=user["id"],
                branch_id=user["branch_id"],
                action=action,
                target_id=target_id,
                payload=data,
                reason=reason.strip(),
                status="pending",
            )
            .returning(tickets)
        )
    )
    return row


def _apply_ticket(conn, ticket: dict[str, Any]) -> None:
    """Apply only the action and payload stored in this ticket."""
    action = ticket["action"]
    target_id = ticket["target_id"]
    branch_id = ticket["branch_id"]
    payload = dict(ticket["payload"] or {})
    payload.pop("reason", None)

    try:
        if action == "create_branch":
            conn.execute(insert(branches).values(**payload))
        elif action == "update_branch":
            if target_id != branch_id:
                raise HTTPException(status_code=409, detail="Ticket branch does not match")
            row = _one(
                conn.execute(
                    update(branches)
                    .where(branches.c.id == target_id)
                    .values(**payload)
                    .returning(branches.c.id)
                )
            )
            if row is None:
                raise HTTPException(status_code=409, detail="Branch no longer exists")
        elif action == "delete_branch":
            if target_id != branch_id:
                raise HTTPException(status_code=409, detail="Ticket branch does not match")
            row = _one(
                conn.execute(
                    delete(branches).where(branches.c.id == target_id).returning(branches.c.id)
                )
            )
            if row is None:
                raise HTTPException(status_code=409, detail="Branch no longer exists")
        elif action == "create_employee":
            if payload.get("branch_id") != branch_id:
                raise HTTPException(status_code=409, detail="Ticket branch does not match")
            conn.execute(insert(employees).values(**payload))
        elif action == "update_employee":
            current = _get_employee(conn, target_id)
            if current is None:
                raise HTTPException(status_code=409, detail="Employee no longer exists")
            if current["branch_id"] != branch_id:
                raise HTTPException(status_code=409, detail="Employee is no longer in this branch")
            if "branch_id" in payload and payload["branch_id"] != branch_id:
                raise HTTPException(status_code=409, detail="Ticket branch does not match")
            conn.execute(update(employees).where(employees.c.id == target_id).values(**payload))
        elif action == "delete_employee":
            current = _get_employee(conn, target_id)
            if current is None:
                raise HTTPException(status_code=409, detail="Employee no longer exists")
            if current["branch_id"] != branch_id:
                raise HTTPException(status_code=409, detail="Employee is no longer in this branch")
            conn.execute(delete(employees).where(employees.c.id == target_id))
        else:
            raise HTTPException(status_code=409, detail=f"Unsupported ticket action: {action}")
    except IntegrityError:
        raise HTTPException(
            status_code=409,
            detail="Ticket could not be applied: the data conflicts with current records",
        )


def _review_ticket(
    ticket_id: int,
    payload: TicketReview | None,
    user: dict[str, Any],
    accept: bool,
) -> dict[str, Any]:
    _require_ceo(user, "review tickets")
    note = payload.note if payload else None
    with get_connection() as conn:
        ticket = _get_ticket(conn, ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        if ticket["status"] != "pending":
            raise HTTPException(status_code=409, detail=f"Ticket was already {ticket['status']}")
        if accept:
            _apply_ticket(conn, ticket)
        row = _one(
            conn.execute(
                update(tickets)
                .where(tickets.c.id == ticket_id)
                .values(
                    status="accepted" if accept else "declined",
                    reviewed_by=user["id"],
                    review_note=note,
                    reviewed_at=func.now(),
                )
                .returning(tickets)
            )
        )
    return _clean_ticket(row)
