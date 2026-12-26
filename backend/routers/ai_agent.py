"""FastAPI router for the Dual-Sided Agentic RAG Assistant, Document Upload, and 2M Token Metering."""

from __future__ import annotations

import json
import re
import time
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from AI.agent import CallerContext, HotelAgent, TokenMeter
from AI.backend.database import DocumentDedupStore
from AI.rag import ParentChildChunker
from AI.rag.ingest import ingest_document
from backend.deps import require_permission
from backend.helpers import _all, _one, _require_business_id, _utcnow, _validate_model
from backend.models import (
    BranchCreate,
    FloorCreate,
    RoomBulkCreate,
    RoomCategoryCreate,
    RoomCreate,
)
from backend.services.tickets import WRITE_METHODS, _is_expired, _raise_ticket
from backend.tables import (
    audit_log,
    bookings,
    branches,
    customers,
    employees,
    floors,
    invoices,
    payment_links,
    resources,
    room_categories,
    rooms,
    stays,
    tickets,
)
from db.database import endpoint_matches, get_connection

router = APIRouter()

_rag_store = DocumentDedupStore()
_chunker = ParentChildChunker()
_meter = TokenMeter()


def _lookup_booking_db(caller: CallerContext, query: str) -> dict[str, Any]:
    with get_connection() as conn:
        br_rows = _all(conn.execute(select(branches).where(branches.c.business_id == caller.business_id)))
        br_map = {b["id"]: b["location"] for b in br_rows}

        q_low = query.lower()
        target_branch_id = caller.branch_id if caller.user_type != "ceo" else None
        if target_branch_id is None:
            for b in br_rows:
                if b["location"].lower() in q_low:
                    target_branch_id = b["id"]
                    break

        stay_q = select(stays).where(stays.c.business_id == caller.business_id)
        if target_branch_id is not None:
            stay_q = stay_q.where(stays.c.branch_id == target_branch_id)
        stay_rows = _all(conn.execute(stay_q.order_by(stays.c.id.desc()).limit(30)))

        room_rows = _all(conn.execute(select(rooms).where(rooms.c.business_id == caller.business_id)))
        room_map = {r["id"]: r["room_number"] for r in room_rows}

        bk_q = select(bookings).where(bookings.c.business_id == caller.business_id)
        if target_branch_id is not None:
            bk_q = bk_q.where(bookings.c.branch_id == target_branch_id)
        bk_rows = _all(conn.execute(bk_q.order_by(bookings.c.id.desc()).limit(30)))
        bk_map = {b["id"]: b for b in bk_rows}
        cust_rows = _all(conn.execute(select(customers).where(customers.c.business_id == caller.business_id)))
        cust_map = {c["id"]: c["name"] for c in cust_rows}

    if stay_rows:
        active = [
            f"{cust_map.get(s.get('customer_id')) or bk_map.get(s.get('booking_id'), {}).get('primary_guest_name') or 'Guest'} in Room {room_map.get(s.get('room_id'), s.get('room_id'))} ({br_map.get(s.get('branch_id'), 'Branch')}, {s.get('status') or 'booked'}, {s.get('check_in_date')} to {s.get('check_out_date')})"
            for s in stay_rows[:10]
        ]
        return {"status": "found", "count": len(stay_rows), "summary": "Stays: " + "; ".join(active)}

    if bk_rows:
        items = [
            f"{b['code']} ({b.get('primary_guest_name') or 'Guest'}, {br_map.get(b['branch_id'], 'Branch')}, {b['check_in_date']} to {b['check_out_date']})"
            for b in bk_rows[:10]
        ]
        return {"status": "found", "count": len(bk_rows), "summary": "Bookings: " + "; ".join(items)}

    return {"status": "none", "count": 0, "summary": "No stays or bookings found for that branch."}


def _verify_payment_db(caller: CallerContext, booking_ref: str) -> dict[str, Any]:
    with get_connection() as conn:
        q = select(payment_links).where(payment_links.c.business_id == caller.business_id)
        if caller.user_type != "ceo" and caller.branch_id is not None:
            q = q.where(payment_links.c.branch_id == caller.branch_id)
        links = _all(conn.execute(q.order_by(payment_links.c.id.desc()).limit(30)))
        for pl in links:
            if (pl.get("customer_name") and pl["customer_name"].lower() in booking_ref.lower()) or (
                pl.get("customer_phone") and pl["customer_phone"] in booking_ref
            ):
                return {"status": pl["status"], "amount": pl["amount"], "verified_by": "razorpay_db"}
        inv_q = select(invoices).where(invoices.c.business_id == caller.business_id)
        if caller.user_type != "ceo" and caller.branch_id is not None:
            inv_q = inv_q.where(invoices.c.branch_id == caller.branch_id)
        invs = _all(conn.execute(inv_q.order_by(invoices.c.id.desc()).limit(30)))
        for inv in invs:
            if inv["invoice_number"].lower() in booking_ref.lower():
                return {"status": inv["payment_status"], "amount": inv["total_amount"], "verified_by": "razorpay_db"}
        if links:
            return {"status": links[0]["status"], "amount": links[0]["amount"], "verified_by": "razorpay_db"}
    return {"status": "unpaid", "verified_by": "razorpay_db"}


def _lookup_resources_db(caller: CallerContext, query: str) -> dict[str, Any]:
    with get_connection() as conn:
        q = select(resources).where(resources.c.business_id == caller.business_id)
        if caller.user_type != "ceo" and caller.branch_id is not None:
            q = q.where(resources.c.branch_id == caller.branch_id)
        rows = _all(conn.execute(q.order_by(resources.c.id).limit(30)))
    if not rows:
        return {"summary": "No resources recorded in this branch yet."}
    items = ", ".join(f"{r['name']}: {r['quantity']} {r.get('unit') or 'pcs'}" for r in rows[:12])
    return {"summary": f"Available branch resources: {items}."}


def _lookup_history_db(caller: CallerContext, query: str) -> dict[str, Any]:
    with get_connection() as conn:
        q = select(audit_log).where(audit_log.c.business_id == caller.business_id)
        if caller.user_type != "ceo" and caller.branch_id is not None:
            q = q.where(audit_log.c.branch_id == caller.branch_id)
        rows = _all(conn.execute(q.order_by(audit_log.c.id.desc()).limit(10)))
    if not rows:
        return {"summary": "No recent branch history events."}
    lines = [f"{r['action']} ({r.get('entity_type') or 'record'})" for r in rows[:5]]
    return {"summary": "Recent activity: " + "; ".join(lines) + "."}


