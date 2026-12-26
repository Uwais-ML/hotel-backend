"""FastAPI router for the Dual-Sided Agentic RAG Assistant, Document Upload, and 2M Token Metering."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from AI.agent import CallerContext, HotelAgent, TokenMeter
from AI.backend.database import DocumentDedupStore
from AI.rag import ParentChildChunker
from AI.rag.ingest import ingest_document
from backend.deps import require_permission
from backend.helpers import _all, _one, _require_business_id
from backend.tables import audit_log, bookings, invoices, payment_links, resources
from db.database import get_connection

router = APIRouter()

_rag_store = DocumentDedupStore()
_chunker = ParentChildChunker()
_meter = TokenMeter()


def _lookup_booking_db(caller: CallerContext, query: str) -> dict[str, Any]:
    with get_connection() as conn:
        q = select(bookings).where(bookings.c.business_id == caller.business_id)
        if caller.user_type != "ceo" and caller.branch_id is not None:
            q = q.where(bookings.c.branch_id == caller.branch_id)
        rows = _all(conn.execute(q.order_by(bookings.c.id.desc()).limit(25)))
    q_low = query.lower()
    matched = [
        b for b in rows
        if (b.get("code") and b["code"].lower() in q_low)
        or (b.get("primary_guest_name") and b["primary_guest_name"].lower() in q_low)
        or (b.get("primary_guest_phone") and b["primary_guest_phone"] in q_low)
    ]
    target = matched[0] if matched else (rows[0] if rows else None)
    if not target:
        return {"status": "none", "summary": "No matching bookings found."}
    return {
        "status": "found",
        "code": target["code"],
        "summary": (
            f"Booking {target['code']} for {target.get('primary_guest_name') or 'Guest'}: "
            f"check-in {target['check_in_date']}, check-out {target['check_out_date']}, "
            f"status {target.get('status', 'booked')}."
        ),
    }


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


_agent = HotelAgent(
    store=_rag_store,
    meter=_meter,
    booking_lookup_fn=_lookup_booking_db,
    payment_verify_fn=_verify_payment_db,
    resource_lookup_fn=_lookup_resources_db,
    history_lookup_fn=_lookup_history_db,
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


@router.post("/ai/chat")
async def ai_chat(
    payload: AiChatIn, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    caller = CallerContext(
        business_id=biz_id,
        user_type=user.get("user_type") or "employee",
        user_id=int(user["id"]),
        role=str(user.get("role") or "staff"),
        branch_id=user.get("branch_id"),
        permissions=list(user.get("permissions") or []),
    )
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
