"""Meta Embedded Signup, WhatsApp Business CRM, Standardized Templates, and Webhook."""

from __future__ import annotations

import os
import secrets
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import insert, select, update

from backend.deps import require_permission
from backend.helpers import _all, _one, _require_business_id, _require_ceo, _utcnow
from backend.tables import (
    bookings,
    ceos,
    customers,
    notifications,
    whatsapp_connections,
    whatsapp_messages,
    whatsapp_templates,
)
from db.database import get_connection

router = APIRouter()

DEFAULT_TEMPLATES = (
    {
        "name": "booking_confirmation",
        "category": "booking_confirmation",
        "body": "Hello {{guest_name}}, your booking {{booking_code}} is confirmed for {{dates}}. Reply with your ID photo to complete check-in verification.",
        "status": "approved",
        "auto_trigger": True,
    },
    {
        "name": "document_verification_in_progress",
        "category": "document_verification",
        "body": "Thank you {{guest_name}}. Your document verification is now in progress and our front desk will confirm shortly.",
        "status": "approved",
        "auto_trigger": True,
    },
    {
        "name": "payment_link",
        "category": "payment_link",
        "body": "Hello {{guest_name}}, please complete your booking payment of INR {{amount}} using this link: {{checkout_url}}",
        "status": "approved",
        "auto_trigger": True,
    },
    {
        "name": "check_in_welcome",
        "category": "welcome",
        "body": "Welcome to our hotel, {{guest_name}}! Let us know here on WhatsApp if you need anything during your stay.",
        "status": "approved",
        "auto_trigger": True,
    },
)


class EmbeddedSignupIn(BaseModel):
    code: str | None = None
    redirect_uri: str | None = None
    waba_id: str | None = Field(default=None, max_length=80)
    phone_number_id: str | None = Field(default=None, max_length=80)
    display_phone: str | None = Field(default=None, max_length=30)
    access_token: str | None = None


class TemplateCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    category: str = Field(default="custom", max_length=40)
    body: str = Field(min_length=1, max_length=2000)
    auto_trigger: bool = True


class SendWhatsAppIn(BaseModel):
    customer_phone: str = Field(min_length=4, max_length=20)
    customer_name: str | None = Field(default=None, max_length=120)
    booking_id: int | None = None
    template_name: str | None = Field(default=None, max_length=80)
    message_text: str | None = Field(default=None, max_length=2000)


class VerifyDocIn(BaseModel):
    verification_status: str = Field(pattern="^(in_progress|verified|rejected)$")


def _seed_default_templates(conn, biz_id: int) -> None:
    existing = _all(
        conn.execute(select(whatsapp_templates).where(whatsapp_templates.c.business_id == biz_id))
    )
    if existing:
        return
    now = _utcnow()
    for tpl in DEFAULT_TEMPLATES:
        conn.execute(
            insert(whatsapp_templates).values(
                business_id=biz_id,
                name=tpl["name"],
                category=tpl["category"],
                body=tpl["body"],
                status=tpl["status"],
                auto_trigger=tpl["auto_trigger"],
                updated_at=now,
            )
        )


def _notify_ceos(conn, biz_id: int, kind: str, message: str) -> None:
    for ceo_row in _all(conn.execute(select(ceos).where(ceos.c.business_id == biz_id))):
        conn.execute(
            insert(notifications).values(
                business_id=biz_id,
                user_type="ceo",
                user_id=ceo_row["id"],
                kind=kind,
                message=message,
            )
        )


def _dispatch_meta_message(conn_row: dict[str, Any] | None, to_phone: str, body: str) -> None:
    if not conn_row or conn_row.get("status") != "connected":
        return
    token = conn_row.get("access_token") or ""
    phone_id = conn_row.get("phone_number_id") or ""
    if not token or not phone_id or token.startswith("meta-connected-"):
        return
    try:
        httpx.post(
            f"https://graph.facebook.com/v21.0/{phone_id}/messages",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "messaging_product": "whatsapp",
                "to": to_phone.lstrip("+"),
                "type": "text",
                "text": {"body": body},
            },
            timeout=5.0,
        )
    except Exception:
        pass