class _ToolRequest:
    """Small Request stand-in so a tool can run the real API endpoint handlers."""

    def __init__(self, method: str, template: str, path_params: dict[str, Any] | None = None) -> None:
        self.method = method
        self.scope = {
            "type": "http",
            "method": method,
            "path": template,
            "route": SimpleNamespace(path=template),
        }
        self.path_params = path_params or {}
        self.url = SimpleNamespace(path=template)


def _user_from_caller(caller: CallerContext) -> dict[str, Any]:
    """Build the user dict that the real endpoint handlers expect."""
    if caller.user_type == "ceo":
        return {
            "id": caller.user_id,
            "name": "CEO",
            "role": "ceo",
            "user_type": "ceo",
            "branch_id": None,
            "business_id": caller.business_id,
            "permissions": ["*"],
        }
    return {
        "id": caller.user_id,
        "name": caller.role or "Employee",
        "email": None,
        "role": caller.role or "staff",
        "user_type": "employee",
        "branch_id": caller.branch_id,
        "business_id": caller.business_id,
        "permissions": list(caller.permissions or []),
    }


def _can_use(caller: CallerContext, method: str, template: str) -> bool:
    if caller.user_type == "ceo":
        return True
    return endpoint_matches(caller.permissions, method, template)


def _error_summary(prefix: str, exc: Exception) -> dict[str, Any]:
    detail = getattr(exc, "detail", None) or str(exc)
    return {"status": "error", "summary": f"{prefix}: {detail}"}


def _ticket_from_response(res: Any) -> dict[str, Any] | None:
    """Return the ticket dict when a handler raised a ticket instead of writing."""
    if isinstance(res, JSONResponse) or getattr(res, "status_code", None) == 202:
        body = res.body.decode("utf-8") if isinstance(res.body, (bytes, bytearray)) else str(res.body)
        try:
            return json.loads(body)
        except Exception:
            return None
    return None


def _resolve_branch(conn, caller: CallerContext, hint: str | None) -> tuple[dict[str, Any] | None, str | None]:
    rows = _all(
        conn.execute(
            select(branches).where(branches.c.business_id == caller.business_id).order_by(branches.c.id)
        )
    )
    if caller.user_type != "ceo":
        branch = next((b for b in rows if b["id"] == caller.branch_id), None)
        if branch is None:
            return None, "Your account is not linked to a branch yet. Ask your CEO to link it."
        return branch, None
    text = (hint or "").strip().lower()
    if text:
        matches = [
            b
            for b in rows
            if str(b.get("location") or "").lower() and (
                str(b["location"]).lower() in text or text in str(b["location"]).lower()
            )
        ]
        if len(matches) == 1:
            return matches[0], None
        if len(matches) > 1:
            names = ", ".join(str(b["location"]) for b in matches)
            return None, f"More than one branch matches. Tell me the exact branch: {names}."
    if len(rows) == 1:
        return rows[0], None
    if not rows:
        return None, "No branches exist yet. Create a branch first."
    names = ", ".join(str(b["location"]) for b in rows)
    return None, f"Which branch do you mean? Choose one of: {names}."


def _branch_layout_db(caller: CallerContext, query: str) -> dict[str, Any]:
    """Read-only branch layout summary (no writes; writes use add_rooms with tickets)."""
    with get_connection() as conn:
        branch, err = _resolve_branch(conn, caller, query)
        if branch is None:
            return {"status": "needs_info", "summary": err}
        fl_rows = _all(
            conn.execute(
                select(floors)
                .where(floors.c.business_id == caller.business_id, floors.c.branch_id == branch["id"])
                .order_by(floors.c.floor_number, floors.c.id)
            )
        )
        rm_rows = _all(
            conn.execute(
                select(rooms).where(rooms.c.business_id == caller.business_id, rooms.c.branch_id == branch["id"])
            )
        )
    if not fl_rows:
        return {
            "status": "ok",
            "summary": f"{branch['location']} branch has 0 floors and 0 rooms. Ask me to add a floor and rooms.",
        }
    counts = {f["id"]: 0 for f in fl_rows}
    for room in rm_rows:
        counts[room["floor_id"]] = counts.get(room["floor_id"], 0) + 1
    floor_text = ", ".join(
        f"Floor {f['floor_number']} ({counts.get(f['id'], 0)} rooms)" for f in fl_rows
    )
    return {
        "status": "ok",
        "summary": (
            f"{branch['location']} branch has {len(fl_rows)} floor(s) and {len(rm_rows)} room(s): {floor_text}."
        ),
    }


