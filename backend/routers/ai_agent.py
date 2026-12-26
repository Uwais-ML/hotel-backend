"""FastAPI router for the Dual-Sided Agentic RAG Assistant, Document Upload, and 2M Token Metering."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from AI.agent import CallerContext, HotelAgent, TokenMeter
from AI.backend.database import DocumentDedupStore
from AI.rag import ParentChildChunker
from AI.rag.ingest import ingest_document
from backend.deps import require_permission
from backend.helpers import _all, _one, _require_business_id, _utcnow
from backend.tables import audit_log, bookings, branches, customers, employees, floors, invoices, payment_links, resources, rooms, stays
from db.database import get_connection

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


def _branch_layout_db(caller: CallerContext, query: str) -> dict[str, Any]:
    import re
    from sqlalchemy import insert
    from db.database import endpoint_matches

    q_low = query.lower()
    wants_add = any(w in q_low for w in ("add ", "create ", "clone ", "duplicate ")) and "floor" in q_low
    with get_connection() as conn:
        br_rows = _all(conn.execute(select(branches).where(branches.c.business_id == caller.business_id)))
        target_branch = None
        if caller.user_type != "ceo" and caller.branch_id is not None:
            target_branch = next((b for b in br_rows if b["id"] == caller.branch_id), None)
        else:
            target_branch = next((b for b in br_rows if b["location"].lower() in q_low), br_rows[0] if br_rows else None)
        if not target_branch:
            return {"status": "none", "summary": "No matching branch found."}

        bid = target_branch["id"]
        fl_rows = _all(
            conn.execute(select(floors).where(floors.c.business_id == caller.business_id, floors.c.branch_id == bid).order_by(floors.c.floor_number))
        )
        rm_rows = _all(
            conn.execute(select(rooms).where(rooms.c.business_id == caller.business_id, rooms.c.branch_id == bid).order_by(rooms.c.id))
        )

        if not wants_add:
            return {
                "status": "ok",
                "summary": f"{target_branch['location']} branch has {len(fl_rows)} floor(s) and {len(rm_rows)} room(s).",
            }

        if caller.user_type != "ceo" and "*" not in caller.permissions:
            if not (endpoint_matches(caller.permissions, "POST", "/floors") and endpoint_matches(caller.permissions, "POST", "/rooms")):
                raise PermissionError("RBAC blocked: you need POST /floors and POST /rooms permission to add floors.")

        word_nums = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
        count = 1
        m = re.search(r"\b(\d+)\s+more\s+floor", q_low) or re.search(r"\badd\s+(\d+)\s+", q_low)
        if m:
            count = max(1, min(10, int(m.group(1))))
        else:
            for w, n in word_nums.items():
                if f" {w} " in f" {q_low} ":
                    count = n
                    break

        template_floor = fl_rows[0] if fl_rows else None
        template_rooms = [r for r in rm_rows if template_floor and r["floor_id"] == template_floor["id"]] if template_floor else []
        max_floor_num = max((f["floor_number"] for f in fl_rows), default=0)
        created_floors = 0
        created_rooms = 0
        for i in range(1, count + 1):
            fnum = max_floor_num + i
            new_fl = _one(
                conn.execute(
                    insert(floors)
                    .values(
                        business_id=caller.business_id,
                        branch_id=bid,
                        floor_number=fnum,
                        name=f"Floor {fnum}",
                        created_at=_utcnow(),
                    )
                    .returning(floors)
                )
            )
            created_floors += 1
            for idx, tr in enumerate(template_rooms, start=1):
                rnum = f"{fnum}{idx:02d}"
                conn.execute(
                    insert(rooms).values(
                        business_id=caller.business_id,
                        branch_id=bid,
                        floor_id=new_fl["id"],
                        category_id=tr.get("category_id"),
                        room_number=rnum,
                        room_type=tr.get("room_type") or "normal",
                        facilities=tr.get("facilities") or [],
                        capacity=tr.get("capacity") or 2,
                        rate=tr.get("rate"),
                        created_at=_utcnow(),
                    )
                )
                created_rooms += 1

        return {
            "status": "created",
            "summary": (
                f"Added {created_floors} floor(s) and {created_rooms} room(s) to {target_branch['location']} branch "
                f"(now {len(fl_rows) + created_floors} floors and {len(rm_rows) + created_rooms} rooms total)."
            ),
        }


_agent = HotelAgent(
    store=_rag_store,
    meter=_meter,
    booking_lookup_fn=_lookup_booking_db,
    payment_verify_fn=_verify_payment_db,
    resource_lookup_fn=_lookup_resources_db,
    history_lookup_fn=_lookup_history_db,
    layout_fn=_branch_layout_db,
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