@router.get("/whatsapp/config")
def get_whatsapp_config(
    request: Request, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        row = _one(
            conn.execute(
                select(whatsapp_connections).where(whatsapp_connections.c.business_id == biz_id)
            )
        )
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    base_url = f"{proto}://{host}".rstrip("/")
    webhook_url = f"{base_url}/webhooks/whatsapp/{biz_id}"
    safe_conn = None
    if row:
        safe_conn = {
            "id": row["id"],
            "waba_id": row["waba_id"],
            "phone_number_id": row["phone_number_id"],
            "display_phone": row["display_phone"],
            "verify_token": row["verify_token"],
            "status": row["status"],
            "connected_at": row["connected_at"],
        }
    return {
        "connected": bool(row and row["status"] == "connected"),
        "connection": safe_conn,
        "webhook_url": webhook_url,
        "meta_app_id": os.getenv("META_APP_ID", ""),
        "meta_config_id": os.getenv("META_EMBEDDED_CONFIG_ID", ""),
    }


@router.post("/whatsapp/embedded-signup")
def whatsapp_embedded_signup(
    payload: EmbeddedSignupIn, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    _require_ceo(user, "connect WhatsApp Business")
    biz_id = _require_business_id(user)
    access_token = (payload.access_token or "").strip()
    app_id = os.getenv("META_APP_ID", "").strip()
    app_secret = os.getenv("META_APP_SECRET", "").strip()
    if payload.code and app_id and app_secret and not access_token:
        oauth_params = {
            "client_id": app_id,
            "client_secret": app_secret,
            "code": payload.code,
        }
        if payload.redirect_uri:
            oauth_params["redirect_uri"] = payload.redirect_uri
        try:
            resp = httpx.get(
                "https://graph.facebook.com/v21.0/oauth/access_token",
                params=oauth_params,
                timeout=8.0,
            )
            if resp.is_success:
                access_token = resp.json().get("access_token", "")
            else:
                detail = resp.json().get("error", {}).get("message") or resp.text
                raise HTTPException(status_code=400, detail=f"Meta OAuth error: {detail}")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Meta OAuth request failed: {exc}")

    waba_id = (payload.waba_id or "").strip() or f"waba_{biz_id}"
    phone_number_id = (payload.phone_number_id or "").strip() or f"phone_{biz_id}"
    display_phone = (payload.display_phone or "").strip() or None

    if access_token and not access_token.startswith("meta-connected-"):
        if not waba_id.startswith("waba_"):
            try:
                httpx.post(
                    f"https://graph.facebook.com/v21.0/{waba_id}/subscribed_apps",
                    headers={"Authorization": f"Bearer {access_token}"},
                    timeout=6.0,
                )
            except Exception:
                pass
        if not phone_number_id.startswith("phone_") and not display_phone:
            try:
                p_resp = httpx.get(
                    f"https://graph.facebook.com/v21.0/{phone_number_id}",
                    params={"fields": "display_phone_number"},
                    headers={"Authorization": f"Bearer {access_token}"},
                    timeout=6.0,
                )
                if p_resp.is_success:
                    display_phone = p_resp.json().get("display_phone_number") or display_phone
            except Exception:
                pass

    if not access_token:
        access_token = f"meta-connected-{secrets.token_hex(8)}"
    verify_token = f"hotel_wa_{biz_id}_{secrets.token_hex(6)}"

    with get_connection() as conn:
        existing = _one(
            conn.execute(
                select(whatsapp_connections).where(whatsapp_connections.c.business_id == biz_id)
            )
        )
        now = _utcnow()
        if existing:
            row = _one(
                conn.execute(
                    update(whatsapp_connections)
                    .where(whatsapp_connections.c.id == existing["id"])
                    .values(
                        waba_id=waba_id,
                        phone_number_id=phone_number_id,
                        display_phone=display_phone or existing["display_phone"],
                        access_token=access_token,
                        status="connected",
                        connected_at=now,
                    )
                    .returning(whatsapp_connections)
                )
            )
        else:
            row = _one(
                conn.execute(
                    insert(whatsapp_connections)
                    .values(
                        business_id=biz_id,
                        waba_id=waba_id,
                        phone_number_id=phone_number_id,
                        display_phone=display_phone,
                        access_token=access_token,
                        verify_token=verify_token,
                        status="connected",
                        connected_at=now,
                    )
                    .returning(whatsapp_connections)
                )
            )
        _seed_default_templates(conn, biz_id)
    return {
        "status": "connected",
        "waba_id": row["waba_id"],
        "phone_number_id": row["phone_number_id"],
        "display_phone": row["display_phone"],
        "verify_token": row["verify_token"],
    }


@router.get("/whatsapp/templates")
def list_whatsapp_templates(user: dict[str, Any] = Depends(require_permission)) -> list[dict[str, Any]]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        _seed_default_templates(conn, biz_id)
        return _all(
            conn.execute(
                select(whatsapp_templates)
                .where(whatsapp_templates.c.business_id == biz_id)
                .order_by(whatsapp_templates.c.id)
            )
        )


@router.post("/whatsapp/templates", status_code=201)
def create_whatsapp_template(
    payload: TemplateCreateIn, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    status = "approved" if user.get("user_type") == "ceo" else "pending"
    with get_connection() as conn:
        return _one(
            conn.execute(
                insert(whatsapp_templates)
                .values(
                    business_id=biz_id,
                    name=payload.name.strip().lower().replace(" ", "_"),
                    category=payload.category.strip(),
                    body=payload.body.strip(),
                    status=status,
                    auto_trigger=payload.auto_trigger,
                    updated_at=_utcnow(),
                )
                .returning(whatsapp_templates)
            )
        )


@router.post("/whatsapp/templates/{template_id}/approve")
def approve_whatsapp_template(
    template_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    _require_ceo(user, "approve WhatsApp templates")
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        row = _one(
            conn.execute(
                select(whatsapp_templates).where(
                    whatsapp_templates.c.id == template_id,
                    whatsapp_templates.c.business_id == biz_id,
                )
            )
        )
        if not row:
            raise HTTPException(status_code=404, detail="Template not found")
        return _one(
            conn.execute(
                update(whatsapp_templates)
                .where(whatsapp_templates.c.id == template_id)
                .values(status="approved", updated_at=_utcnow())
                .returning(whatsapp_templates)
            )
        )


@router.get("/whatsapp/messages")
def list_whatsapp_messages(user: dict[str, Any] = Depends(require_permission)) -> list[dict[str, Any]]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        return _all(
            conn.execute(
                select(whatsapp_messages)
                .where(whatsapp_messages.c.business_id == biz_id)
                .order_by(whatsapp_messages.c.id.desc())
                .limit(100)
            )
        )


@router.post("/whatsapp/send", status_code=201)
def send_whatsapp_message(
    payload: SendWhatsAppIn, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        conn_row = _one(
            conn.execute(
                select(whatsapp_connections).where(whatsapp_connections.c.business_id == biz_id)
            )
        )
        text = (payload.message_text or "").strip()
        if payload.template_name and not text:
            tpl = _one(
                conn.execute(
                    select(whatsapp_templates).where(
                        whatsapp_templates.c.business_id == biz_id,
                        whatsapp_templates.c.name == payload.template_name,
                    )
                )
            )
            if not tpl:
                raise HTTPException(status_code=404, detail="Template not found")
            if tpl["status"] != "approved":
                raise HTTPException(status_code=409, detail="Template must be approved by a CEO first")
            text = tpl["body"].replace("{{guest_name}}", payload.customer_name or "Guest")
        if not text:
            raise HTTPException(status_code=422, detail="Provide message_text or template_name")
        _dispatch_meta_message(conn_row, payload.customer_phone, text)
        return _one(
            conn.execute(
                insert(whatsapp_messages)
                .values(
                    business_id=biz_id,
                    booking_id=payload.booking_id,
                    customer_phone=payload.customer_phone.strip(),
                    customer_name=(payload.customer_name or "").strip() or None,
                    direction="outbound",
                    message_text=text,
                    template_name=payload.template_name,
                    verification_status="none",
                    created_at=_utcnow(),
                )
                .returning(whatsapp_messages)
            )
        )


@router.post("/whatsapp/messages/{message_id}/verify")
def update_doc_verification(
    message_id: int, payload: VerifyDocIn, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        row = _one(
            conn.execute(
                select(whatsapp_messages).where(
                    whatsapp_messages.c.id == message_id,
                    whatsapp_messages.c.business_id == biz_id,
                )
            )
        )
        if not row:
            raise HTTPException(status_code=404, detail="Message not found")
        updated = _one(
            conn.execute(
                update(whatsapp_messages)
                .where(whatsapp_messages.c.id == message_id)
                .values(verification_status=payload.verification_status)
                .returning(whatsapp_messages)
            )
        )
        _notify_ceos(
            conn,
            biz_id,
            "document_verification",
            f"Document verification for {row.get('customer_name') or row['customer_phone']} is {payload.verification_status.replace('_', ' ')}.",
        )
        return updated


@router.get("/webhooks/whatsapp/{business_id}", response_class=PlainTextResponse)
def verify_whatsapp_webhook(
    business_id: int,
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
) -> PlainTextResponse:
    with get_connection() as conn:
        row = _one(
            conn.execute(
                select(whatsapp_connections).where(whatsapp_connections.c.business_id == business_id)
            )
        )
    if not row or hub_mode != "subscribe" or hub_verify_token != row["verify_token"]:
        raise HTTPException(status_code=403, detail="Webhook verification failed")
    return PlainTextResponse(hub_challenge)


@router.post("/webhooks/whatsapp/{business_id}")
async def receive_whatsapp_webhook(business_id: int, request: Request) -> dict[str, Any]:
    payload = await request.json()
    incoming: list[dict[str, str]] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            val = change.get("value") or {}
            contacts = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in (val.get("contacts") or [])}
            for msg in val.get("messages") or []:
                phone = msg.get("from", "")
                mtype = msg.get("type", "text")
                body = (msg.get("text") or {}).get("body") if mtype == "text" else f"[{mtype} received]"
                incoming.append(
                    {
                        "phone": phone,
                        "name": contacts.get(phone) or "Guest",
                        "text": body or "",
                        "is_doc": mtype in ("image", "document"),
                    }
                )
    if not incoming and payload.get("from"):
        incoming.append(
            {
                "phone": str(payload["from"]),
                "name": str(payload.get("name") or "Guest"),
                "text": str(payload.get("text") or ""),
                "is_doc": bool(payload.get("is_document")),
            }
        )

    processed = 0
    with get_connection() as conn:
        conn_row = _one(
            conn.execute(
                select(whatsapp_connections).where(whatsapp_connections.c.business_id == business_id)
            )
        )
        _seed_default_templates(conn, business_id)
        for item in incoming:
            phone = item["phone"].strip()
            if not phone:
                continue
            cust = _one(
                conn.execute(
                    select(customers).where(
                        customers.c.business_id == business_id,
                        customers.c.phone_number == phone,
                    )
                )
            )
            booking = _one(
                conn.execute(
                    select(bookings)
                    .where(
                        bookings.c.business_id == business_id,
                        bookings.c.primary_guest_phone == phone,
                    )
                    .order_by(bookings.c.id.desc())
                )
            )
            is_doc = item["is_doc"] or any(
                kw in item["text"].lower() for kw in ("aadhaar", "id", "passport", "verify", "document")
            )
            ver_status = "in_progress" if is_doc else "none"
            conn.execute(
                insert(whatsapp_messages).values(
                    business_id=business_id,
                    customer_id=cust["id"] if cust else None,
                    booking_id=booking["id"] if booking else None,
                    customer_phone=phone,
                    customer_name=cust["name"] if cust else item["name"],
                    direction="inbound",
                    message_text=item["text"],
                    verification_status=ver_status,
                    created_at=_utcnow(),
                )
            )
            if is_doc:
                _notify_ceos(
                    conn,
                    business_id,
                    "document_verification",
                    f"Document verification in progress for {cust['name'] if cust else item['name']} ({phone}).",
                )
                tpl = _one(
                    conn.execute(
                        select(whatsapp_templates).where(
                            whatsapp_templates.c.business_id == business_id,
                            whatsapp_templates.c.name == "document_verification_in_progress",
                            whatsapp_templates.c.status == "approved",
                        )
                    )
                )
                if tpl:
                    reply = tpl["body"].replace("{{guest_name}}", cust["name"] if cust else item["name"])
                    _dispatch_meta_message(conn_row, phone, reply)
                    conn.execute(
                        insert(whatsapp_messages).values(
                            business_id=business_id,
                            customer_id=cust["id"] if cust else None,
                            booking_id=booking["id"] if booking else None,
                            customer_phone=phone,
                            customer_name=cust["name"] if cust else item["name"],
                            direction="outbound",
                            message_text=reply,
                            template_name=tpl["name"],
                            verification_status="in_progress",
                            created_at=_utcnow(),
                        )
                    )
            processed += 1
    return {"status": "ok", "processed": processed}