def _create_branch_db(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    from backend.routers import branches as branches_router

    location = str(args.get("location") or "").strip()
    if not location:
        return {"status": "needs_info", "summary": "Tell me the location name for the new branch."}
    if not _can_use(caller, "POST", "/branches"):
        raise PermissionError("RBAC blocked: you lack permission POST /branches to create a branch.")
    data: dict[str, Any] = {"location": location, "timezone": "UTC"}
    if args.get("timezone"):
        data["timezone"] = str(args["timezone"]).strip()
    for key in ("normal_rooms_available", "deluxe_rooms_available"):
        if args.get(key) is not None:
            data[key] = args[key]
    reason = str(args.get("reason") or "").strip() or "Requested through CRM Agent"
    user = _user_from_caller(caller)
    try:
        payload = _validate_model(BranchCreate, data)
        res = branches_router.create_branch(
            request=_ToolRequest("POST", "/branches"),
            payload=payload,
            user=user,
            reason=reason,
        )
    except HTTPException as exc:
        return _error_summary("Could not create branch", exc)
    ticket = _ticket_from_response(res)
    if ticket is not None:
        summary = (
            f"Ticket #{ticket.get('id')} raised for CEO approval: create new branch '{location}'. "
            "The CEO can accept or decline it on the Tickets page."
        )
        _remember_result(caller, summary)
        return {"status": "ticket_raised", "ticket_id": ticket.get("id"), "summary": summary}
    branch_id = res.get("id") if isinstance(res, dict) else None
    summary = f"Created branch '{location}' (ID {branch_id}). Now ask me to add floors and rooms to it."
    _remember_result(caller, summary)
    return {"status": "created", "branch_id": branch_id, "summary": summary}


_AGENT_STATE_TTL_SECONDS = 900
_pending_actions: dict[tuple[int, str, int], dict[str, Any]] = {}
_last_results: dict[tuple[int, str, int], dict[str, Any]] = {}


def _agent_state_key(caller: CallerContext) -> tuple[int, str, int]:
    return (caller.business_id, caller.user_type, caller.user_id)


def _remember_pending(caller: CallerContext, action: str, args: dict[str, Any]) -> None:
    _pending_actions[_agent_state_key(caller)] = {"action": action, "args": dict(args), "at": time.time()}


def _remember_result(caller: CallerContext, summary: str) -> None:
    _last_results[_agent_state_key(caller)] = {"summary": summary, "at": time.time()}
    _pending_actions.pop(_agent_state_key(caller), None)


def _last_result_db(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    entry = _last_results.get(_agent_state_key(caller))
    if not entry or time.time() - entry["at"] > 3600:
        return {
            "status": "none",
            "summary": "I have no recent action to report. Ask me to add rooms, create a branch, or list tickets.",
        }
    return {"status": "ok", "summary": f"My last action: {entry['summary']}"}


def _format_number_runs(numbers: list[int]) -> str:
    if not numbers:
        return ""
    parts: list[str] = []
    start = prev = numbers[0]
    for n in numbers[1:]:
        if n == prev + 1:
            prev = n
            continue
        parts.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = n
    parts.append(str(start) if start == prev else f"{start}-{prev}")
    return ", ".join(parts)


def _merge_add_rooms_args(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    """Merge a follow-up reply with the floor or branch the agent asked about."""
    state_key = _agent_state_key(caller)
    pending = _pending_actions.get(state_key)
    if not pending:
        return args
    if pending.get("action") != "add_rooms" or time.time() - pending.get("at", 0) > _AGENT_STATE_TTL_SECONDS:
        _pending_actions.pop(state_key, None)
        return args
    merged = dict(pending.get("args") or {})
    for name, value in args.items():
        if name == "reason":
            continue
        if name == "branch":
            hint = str(value or "").strip()
            old_hint = str(merged.get("branch") or "").strip()
            if hint and hint.lower() not in old_hint.lower():
                merged["branch"] = (old_hint + " " + hint).strip() if old_hint else hint
        elif value not in (None, "", [], {}):
            merged[name] = value
    return merged


def _floor_numbers_from_args(args: dict[str, Any]) -> tuple[list[int], str | None]:
    floor_start, floor_end = args.get("floor_start"), args.get("floor_end")
    if floor_start not in (None, "") and floor_end not in (None, ""):
        try:
            start, end = int(floor_start), int(floor_end)
        except (TypeError, ValueError):
            return [], "Floor numbers must be whole numbers."
        if start > end:
            start, end = end, start
        if end - start > 30:
            return [], "I can add rooms on at most 30 floors in one request."
        return list(range(start, end + 1)), None
    try:
        return [int(args.get("floor_number"))], None
    except (TypeError, ValueError):
        return [], (
            "Tell me the floor number to add the rooms on (for example, floor 2), "
            "or a floor range such as 'from 2nd floor to 6th'."
        )


def _add_rooms_db(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    from backend.routers import layout as layout_router

    args = _merge_add_rooms_args(caller, args)
    floor_numbers, floor_err = _floor_numbers_from_args(args)
    if floor_err:
        _remember_pending(caller, "add_rooms", args)
        return {"status": "needs_info", "summary": floor_err}
    with get_connection() as conn:
        branch, err = _resolve_branch(conn, caller, args.get("branch"))
        if branch is None:
            _remember_pending(caller, "add_rooms", args)
            return {"status": "needs_info", "summary": err}
        fl_rows = _all(
            conn.execute(
                select(floors).where(
                    floors.c.business_id == caller.business_id,
                    floors.c.branch_id == branch["id"],
                )
            )
        )
        floor_by_number = {f["floor_number"]: f for f in fl_rows}
        room_counts: dict[int, int] = {}
        for row in _all(
            conn.execute(
                select(rooms.c.floor_id).where(
                    rooms.c.business_id == caller.business_id,
                    rooms.c.branch_id == branch["id"],
                )
            )
        ):
            room_counts[row["floor_id"]] = room_counts.get(row["floor_id"], 0) + 1

    user = _user_from_caller(caller)
    reason = str(args.get("reason") or "").strip() or "Requested through CRM Agent"
    location = branch["location"]

    room_number = str(args.get("room_number") or "").strip()
    raw_count = args.get("count")
    try:
        count = int(raw_count) if raw_count not in (None, "") else None
    except (TypeError, ValueError):
        return {"status": "error", "summary": "Room count must be a whole number between 1 and 100."}
    if count is not None and (isinstance(raw_count, bool) or count < 1 or count > 100):
        return {"status": "error", "summary": "Room count must be a whole number between 1 and 100."}
    room_type = str(args.get("room_type") or "normal").strip() or "normal"
    # Use the existing category label (for example "Normal") so new rooms match old ones.
    with get_connection() as conn:
        category = conn.execute(
            select(room_categories.c.name).where(
                room_categories.c.business_id == caller.business_id,
                room_categories.c.branch_id == branch["id"],
                func.lower(room_categories.c.name) == room_type.lower(),
            )
        ).first()
    if category is not None:
        room_type = category[0]
    facilities = args.get("facilities") or []
    packages = args.get("packages") or []
    notes = args.get("notes")

    if room_type.lower() != "normal" and category is None:
        category_path = f"/branches/{branch['id']}/room-categories"
        if not _can_use(caller, "POST", category_path):
            raise PermissionError(
                f"RBAC blocked: you need POST {category_path} permission to add the room category '{room_type}'."
            )
        try:
            category_payload = _validate_model(RoomCategoryCreate, {"name": room_type})
            res = layout_router.create_room_category(
                branch_id=branch["id"],
                request=_ToolRequest(
                    "POST",
                    "/branches/{branch_id}/room-categories",
                    {"branch_id": branch["id"]},
                ),
                payload=category_payload,
                user=user,
                reason=reason,
            )
        except HTTPException as exc:
            return _error_summary("Could not add room category", exc)
        ticket = _ticket_from_response(res)
        if ticket is not None:
            summary = (
                f"Ticket #{ticket.get('id')} raised for CEO approval: add room category '{room_type}' to {location}. "
                "After the CEO accepts it, ask me again to add the rooms."
            )
            _remember_result(caller, summary)
            return {"status": "ticket_raised", "ticket_id": ticket.get("id"), "summary": summary}

    multi_floor = len(floor_numbers) > 1
    added_parts: list[str] = []
    added_floors: list[int] = []
    added_total = 0
    skipped_parts: list[str] = []
    ticket_info: dict[str, Any] | None = None

    for floor_number in floor_numbers:
        floor = floor_by_number.get(floor_number)
        if multi_floor and floor is not None and room_counts.get(floor["id"], 0) > 0:
            skipped_parts.append(f"Floor {floor_number} (already has {room_counts[floor['id']]} rooms)")
            continue

        floor_created = False
        if floor is None:
            if not _can_use(caller, "POST", "/floors"):
                return {
                    "status": "error",
                    "summary": f"RBAC blocked: you need POST /floors permission to add a new floor to {location}.",
                }
            try:
                floor_payload = _validate_model(
                    FloorCreate,
                    {"branch_id": branch["id"], "floor_number": floor_number, "name": f"Floor {floor_number}"},
                )
                res = layout_router.create_floor(
                    request=_ToolRequest("POST", "/floors"),
                    payload=floor_payload,
                    user=user,
                    reason=reason,
                )
            except HTTPException as exc:
                ticket_info = _error_summary("Could not add floor", exc)
                break
            ticket = _ticket_from_response(res)
            if ticket is not None:
                ticket_info = {
                    "status": "ticket_raised",
                    "ticket_id": ticket.get("id"),
                    "summary": (
                        f"Ticket #{ticket.get('id')} raised for CEO approval: add Floor {floor_number} to {location}. "
                        "After the CEO accepts it, ask me again to add the rooms."
                    ),
                }
                break
            floor = res if isinstance(res, dict) else None
            if not floor or "id" not in floor:
                ticket_info = {"status": "error", "summary": "Could not add floor: the server returned no floor."}
                break
            floor_by_number[floor_number] = floor
            floor_created = True

        first_room = room_number or (f"{floor_number}01" if floor_number >= 0 else "")
        if not first_room:
            if floor_created:
                ticket_info = {
                    "status": "created",
                    "summary": f"Added Floor {floor_number} to {location}. Tell me the first room number and how many rooms to add.",
                }
            else:
                ticket_info = {
                    "status": "needs_info",
                    "summary": f"Floor {floor_number} already exists in {location}. Give me the first room number (for example 201) and how many rooms to add.",
                }
            break

        floor_count = count or 1
        use_bulk = floor_count > 1
        if not use_bulk and not _can_use(caller, "POST", "/rooms"):
            if _can_use(caller, "POST", "/rooms/bulk"):
                use_bulk = True
            else:
                return {
                    "status": "error",
                    "summary": "RBAC blocked: you need POST /rooms or POST /rooms/bulk permission to add rooms.",
                }
        if use_bulk and floor_count > 1 and not _can_use(caller, "POST", "/rooms/bulk"):
            return {
                "status": "error",
                "summary": f"RBAC blocked: you need POST /rooms/bulk permission to add {floor_count} rooms at once.",
            }

        data = {
            "floor_id": floor["id"],
            "room_number": first_room,
            "room_type": room_type,
            "facilities": facilities,
            "packages": packages,
            "notes": notes,
        }
        try:
            if use_bulk:
                data["count"] = floor_count
                payload = _validate_model(RoomBulkCreate, data)
                res = layout_router.create_rooms_bulk(
                    request=_ToolRequest("POST", "/rooms/bulk"),
                    payload=payload,
                    user=user,
                    reason=reason,
                )
            else:
                payload = _validate_model(RoomCreate, data)
                res = layout_router.create_room(
                    request=_ToolRequest("POST", "/rooms"),
                    payload=payload,
                    user=user,
                    reason=reason,
                )
        except HTTPException as exc:
            ticket_info = _error_summary(f"Could not add rooms on Floor {floor_number}", exc)
            break

        ticket = _ticket_from_response(res)
        if ticket is not None:
            noun = "room" if floor_count == 1 else f"{floor_count} rooms"
            span = first_room if floor_count == 1 else f"{first_room} onward"
            ticket_info = {
                "status": "ticket_raised",
                "ticket_id": ticket.get("id"),
                "summary": (
                    f"Ticket #{ticket.get('id')} raised for CEO approval: add {noun} ({span}, {room_type}) "
                    f"on Floor {floor_number} in {location}. The CEO can accept or decline it on the Tickets page."
                ),
            }
            break

        if use_bulk:
            numbers = [str(r.get("room_number")) for r in res if isinstance(r, dict) and r.get("room_number")]
            listed = ", ".join(numbers[:10]) + ("..." if len(numbers) > 10 else "")
            added_total += len(numbers) or floor_count
            added_floors.append(floor_number)
            added_parts.append(f"Floor {floor_number}: {len(numbers) or floor_count} rooms ({listed})")
        else:
            added = res.get("room_number") if isinstance(res, dict) else first_room
            added_total += 1
            added_floors.append(floor_number)
            added_parts.append(f"Floor {floor_number}: room {added} ({room_type})")

    if not added_parts and not skipped_parts:
        if ticket_info is not None:
            if ticket_info.get("status") == "ticket_raised":
                _remember_result(caller, str(ticket_info.get("summary") or ""))
            return ticket_info
        return {"status": "error", "summary": "No rooms were added."}

    summaries: list[str] = []
    if added_parts:
        if len(added_floors) == 1:
            summaries.append(f"Added {added_parts[0]} to {location}.")
        else:
            summaries.append(
                f"Added {added_total} room(s) on floors {_format_number_runs(added_floors)} in {location}: "
                + "; ".join(added_parts)
                + "."
            )
    if skipped_parts:
        summaries.append("Skipped " + "; ".join(skipped_parts) + ".")
    if ticket_info is not None:
        summaries.append(str(ticket_info.get("summary") or ""))
    summary = " ".join(part for part in summaries if part).strip()
    status = "created"
    if ticket_info is not None:
        status = str(ticket_info.get("status") or status)
    _remember_result(caller, summary)
    result: dict[str, Any] = {"status": status, "summary": summary}
    if ticket_info is not None and ticket_info.get("ticket_id") is not None:
        result["ticket_id"] = ticket_info["ticket_id"]
    return result


_TICKET_ACTION_ALIASES: dict[str, str] = {
    "add employee": "POST /employees",
    "create employee": "POST /employees",
    "add staff": "POST /employees",
    "create staff": "POST /employees",
    "update employee": "PATCH /employees/{employee_id}",
    "edit employee": "PATCH /employees/{employee_id}",
    "update salary": "PATCH /employees/{employee_id}",
    "delete employee": "DELETE /employees/{employee_id}",
    "remove employee": "DELETE /employees/{employee_id}",
    "add room": "POST /rooms",
    "create room": "POST /rooms",
    "delete room": "DELETE /rooms/{room_id}",
    "remove room": "DELETE /rooms/{room_id}",
    "add branch": "POST /branches",
    "create branch": "POST /branches",
    "delete branch": "DELETE /branches/{branch_id}",
    "add customer": "POST /customers",
    "create customer": "POST /customers",
    "add guest": "POST /customers",
    "add resource": "POST /resources",
    "add stock": "POST /resources",
    "update resource": "PATCH /resources/{resource_id}",
}


def _normalize_ticket_action(raw: str) -> str | None:
    text = raw.strip()
    match = re.match(r"^(post|put|patch|delete)\s+(/\S+)$", text, re.I)
    if match:
        return f"{match.group(1).upper()} {match.group(2).rstrip('.,;')}"
    key = re.sub(r"\s+", " ", text.lower()).strip(" .")
    if key in _TICKET_ACTION_ALIASES:
        return _TICKET_ACTION_ALIASES[key]
    for alias, action in _TICKET_ACTION_ALIASES.items():
        if alias in key:
            return action
    return None


def _raise_ticket_ai(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    if caller.user_type == "ceo":
        return {
            "status": "not_allowed",
            "summary": "CEOs approve tickets and do not raise them. Ask me to make the change directly instead.",
        }
    if not _can_use(caller, "POST", "/tickets"):
        raise PermissionError("RBAC blocked: you lack permission POST /tickets to raise a ticket.")
    action_raw = str(args.get("action") or "").strip()
    if not action_raw:
        return {
            "status": "needs_info",
            "summary": "Tell me the change to request, for example 'raise a ticket for POST /employees'.",
        }
    action = _normalize_ticket_action(action_raw)
    if action is None:
        return {
            "status": "needs_info",
            "summary": (
                "I could not match that to an API action. Tell me the action like 'POST /employees' "
                "or describe a supported change such as adding staff, updating salary, or deleting a room."
            ),
        }
    method, _, template = action.partition(" ")
    if method not in WRITE_METHODS:
        return {
            "status": "needs_info",
            "summary": "A ticket can only request a write action (POST, PUT, PATCH or DELETE). Example: POST /employees.",
        }
    target_id = args.get("target_id")
    names = re.findall(r"\{([^/}]+)\}", template)
    path_params: dict[str, Any] = {}
    if names:
        if target_id is None:
            return {
                "status": "needs_info",
                "summary": f"Which record should this ticket change? Give me the record ID for {template}.",
            }
        try:
            target_id = int(target_id)
        except (TypeError, ValueError):
            return {"status": "needs_info", "summary": "The record ID must be a number."}
        path_params = {names[0]: target_id}
    payload = args.get("payload") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return {"status": "error", "summary": "Ticket payload must be a JSON object."}
    if not isinstance(payload, dict):
        return {"status": "error", "summary": "Ticket payload must be a JSON object."}
    reason = str(args.get("reason") or "").strip() or "Requested through CRM Agent"
    user = _user_from_caller(caller)
    try:
        with get_connection() as conn:
            row = _raise_ticket(
                conn, user, action, target_id, payload, reason, path_params or None
            )
    except HTTPException as exc:
        return _error_summary("Could not raise ticket", exc)
    target_text = f" on record {target_id}" if target_id is not None else ""
    summary = (
        f"Ticket #{row.get('id')} raised for CEO approval: {action}{target_text}. "
        "The CEO can accept or decline it on the Tickets page."
    )
    _remember_result(caller, summary)
    return {"status": "ticket_raised", "ticket_id": row.get("id"), "summary": summary}


def _list_tickets_db(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    status = str(args.get("status") or "").strip().lower() or None
    if status and status not in ("pending", "accepted", "declined"):
        return {"status": "needs_info", "summary": "Ticket status must be pending, accepted or declined."}
    ticket_id: int | None = None
    if args.get("ticket_id") is not None:
        try:
            ticket_id = int(args["ticket_id"])
        except (TypeError, ValueError):
            return {"status": "needs_info", "summary": "The ticket ID must be a number."}
    with get_connection() as conn:
        query = select(tickets).where(tickets.c.business_id == caller.business_id)
        if caller.user_type != "ceo":
            query = query.where(tickets.c.requested_by == caller.user_id)
        if ticket_id is not None:
            query = query.where(tickets.c.id == ticket_id)
        elif status:
            query = query.where(tickets.c.status == status)
        rows = _all(conn.execute(query.order_by(tickets.c.id.desc()).limit(1 if ticket_id is not None else 10)))
    if not rows:
        if ticket_id is not None:
            return {"status": "none", "count": 0, "summary": f"Ticket #{ticket_id} was not found for your business."}
        suffix = f" with status {status}" if status else ""
        return {"status": "none", "count": 0, "summary": f"No tickets found{suffix}."}
    lines = []
    for r in rows:
        line = f"#{r['id']} {r['status']} — {r['action']} ({(r.get('reason') or '').strip() or 'no reason'})"
        if ticket_id is not None:
            note = (r.get("review_note") or "").strip()
            if note:
                line += f" [note: {note}]"
        lines.append(line)
    if ticket_id is not None:
        return {"status": "ok", "count": 1, "summary": "Ticket: " + lines[0] + "."}
    summary = "Recent tickets: " + "; ".join(lines) + "."
    if caller.user_type == "ceo":
        pending = sum(1 for r in rows if r["status"] == "pending" and not _is_expired(r))
        if pending:
            summary += f" {pending} pending ticket(s) need your approval on the Tickets page."
        else:
            summary += " No pending tickets need your approval right now."
    return {"status": "ok", "count": len(rows), "summary": summary}


_WORD_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}


def _extract_branch_location(query: str) -> str:
    match = re.search(
        r"\bbranch\b(?:\s+(?:named|called|at|in|for))?\s*[:\-]?\s*(.+)$",
        query,
        re.I,
    )
    if not match:
        return ""
    value = match.group(1).strip()
    value = re.split(r"\s+(?:with|timezone|time zone|tz\s*[:=]|reason|because|and\s+add)\b", value, maxsplit=1, flags=re.I)[0]
    value = value.strip(" .,;:\"'")
    value = re.sub(r"^(?:a|an|the|new)\s+", "", value, flags=re.I)
    return value[:255].strip()


def _extract_timezone(query: str) -> str | None:
    match = re.search(
        r"(?:timezone|time zone|tz)\s*[:=]?\s*([A-Za-z]+/[A-Za-z_]+|[A-Za-z]+)",
        query,
        re.I,
    )
    return match.group(1) if match else None


def _parse_floor_number(query: str) -> int | None:
    low = query.lower()
    match = re.search(r"\bfloor\s*(?:number\s*|no\.?\s*|#)?(-?\d+)", low)
    if not match:
        match = re.search(r"\b(-?\d+)\s*(?:st|nd|rd|th)?\s+floor\b", low)
    if match:
        return int(match.group(1))
    for word, value in _WORD_NUMBERS.items():
        if re.search(rf"\b{word}\s+floor\b", low):
            return value
    return None


_FLOOR_RANGE_PATTERNS = (
    re.compile(r"\bfloors?\s*(?:number\s*)?(\d+)\s*(?:-|to|through|till|until)\s*(?:floor\s*)?(\d+)\b"),
    re.compile(
        r"\b(?:from\s+)?(?:the\s+)?(\d+)(?:st|nd|rd|th)?\s+floor\s*(?:-|to|through|till|until)\s*"
        r"(?:the\s+)?(?:floor\s*)?(\d+)(?:st|nd|rd|th)?\b"
    ),
    re.compile(r"\b(?:from\s+)?(?:the\s+)?floor\s*(\d+)\s*(?:-|to|through|till|until)\s*(?:the\s+)?floor\s*(\d+)\b"),
)


def _parse_floor_range(query: str) -> tuple[int, int] | None:
    low = query.lower()
    for pattern in _FLOOR_RANGE_PATTERNS:
        match = pattern.search(low)
        if match:
            start, end = int(match.group(1)), int(match.group(2))
            if start > end:
                start, end = end, start
            return start, end
    return None


_ROOM_TYPE_STOPWORDS = {
    "a",
    "an",
    "the",
    "new",
    "another",
    "more",
    "some",
    "single",
    "same",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "these",
    "those",
    "each",
    "every",
    "all",
    "floor",
    "floors",
    "room",
    "rooms",
    "category",
    "categories",
    "type",
    "should",
    "have",
    "with",
    "and",
    "to",
    "from",
    "for",
    "on",
    "in",
    "of",
}


def _extract_add_rooms_args(query: str) -> dict[str, Any]:
    low = query.lower()
    args: dict[str, Any] = {"reason": query[:2000], "branch": query[:255]}
    floor_range = _parse_floor_range(low)
    if floor_range is not None:
        args["floor_start"], args["floor_end"] = floor_range
        # Blank the floor range so its numbers are not read as room numbers.
        cleaned = low
        for pattern in _FLOOR_RANGE_PATTERNS:
            cleaned = pattern.sub(lambda m: " " * len(m.group(0)), cleaned)
        low = cleaned
    else:
        floor_number = _parse_floor_number(low)
        if floor_number is not None:
            args["floor_number"] = floor_number
    count: int | None = None
    room_number = ""
    range_match = re.search(r"\b(\d+)\s*(?:-|to|through)\s*(\d+)\b", low)
    if range_match:
        start, end = int(range_match.group(1)), int(range_match.group(2))
        if end >= start and end - start < 100:
            room_number = range_match.group(1)
            count = end - start + 1
    if not room_number:
        count_match = re.search(r"\b(\d+)\s+(?:[a-z][a-z-]*\s+)?rooms?\b", low)
        if count_match:
            count = int(count_match.group(1))
    if not room_number:
        start_match = re.search(
            r"\b(?:starting|start|from|numbered|beginning)(?:\s+(?:at|with|from|number))?\s+([A-Za-z0-9][A-Za-z0-9-]*)",
            low,
        )
        if start_match and start_match.group(1) != "floor":
            room_number = start_match.group(1)
    if not room_number:
        room_match = re.search(r"\brooms?\s*(?:number|no\.?|#)?\s*([A-Za-z0-9-]+)", low)
        if room_match and any(ch.isdigit() for ch in room_match.group(1)):
            room_number = room_match.group(1)
    if room_number:
        args["room_number"] = room_number[:20]
    if count is not None and 1 <= count <= 100:
        args["count"] = count
    candidates: list[str] = []
    type_match = re.search(r"\b(?:add|create|new)\s+(?:\d+\s+)?([A-Za-z][A-Za-z-]*)\s+rooms?\b", query, re.I)
    if type_match:
        candidates.append(type_match.group(1))
    for pattern in (
        r"\b(?:all|every)\s+(?:of\s+them\s+)?(?:should\s+be\s+|are\s+)?([A-Za-z][A-Za-z-]*)\b",
        r"\b([A-Za-z][A-Za-z-]*)\s+(?:category|type)\b",
    ):
        type_match = re.search(pattern, query, re.I)
        if type_match:
            candidates.append(type_match.group(1))
    for candidate in candidates:
        if candidate.lower() not in _ROOM_TYPE_STOPWORDS:
            args["room_type"] = candidate[:50]
            break
    return args


def _extract_ticket_args(query: str) -> dict[str, Any]:
    low = query.lower()
    args: dict[str, Any] = {"reason": query[:2000]}
    explicit = re.search(r"\b(POST|PUT|PATCH|DELETE)\s+(/\S+)", query, re.I)
    if explicit:
        args["action"] = f"{explicit.group(1).upper()} {explicit.group(2).rstrip('.,;')}"
    else:
        text = re.sub(r"\s+(?:for|to)\s+", " ", low)
        text = re.sub(r"\braise\s+(?:a\s+|an\s+)?ticket\b|\bcreate\s+ticket\b|\bopen\s+ticket\b", "", text)
        action = _normalize_ticket_action(text.strip(" .,"))
        if action:
            args["action"] = action
    target_match = re.search(r"\b(?:employee|staff|room|branch|customer|guest|resource|ticket)\s*(?:id\s*|#)?(\d+)\b", low)
    if target_match:
        args["target_id"] = int(target_match.group(1))
    action = str(args.get("action") or "")
    if action.startswith("PATCH /employees/"):
        payload: dict[str, Any] = {}
        salary_match = re.search(r"\bsalary\b.*?(\d+)", low)
        if salary_match:
            payload["salary"] = int(salary_match.group(1))
        if payload:
            args["payload"] = payload
    return args


def _detect_agent_intent(query: str) -> tuple[str, dict[str, Any]] | None:
    """Map clear write/status commands to a tool so they always run, even offline."""
    text = (query or "").strip()
    if not text:
        return None
    low = text.lower()
    # Ticket questions come first so "show my tickets" is never treated as a write.
    raise_cmd = re.search(r"\b(raise|create|open|file|submit|make)\s+(?:a\s+|an\s+)?(?:approval\s+)?ticket\b", low)
    starts_ticket_action = low.startswith("ticket ") and bool(
        re.search(r"\b(post|put|patch|delete)\b", low) or "/" in low
    )
    if re.search(r"\btickets?\b", low) and not raise_cmd and not starts_ticket_action:
        status = next((s for s in ("pending", "accepted", "declined") if s in low), None)
        args: dict[str, Any] = {"status": status} if status else {}
        id_match = re.search(r"\bticket\s*(?:id\s*|number\s*|no\.?\s*|#)?(\d+)\b", low)
        if id_match:
            args["ticket_id"] = int(id_match.group(1))
        return ("list_tickets", args)

    if re.match(r"^(did you|did it|did that|is it done|is that done|have you|has it|are you done|done)\b", low) or re.search(
        r"\b(did (you|it|that) (work|happen|done)|is it done|did the agent)\b", low
    ):
        return ("last_result", {})

    # Do not hijack booking, guest or stay questions as room additions.
    booking_words = ("book", "booking", "guest", "stay", "check-in", "check out", "checkout", "reservation", "availability", "customer")
    read_or_change = bool(
        re.search(r"\b(delete|remove|update|edit|rename|change|cancel|how many|how much|count|layout)\b", low)
        or re.match(r"^(show|list|view|what|check|tell me)\b", low)
    )
    if (
        re.search(r"\brooms?\b", low)
        and (re.search(r"\b(add|create|new|make)\b", low) or re.search(r"\bfloors?\b", low))
        and not any(w in low for w in booking_words)
        and not read_or_change
    ):
        return ("add_rooms", _extract_add_rooms_args(text))

    if re.search(r"\b(create|add|open|make|new)\b", low) and re.search(r"\bbranch\b", low):
        args: dict[str, Any] = {"reason": text[:2000]}
        location = _extract_branch_location(text)
        if location:
            args["location"] = location
        timezone = _extract_timezone(text)
        if timezone:
            args["timezone"] = timezone
        return ("create_branch", args)

    if raise_cmd or starts_ticket_action or low.startswith("ticket "):
        return ("raise_ticket", _extract_ticket_args(text))

    return None


def _list_branches_db(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    from backend.routers import branches as branches_router

    try:
        rows = branches_router.list_branches(user=_user_from_caller(caller))
    except Exception as exc:
        return _error_summary("Could not list branches", exc)
    if not rows:
        return {"status": "none", "count": 0, "summary": "No branches found."}
    items = "; ".join(f"#{b['id']} {b['location']}" for b in rows[:20])
    return {"status": "ok", "count": len(rows), "summary": f"Branches ({len(rows)}): {items}."}


def _list_employees_db(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    from backend.routers import employees as employees_router

    try:
        rows = employees_router.list_employees(user=_user_from_caller(caller))
    except Exception as exc:
        return _error_summary("Could not list employees", exc)
    q = str(args.get("query") or "").strip().lower()
    if q:
        rows = [
            r
            for r in rows
            if q in str(r.get("name") or "").lower() or q in str(r.get("role") or "").lower()
        ]
    if not rows:
        return {"status": "none", "count": 0, "summary": "No employees found."}
    items = "; ".join(
        f"#{r['id']} {r.get('name') or 'Employee'} ({r.get('role') or 'staff'}, branch {r.get('branch_id')})"
        for r in rows[:20]
    )
    return {"status": "ok", "count": len(rows), "summary": f"Employees ({len(rows)}): {items}."}


def _list_customers_db(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    from backend.routers import customers as customers_router

    try:
        rows = customers_router.list_customers(branch_id=None, review=None, user=_user_from_caller(caller))
    except Exception as exc:
        return _error_summary("Could not list customers", exc)
    q = str(args.get("query") or "").strip().lower()
    if q:
        rows = [
            r
            for r in rows
            if q in str(r.get("name") or "").lower() or q in str(r.get("booking_id") or "").lower()
        ]
    if not rows:
        return {"status": "none", "count": 0, "summary": "No customers found."}
    items = "; ".join(
        f"{r.get('name') or 'Guest'} (booking {r.get('booking_id') or '-'}, branch {r.get('branch_id')}, review {r.get('review') or 'none'})"
        for r in rows[:15]
    )
    return {"status": "ok", "count": len(rows), "summary": f"Customers ({len(rows)}): {items}."}


def _list_tasks_db(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    from backend.routers import tasks as tasks_router

    status = str(args.get("status") or "").strip().lower() or None
    try:
        rows = tasks_router.list_tasks(status=status, branch_id=None, user=_user_from_caller(caller))
    except Exception as exc:
        return _error_summary("Could not list tasks", exc)
    q = str(args.get("query") or "").strip().lower()
    if q:
        rows = [
            r
            for r in rows
            if q in str(r.get("title") or "").lower()
            or q in str(r.get("description") or "").lower()
        ]
    if not rows:
        return {"status": "none", "count": 0, "summary": "No tasks found."}
    items = "; ".join(
        f"#{r.get('id')} {r.get('title')} ({r.get('status')})" for r in rows[:15]
    )
    return {"status": "ok", "count": len(rows), "summary": f"Tasks ({len(rows)}): {items}."}


def _list_invoices_db(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    from backend.routers import billing as billing_router

    try:
        rows = billing_router.list_invoices(user=_user_from_caller(caller))
    except Exception as exc:
        return _error_summary("Could not list invoices", exc)
    q = str(args.get("query") or "").strip().lower()
    if q:
        rows = [
            r
            for r in rows
            if q in str(r.get("invoice_number") or "").lower()
            or q in str(r.get("customer_name") or "").lower()
        ]
    if not rows:
        return {"status": "none", "count": 0, "summary": "No invoices found."}
    items = "; ".join(
        f"{r.get('invoice_number')} ({r.get('customer_name') or 'Guest'}, {r.get('total_amount')}, {r.get('payment_status')})"
        for r in rows[:15]
    )
    return {"status": "ok", "count": len(rows), "summary": f"Invoices ({len(rows)}): {items}."}


def _list_payment_links_db(caller: CallerContext, args: dict[str, Any]) -> dict[str, Any]:
    from backend.routers import billing as billing_router

    try:
        rows = billing_router.list_payment_links(user=_user_from_caller(caller))
    except Exception as exc:
        return _error_summary("Could not list payment links", exc)
    q = str(args.get("query") or "").strip().lower()
    if q:
        rows = [
            r
            for r in rows
            if q in str(r.get("customer_name") or "").lower()
            or q in str(r.get("customer_phone") or "").lower()
        ]
    if not rows:
        return {"status": "none", "count": 0, "summary": "No payment links found."}
    items = "; ".join(
        f"{r.get('customer_name') or 'Guest'} ({r.get('amount')}, {r.get('status')})"
        for r in rows[:15]
    )
    return {"status": "ok", "count": len(rows), "summary": f"Payment links ({len(rows)}): {items}."}


_agent = HotelAgent(
    store=_rag_store,
    meter=_meter,
    booking_lookup_fn=_lookup_booking_db,
    payment_verify_fn=_verify_payment_db,
    resource_lookup_fn=_lookup_resources_db,
    history_lookup_fn=_lookup_history_db,
    layout_fn=_branch_layout_db,
    create_branch_fn=_create_branch_db,
    add_rooms_fn=_add_rooms_db,
    raise_ticket_fn=_raise_ticket_ai,
    list_tickets_fn=_list_tickets_db,
    list_branches_fn=_list_branches_db,
    list_employees_fn=_list_employees_db,
    list_customers_fn=_list_customers_db,
    list_tasks_fn=_list_tasks_db,
    list_invoices_fn=_list_invoices_db,
    list_payment_links_fn=_list_payment_links_db,
    last_result_fn=_last_result_db,
    intent_fn=_detect_agent_intent,
)


class AiChatIn(BaseModel):
    query: str = Field(min_length=1, max_length=4000)


@router.get("/ai/usage")
def get_ai_usage(user: dict[str, Any] = Depends(require_permission)) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    return _meter.summary(biz_id)


@router.post("/ai/documents", status_code=201)
async def upload_ai_document(
    file: UploadFile = File(...),
    mode: str = Form("new"),
    parent_doc_id: str | None = Form(None),
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    if mode == "update" and user.get("user_type") != "ceo":
        raise HTTPException(status_code=403, detail="Only a CEO can update existing knowledge documents")
    data = await file.read()
    try:
        return ingest_document(
            store=_rag_store,
            chunker=_chunker,
            business_id=biz_id,
            filename=file.filename or "document.txt",
            data=data,
            mode=mode,
            parent_doc_id=parent_doc_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _caller_from_user(user: dict[str, Any], biz_id: int) -> CallerContext:
    """Deterministically extract business_id, branch_id, employee_id, and live DB permissions."""
    user_type = user.get("user_type") or "employee"
    perms = list(user.get("permissions") or [])
    branch_id = user.get("branch_id")
    role = str(user.get("role") or "staff")
    if user_type == "employee":
        with get_connection() as conn:
            emp = _one(
                conn.execute(
                    select(employees).where(
                        employees.c.id == int(user["id"]),
                        employees.c.business_id == biz_id,
                    )
                )
            )
            if emp:
                perms = list(emp.get("permissions") or [])
                branch_id = emp.get("branch_id")
                role = str(emp.get("role") or role)
    return CallerContext(
        business_id=biz_id,
        user_type=user_type,
        user_id=int(user["id"]),
        role=role,
        branch_id=branch_id,
        permissions=perms,
    )


@router.post("/ai/chat")
async def ai_chat(
    payload: AiChatIn, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    caller = _caller_from_user(user, biz_id)
    statuses: list[str] = []
    tokens: list[str] = []
    try:
        async for ev in _agent.stream_run(caller=caller, query=payload.query):
            if ev["type"] == "status":
                statuses.append(ev["text"])
            elif ev["type"] == "token":
                tokens.append(ev["text"])
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "statuses": statuses,
        "answer": "".join(tokens).strip(),
        "usage": _meter.summary(biz_id),
    }


@router.post("/ai/chat/stream")
async def ai_chat_stream(
    payload: AiChatIn, user: dict[str, Any] = Depends(require_permission)
) -> StreamingResponse:
    biz_id = _require_business_id(user)
    caller = _caller_from_user(user, biz_id)

    async def event_gen():
        try:
            async for ev in _agent.stream_run(caller=caller, query=payload.query):
                yield f"data: {json.dumps(ev)}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'usage': _meter.summary(biz_id)})}\n\n"
        except (PermissionError, ValueError) as exc:
            yield f"data: {json.dumps({'type': 'error', 'text': str(exc)})}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'text': str(exc)})}\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
