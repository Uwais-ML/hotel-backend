"""Tickets: every non-CEO write goes through a ticket for CEO approval.

A ticket stores the HTTP method and endpoint path (for example
"POST /employees") plus the checked payload and path values. When a CEO
accepts the ticket, the real endpoint function runs with a CEO actor, so
all normal checks and side effects of that endpoint still apply.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError

from backend.helpers import (
    _get_booking,
    _get_branch,
    _get_customer,
    _get_employee,
    _get_floor,
    _get_resource,
    _get_room,
    _get_stay,
    _is_ceo,
    _is_subset,
    _one,
    _require_ceo,
    _utcnow,
    _validate_model,
)
from backend.models import (
    BookingCreate,
    BranchCreate,
    BranchUpdate,
    CustomerCreate,
    CustomerReview,
    CustomerUpdate,
    EmployeeCreate,
    EmployeeUpdate,
    FloorCreate,
    FloorUpdate,
    RoomBulkCreate,
    RoomCategoryCreate,
    ResourceCreate,
    ResourceUpdate,
    RoomCategoryUpdate,
    RoomCreate,
    RoomUpdate,
    StayCreate,
    StayUpdate,
    TicketReview,
)
from backend.tables import room_categories, tickets
from db.database import get_connection, ticket_expiry_hours, ticket_free_endpoint

TICKET_STATUSES = ("pending", "accepted", "declined")
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def _endpoint_table():
    """Map (method, path template) to (handler, request model)."""
    from backend.routers import bookings as bookings_router
    from backend.routers import branches as branches_router
    from backend.routers import customers as customers_router
    from backend.routers import employees as employees_router
    from backend.routers import layout as layout_router
    from backend.routers import resources as resources_router
    from backend.routers import stays as stays_router

    return {
        ("POST", "/branches"): (branches_router.create_branch, BranchCreate),
        ("PATCH", "/branches/{branch_id}"): (branches_router.update_branch, BranchUpdate),
        ("DELETE", "/branches/{branch_id}"): (branches_router.delete_branch, None),
        ("POST", "/employees"): (employees_router.create_employee, EmployeeCreate),
        ("PATCH", "/employees/{employee_id}"): (
            employees_router.update_employee,
            EmployeeUpdate,
        ),
        ("DELETE", "/employees/{employee_id}"): (employees_router.delete_employee, None),
        ("POST", "/branches/{branch_id}/room-categories"): (
            layout_router.create_room_category,
            RoomCategoryCreate,
        ),
        ("PATCH", "/room-categories/{category_id}"): (
            layout_router.update_room_category,
            RoomCategoryUpdate,
        ),
        ("DELETE", "/room-categories/{category_id}"): (
            layout_router.delete_room_category,
            None,
        ),
        ("POST", "/floors"): (layout_router.create_floor, FloorCreate),
        ("PATCH", "/floors/{floor_id}"): (layout_router.update_floor, FloorUpdate),
        ("DELETE", "/floors/{floor_id}"): (layout_router.delete_floor, None),
        ("POST", "/rooms"): (layout_router.create_room, RoomCreate),
        ("POST", "/rooms/bulk"): (layout_router.create_rooms_bulk, RoomBulkCreate),
        ("PATCH", "/rooms/{room_id}"): (layout_router.update_room, RoomUpdate),
        ("DELETE", "/rooms/{room_id}"): (layout_router.delete_room, None),
        ("POST", "/customers"): (customers_router.create_customer, CustomerCreate),
        ("PATCH", "/customers/{customer_id}"): (
            customers_router.update_customer,
            CustomerUpdate,
        ),
        ("PATCH", "/customers/{customer_id}/review"): (
            customers_router.review_customer,
            CustomerReview,
        ),
        ("DELETE", "/customers/{customer_id}"): (
            customers_router.delete_customer,
            None,
        ),
        ("POST", "/stays"): (stays_router.create_stay, StayCreate),
        ("PATCH", "/stays/{stay_id}"): (stays_router.update_stay, StayUpdate),
        ("DELETE", "/stays/{stay_id}"): (stays_router.delete_stay, None),
        ("POST", "/stays/{stay_id}/check-in"): (stays_router.check_in_stay, None),
        ("POST", "/stays/{stay_id}/check-out"): (stays_router.check_out_stay, None),
        ("POST", "/bookings"): (bookings_router.create_booking, BookingCreate),
        ("DELETE", "/bookings/{booking_id}"): (bookings_router.delete_booking, None),
        ("POST", "/resources"): (resources_router.create_resource, ResourceCreate),
        ("PATCH", "/resources/{resource_id}"): (
            resources_router.update_resource,
            ResourceUpdate,
        ),
        ("DELETE", "/resources/{resource_id}"): (
            resources_router.delete_resource,
            None,
        ),
    }


def _get_ticket(conn, ticket_id: int) -> dict[str, Any] | None:
    return _one(conn.execute(select(tickets).where(tickets.c.id == ticket_id)))


def _is_expired(ticket: dict[str, Any], now=None) -> bool:
    expires_at = ticket.get("expires_at")
    if expires_at is None:
        return False
    return expires_at < (now or _utcnow())


def _request_hash(
    action: str, path_params: dict[str, Any], payload: dict[str, Any]
) -> str:
    """Fingerprint of the exact stored request. An approval can only apply this."""
    raw = json.dumps(
        {"action": action, "path_params": path_params, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _clean_ticket(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data.pop("request_hash", None)
    data["expired"] = data.get("status") == "pending" and _is_expired(data)
    payload = data.get("payload")
    if isinstance(payload, dict) and "password" in payload:
        payload = dict(payload)
        payload.pop("password", None)
        data["payload"] = payload
    if isinstance(payload, dict) and isinstance(payload.get("manager"), dict):
        manager = dict(payload["manager"])
        manager.pop("password", None)
        payload = dict(payload)
        payload["manager"] = manager
        data["payload"] = payload
    return data


def _branch_of_resource(conn, template: str, path_params: dict[str, Any]) -> int | None:
    """Branch id of the record named in the path, or None when not found."""
    if "branch_id" in path_params:
        return int(path_params["branch_id"])
    lookups = {
        "employee_id": _get_employee,
        "floor_id": _get_floor,
        "room_id": _get_room,
        "customer_id": _get_customer,
        "stay_id": _get_stay,
        "booking_id": _get_booking,
        "resource_id": _get_resource,
    }
    for key, getter in lookups.items():
        if key in path_params:
            row = getter(conn, int(path_params[key]))
            return row["branch_id"] if row else None
    if "category_id" in path_params:
        row = _one(
            conn.execute(
                select(room_categories).where(
                    room_categories.c.id == int(path_params["category_id"])
                )
            )
        )
        return row["branch_id"] if row else None
    return None


def _validate_ticket_request(
    conn,
    user: dict[str, Any],
    action: str,
    path_params: dict[str, Any],
    raw_payload: dict[str, Any] | None,
) -> dict[str, Any]:
    """Check a non-CEO write request and return the payload stored in the ticket."""
    method, _, path_template = action.partition(" ")
    table = _endpoint_table()
    if (method, path_template) not in table:
        raise HTTPException(status_code=400, detail=f"Unsupported ticket action: {action}")
    _, model = table[(method, path_template)]
    raw = dict(raw_payload or {})
    raw.pop("reason", None)
    branch_id = user["branch_id"]

    data: dict[str, Any] = {}
    if model is not None:
        validated = _validate_model(model, raw)
        if method == "PATCH":
            data = validated.model_dump(exclude_unset=True, mode="json")
        else:
            data = validated.model_dump(mode="json")
    data.pop("reason", None)

    # Payload branch_id must be the user's own branch.
    if "branch_id" in data:
        if data["branch_id"] is None:
            if path_template in ("/customers", "/stays"):
                data["branch_id"] = branch_id
        elif data["branch_id"] != branch_id:
            raise HTTPException(
                status_code=403,
                detail="You can only make changes in your own branch",
            )

    # The record in the path must belong to the user's branch.
    if path_params:
        target_branch = _branch_of_resource(conn, path_template, path_params)
        if target_branch is None:
            raise HTTPException(status_code=404, detail="The record in this request was not found")
        if target_branch != branch_id:
            raise HTTPException(
                status_code=403, detail="You can only make changes in your own branch"
            )

    # A room's floor must belong to the user's branch.
    if data.get("floor_id") is not None:
        floor = _get_floor(conn, int(data["floor_id"]))
        if floor is None:
            raise HTTPException(status_code=404, detail="Floor not found")
        if floor["branch_id"] != branch_id:
            raise HTTPException(
                status_code=403, detail="You can only make changes in your own branch"
            )

    # Nested branch manager login made with a new branch.
    manager = data.get("manager")
    if isinstance(manager, dict):
        requested = manager.get("permissions") or []
        if not _is_subset(user["permissions"], requested):
            raise HTTPException(
                status_code=403, detail="You cannot grant permissions you do not have"
            )

    if method == "POST" and path_template == "/stays":
        customer = _get_customer(conn, int(data.get("customer_id", 0)))
        if customer is None:
            raise HTTPException(status_code=404, detail="Customer not found")
        if customer["branch_id"] != branch_id:
            raise HTTPException(
                status_code=403, detail="You can only make changes in your own branch"
            )
        data["branch_id"] = branch_id

    if method == "POST" and path_template == "/bookings":
        room_ids = data.get("room_ids") or []
        for room_id in room_ids:
            room = _get_room(conn, int(room_id))
            if room is None:
                raise HTTPException(status_code=404, detail="One or more rooms were not found")
            if room["branch_id"] != branch_id:
                raise HTTPException(
                    status_code=403, detail="You can only book rooms in your own branch"
                )

    # Employees: only grant access the requester already has.
    if (method, path_template) in (
        ("POST", "/employees"),
        ("PATCH", "/employees/{employee_id}"),
    ):
        if "permissions" in data and data["permissions"] is not None:
            if not _is_subset(user["permissions"], data["permissions"]):
                raise HTTPException(
                    status_code=403, detail="You cannot grant permissions you do not have"
                )
        elif method == "POST" or data.get("permissions") is None:
            data["permissions"] = []
    return data


def _raise_ticket(
    conn,
    user: dict[str, Any],
    action: str,
    target_id: int | None,
    raw_payload: dict[str, Any] | None,
    reason: str | None,
    path_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if _is_ceo(user):
        raise HTTPException(status_code=400, detail="CEOs approve tickets and do not raise them")
    if not reason or not reason.strip():
        raise HTTPException(status_code=400, detail="A reason is required to raise a ticket")
    method, _, template = action.partition(" ")
    action = f"{method.upper()} {template}".strip()
    params = dict(path_params or {})
    if not params and target_id is not None:
        names = re.findall(r"\{([^/}]+)\}", template)
        if names:
            params = {names[0]: target_id}
    data = _validate_ticket_request(conn, user, action, params, raw_payload)
    stored_target = None
    for value in params.values():
        stored_target = int(value)
        break
    now = _utcnow()
    row = _one(
        conn.execute(
            insert(tickets)
            .values(
                requested_by=user["id"],
                branch_id=user["branch_id"],
                action=action,
                target_id=stored_target,
                path_params=params,
                payload=data,
                request_hash=_request_hash(action, params, data),
                reason=reason.strip(),
                status="pending",
                created_at=now,
                expires_at=now + timedelta(hours=ticket_expiry_hours()),
            )
            .returning(tickets)
        )
    )
    return row


def _ceo_actor(ticket: dict[str, Any], reviewer: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": (reviewer or {}).get("id") or ticket.get("reviewed_by") or 0,
        "name": (reviewer or {}).get("name") or "CEO",
        "role": "ceo",
        "user_type": "ceo",
        "branch_id": None,
        "permissions": ["*"],
    }


def _apply_ticket(ticket: dict[str, Any], reviewer: dict[str, Any] | None = None) -> None:
    """Run the real endpoint as a CEO so the approved change is applied."""
    action = ticket["action"]
    method, _, template = action.partition(" ")
    table = _endpoint_table()
    if (method, template) not in table:
        raise HTTPException(status_code=409, detail=f"Unsupported ticket action: {action}")
    # The approval is tied to one exact request. Changed content is refused.
    path_params = dict(ticket.get("path_params") or {})
    payload_for_hash = dict(ticket.get("payload") or {})
    expected_hash = _request_hash(action, path_params, payload_for_hash)
    if not ticket.get("request_hash") or ticket["request_hash"] != expected_hash:
        raise HTTPException(
            status_code=409,
            detail="Ticket content does not match the stored request. Raise a new ticket.",
        )
    handler, model = table[(method, template)]
    kwargs: dict[str, Any] = {}
    for key, value in (ticket.get("path_params") or {}).items():
        kwargs[key] = int(value)
    if model is not None:
        payload = dict(ticket.get("payload") or {})
        payload.pop("reason", None)
        kwargs["payload"] = _validate_model(model, payload)
    kwargs["request"] = None
    kwargs["reason"] = None
    kwargs["user"] = _ceo_actor(ticket, reviewer)
    try:
        handler(**kwargs)
    except HTTPException as exc:
        raise HTTPException(
            status_code=409, detail=f"Ticket could not be applied: {exc.detail}"
        )
    except IntegrityError:
        raise HTTPException(
            status_code=409,
            detail="Ticket could not be applied: the data conflicts with current records",
        )


def _ticket_gate(
    conn,
    request: Request,
    user: dict[str, Any],
    raw_payload: dict[str, Any] | None,
    reason: str | None,
) -> dict[str, Any] | None:
    """Raise a ticket for a non-CEO write, or return None when the change can run now.

    1. A CEO acts directly.
    2. Reads (GET) never need a ticket.
    3. Endpoints listed in ticket_free (tickets, task flow, notifications) run directly.
    4. Any other write needs a pending ticket with a reason.
    """
    if _is_ceo(user):
        return None
    method = request.method.upper()
    if method not in WRITE_METHODS:
        return None
    route = request.scope.get("route")
    template = getattr(route, "path", request.url.path)
    if ticket_free_endpoint(method, template):
        return None
    action = f"{method} {template}"
    if (method, template) not in _endpoint_table():
        return None
    params = {
        key: int(value) if str(value).lstrip("-").isdigit() else value
        for key, value in request.path_params.items()
    }
    return _raise_ticket(conn, user, action, None, raw_payload, reason, params)


def _claim_ticket(conn, ticket_id: int) -> dict[str, Any]:
    """Open ticket checks. An expired ticket cannot be used."""
    ticket = _get_ticket(conn, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if ticket["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"Ticket was already {ticket['status']}")
    if _is_expired(ticket):
        raise HTTPException(
            status_code=409,
            detail="Ticket has expired. Raise a new request.",
        )
    return ticket


def _review_ticket(
    ticket_id: int,
    payload: TicketReview | None,
    user: dict[str, Any],
    accept: bool,
) -> dict[str, Any]:
    _require_ceo(user, "review tickets")
    note = payload.note if payload else None
    new_status = "accepted" if accept else "declined"
    with get_connection() as conn:
        ticket = _claim_ticket(conn, ticket_id)
        if not accept:
            row = _one(
                conn.execute(
                    update(tickets)
                    .where(tickets.c.id == ticket_id, tickets.c.status == "pending")
                    .values(
                        status=new_status,
                        reviewed_by=user["id"],
                        review_note=note,
                        reviewed_at=func.now(),
                    )
                    .returning(tickets)
                )
            )
            if row is None:
                raise HTTPException(status_code=409, detail="Ticket was already reviewed")
            return _clean_ticket(row)
        # Claim first so two accepts of the same ticket cannot both apply it.
        claimed = _one(
            conn.execute(
                update(tickets)
                .where(tickets.c.id == ticket_id, tickets.c.status == "pending")
                .values(
                    status=new_status,
                    reviewed_by=user["id"],
                    review_note=note,
                    reviewed_at=func.now(),
                )
                .returning(tickets)
            )
        )
        if claimed is None:
            raise HTTPException(status_code=409, detail="Ticket was already reviewed")
    try:
        _apply_ticket(ticket, user)
    except Exception:
        # The change did not happen. Put the ticket back so the CEO can see why.
        with get_connection() as conn:
            conn.execute(
                update(tickets)
                .where(tickets.c.id == ticket_id, tickets.c.status == "accepted")
                .values(
                    status="pending",
                    reviewed_by=None,
                    review_note=None,
                    reviewed_at=None,
                )
            )
        raise
    return _clean_ticket(claimed)
