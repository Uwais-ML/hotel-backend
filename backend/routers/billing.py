"""GST Billing, Invoices, and Razorpay-style Payment Links (tenant-scoped)."""

from __future__ import annotations

import csv
import io
import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import insert, select, update

from backend.deps import require_permission
from backend.helpers import (
    _all,
    _one,
    _require_branch_access,
    _require_business_id,
    _utcnow,
)
from backend.tables import (
    billing_settings,
    bookings,
    branches,
    businesses,
    ceos,
    customers,
    employees,
    invoices,
    notifications,
    payment_links,
    resources,
    rooms,
    stays,
    whatsapp_messages,
)
from db.database import get_connection

router = APIRouter()


class BillingSettingsIn(BaseModel):
    legal_name: str = Field(min_length=1, max_length=160)
    gstin: str | None = Field(default=None, max_length=20)
    state_code: str = Field(default="27", min_length=1, max_length=10)
    invoice_prefix: str = Field(default="INV-", min_length=1, max_length=20)
    gst_rate: float = Field(default=12.0, ge=0, le=28)


class InvoiceCreateIn(BaseModel):
    booking_id: int
    interstate: bool = False
    payment_status: str = Field(default="unpaid", pattern="^(unpaid|paid)$")
    room_rate_override: float | None = Field(default=None, gt=0)
    extra_charges: float = Field(default=0.0, ge=0)


class PaymentLinkCreateIn(BaseModel):
    booking_id: int
    amount: float | None = Field(default=None, gt=0)
    room_rate_override: float | None = Field(default=None, gt=0)
    extra_charges: float = Field(default=0.0, ge=0)


def _booking_breakdown(
    conn,
    booking: dict[str, Any],
    *,
    room_rate_override: float | None = None,
    extra_charges: float = 0.0,
) -> dict[str, Any]:
    stay_rows = _all(
        conn.execute(
            select(stays).where(
                stays.c.booking_id == booking["id"],
                stays.c.business_id == booking["business_id"],
            )
        )
    )
    nights = max(1, (booking["check_out_date"] - booking["check_in_date"]).days)
    room_items: list[dict[str, Any]] = []
    subtotal = 0.0
    for st in stay_rows:
        room = _one(conn.execute(select(rooms).where(rooms.c.id == st["room_id"])))
        rate = float(room_rate_override) if room_rate_override is not None else (float(room["rate"]) if room and room.get("rate") else 2500.0)
        subtotal += rate * nights
        room_items.append({
            "room_id": st["room_id"],
            "room_number": room["room_number"] if room else str(st["room_id"]),
            "rate": round(rate, 2),
        })
    if not room_items:
        rate = float(room_rate_override) if room_rate_override is not None else 2500.0
        subtotal = rate * nights
    subtotal = round(subtotal + float(extra_charges or 0.0), 2)
    return {
        "nights": nights,
        "rooms": room_items,
        "extra_charges": round(float(extra_charges or 0.0), 2),
        "subtotal": subtotal,
        "guest_name": booking.get("primary_guest_name") or "Guest",
        "guest_phone": booking.get("primary_guest_phone") or "",
    }


def _booking_subtotal(conn, booking: dict[str, Any]) -> tuple[float, str, str]:
    info = _booking_breakdown(conn, booking)
    return info["subtotal"], info["guest_name"], info["guest_phone"]


def _get_or_init_settings(conn, biz_id: int) -> dict[str, Any]:
    row = _one(
        conn.execute(select(billing_settings).where(billing_settings.c.business_id == biz_id))
    )
    if row:
        return row
    biz = _one(conn.execute(select(businesses).where(businesses.c.id == biz_id)))
    legal = biz["name"] if biz else f"Hotel #{biz_id}"
    return _one(
        conn.execute(
            insert(billing_settings)
            .values(
                business_id=biz_id,
                legal_name=legal,
                state_code="27",
                invoice_prefix="INV-",
                next_invoice_number=1,
                gst_rate=12.0,
                updated_at=_utcnow(),
            )
            .returning(billing_settings)
        )
    )


def _issue_invoice_for_booking(
    conn,
    biz_id: int,
    booking: dict[str, Any],
    *,
    interstate: bool = False,
    payment_status: str = "unpaid",
    room_rate_override: float | None = None,
    extra_charges: float = 0.0,
) -> dict[str, Any]:
    existing = _one(
        conn.execute(
            select(invoices).where(
                invoices.c.business_id == biz_id,
                invoices.c.booking_id == booking["id"],
            )
        )
    )
    if existing:
        if payment_status == "paid" and existing["payment_status"] != "paid":
            existing = _one(
                conn.execute(
                    update(invoices)
                    .where(invoices.c.id == existing["id"])
                    .values(payment_status="paid")
                    .returning(invoices)
                )
            )
        return existing

    settings = _get_or_init_settings(conn, biz_id)
    info = _booking_breakdown(
        conn,
        booking,
        room_rate_override=room_rate_override,
        extra_charges=extra_charges,
    )
    subtotal = info["subtotal"]
    guest_name = info["guest_name"]
    guest_phone = info["guest_phone"]
    gst_rate = float(settings.get("gst_rate") or 12.0)
    tax = round(subtotal * (gst_rate / 100.0), 2)
    cgst = 0.0 if interstate else round(tax / 2.0, 2)
    sgst = 0.0 if interstate else round(tax - cgst, 2)
    igst = tax if interstate else 0.0
    total = round(subtotal + cgst + sgst + igst, 2)
    num = int(settings["next_invoice_number"])
    inv_no = f"{settings['invoice_prefix']}{num:04d}"

    conn.execute(
        update(billing_settings)
        .where(billing_settings.c.id == settings["id"])
        .values(next_invoice_number=num + 1, updated_at=_utcnow())
    )
    return _one(
        conn.execute(
            insert(invoices)
            .values(
                business_id=biz_id,
                branch_id=booking["branch_id"],
                booking_id=booking["id"],
                invoice_number=inv_no,
                customer_name=guest_name,
                customer_phone=guest_phone,
                sac_code="996311",
                subtotal=subtotal,
                cgst_amount=cgst,
                sgst_amount=sgst,
                igst_amount=igst,
                total_amount=total,
                payment_status=payment_status,
                issued_at=_utcnow(),
            )
            .returning(invoices)
        )
    )


@router.get("/billing/settings")
def get_billing_settings(user: dict[str, Any] = Depends(require_permission)) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        return _get_or_init_settings(conn, biz_id)


@router.post("/billing/settings")
def save_billing_settings(
    payload: BillingSettingsIn, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        existing = _one(
            conn.execute(select(billing_settings).where(billing_settings.c.business_id == biz_id))
        )
        now = _utcnow()
        if existing:
            return _one(
                conn.execute(
                    update(billing_settings)
                    .where(billing_settings.c.id == existing["id"])
                    .values(
                        legal_name=payload.legal_name.strip(),
                        gstin=(payload.gstin or "").strip() or None,
                        state_code=payload.state_code.strip(),
                        invoice_prefix=payload.invoice_prefix.strip(),
                        gst_rate=payload.gst_rate,
                        updated_at=now,
                    )
                    .returning(billing_settings)
                )
            )
        return _one(
            conn.execute(
                insert(billing_settings)
                .values(
                    business_id=biz_id,
                    legal_name=payload.legal_name.strip(),
                    gstin=(payload.gstin or "").strip() or None,
                    state_code=payload.state_code.strip(),
                    invoice_prefix=payload.invoice_prefix.strip(),
                    next_invoice_number=1,
                    gst_rate=payload.gst_rate,
                    updated_at=now,
                )
                .returning(billing_settings)
            )
        )


@router.get("/billing/invoices")
def list_invoices(user: dict[str, Any] = Depends(require_permission)) -> list[dict[str, Any]]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        query = (
            select(invoices)
            .where(invoices.c.business_id == biz_id)
            .order_by(invoices.c.id.desc())
        )
        if user.get("user_type") != "ceo":
            query = query.where(invoices.c.branch_id == user["branch_id"])
        return _all(conn.execute(query))


@router.post("/billing/invoices", status_code=201)
def create_invoice(
    payload: InvoiceCreateIn, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        booking = _one(
            conn.execute(
                select(bookings).where(
                    bookings.c.id == payload.booking_id,
                    bookings.c.business_id == biz_id,
                )
            )
        )
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found")
        _require_branch_access(user, booking["branch_id"])
        return _issue_invoice_for_booking(
            conn,
            biz_id,
            booking,
            interstate=payload.interstate,
            payment_status=payload.payment_status,
            room_rate_override=payload.room_rate_override,
            extra_charges=payload.extra_charges,
        )


@router.get("/billing/bookings/{booking_id}/preview")
def preview_booking_billing(
    booking_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        booking = _one(
            conn.execute(
                select(bookings).where(
                    bookings.c.id == booking_id,
                    bookings.c.business_id == biz_id,
                )
            )
        )
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found")
        _require_branch_access(user, booking["branch_id"])
        settings = _get_or_init_settings(conn, biz_id)
        info = _booking_breakdown(conn, booking)
        gst_rate = float(settings.get("gst_rate") or 12.0)
        tax = round(info["subtotal"] * (gst_rate / 100.0), 2)
        return {
            "booking_id": booking["id"],
            "code": booking["code"],
            "branch_id": booking["branch_id"],
            "gst_rate": gst_rate,
            "tax_amount": tax,
            "total_amount": round(info["subtotal"] + tax, 2),
            **info,
        }


@router.get("/payment-links")
def list_payment_links(user: dict[str, Any] = Depends(require_permission)) -> list[dict[str, Any]]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        query = (
            select(payment_links)
            .where(payment_links.c.business_id == biz_id)
            .order_by(payment_links.c.id.desc())
        )
        if user.get("user_type") != "ceo":
            query = query.where(payment_links.c.branch_id == user["branch_id"])
        return _all(conn.execute(query))


@router.post("/payment-links", status_code=201)
def create_payment_link(
    payload: PaymentLinkCreateIn,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        booking = _one(
            conn.execute(
                select(bookings).where(
                    bookings.c.id == payload.booking_id,
                    bookings.c.business_id == biz_id,
                )
            )
        )
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found")
        _require_branch_access(user, booking["branch_id"])
        info = _booking_breakdown(
            conn,
            booking,
            room_rate_override=payload.room_rate_override,
            extra_charges=payload.extra_charges,
        )
        subtotal, guest_name, guest_phone = info["subtotal"], info["guest_name"], info["guest_phone"]
        settings = _get_or_init_settings(conn, biz_id)
        gst_rate = float(settings.get("gst_rate") or 12.0)
        amount = payload.amount or round(subtotal * (1.0 + gst_rate / 100.0), 2)
        token = secrets.token_urlsafe(12)
        row = _one(
            conn.execute(
                insert(payment_links)
                .values(
                    business_id=biz_id,
                    branch_id=booking["branch_id"],
                    booking_id=booking["id"],
                    token=token,
                    customer_name=guest_name,
                    customer_phone=guest_phone or "0000000000",
                    amount=amount,
                    status="created",
                    created_at=_utcnow(),
                )
                .returning(payment_links)
            )
        )
        base_url = str(request.base_url).rstrip("/")
        row["checkout_url"] = f"{base_url}/pay/{token}"
        return row


@router.get("/pay/{token}", response_class=HTMLResponse)
def payment_checkout_page(token: str) -> HTMLResponse:
    with get_connection() as conn:
        link = _one(conn.execute(select(payment_links).where(payment_links.c.token == token)))
        if not link:
            return HTMLResponse("<h1>Payment link not found</h1>", status_code=404)
        biz = _one(conn.execute(select(businesses).where(businesses.c.id == link["business_id"])))
        booking = _one(conn.execute(select(bookings).where(bookings.c.id == link["booking_id"])))
    hotel_name = biz["name"] if biz else "Hotel"
    code = booking["code"] if booking else f"BK-{link['booking_id']}"
    paid = link["status"] == "paid"
    btn_html = (
        '<div class="paid-badge">Payment Received &middot; Booking Confirmed</div>'
        if paid
        else '<button id="pay-btn" onclick="completePayment()">Pay Now with Razorpay</button>'
    )
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{hotel_name} &middot; Payment</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f7f5f0;color:#1b241f;margin:0;padding:24px;display:grid;place-items:center;min-height:100vh}}
.card{{background:#fff;border:1px solid #d9dfd9;border-radius:8px;max-width:420px;width:100%;padding:24px;box-shadow:0 8px 24px rgba(0,0,0,.06)}}
.brand{{font-size:13px;font-weight:600;color:#184e3b;text-transform:uppercase;letter-spacing:.06em}}
h1{{margin:8px 0 4px;font-size:24px}}
.meta{{color:#5a655e;font-size:14px;margin-bottom:18px}}
.row{{display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid #eef1ee;font-size:14px}}
.total{{font-weight:700;font-size:18px;border-bottom:none;padding-top:12px}}
button{{margin-top:18px;width:100%;padding:12px;border:none;border-radius:6px;background:#184e3b;color:#fff;font-size:15px;font-weight:600;cursor:pointer}}
.paid-badge{{margin-top:18px;padding:12px;border-radius:6px;background:#e6f4ea;color:#137333;font-weight:600;text-align:center}}
</style></head><body>
<div class="card">
<div class="brand">{hotel_name} &middot; Secure Checkout</div>
<h1>&#8377;{link['amount']:.2f}</h1>
<div class="meta">Booking {code} &middot; {link['customer_name']}</div>
<div class="row"><span>Guest</span><span>{link['customer_name']}</span></div>
<div class="row"><span>Phone</span><span>{link['customer_phone']}</span></div>
<div class="row total"><span>Total (incl. GST)</span><span>&#8377;{link['amount']:.2f}</span></div>
{btn_html}
<div id="status"></div>
</div>
<script>
async function completePayment(){{
  const btn=document.getElementById('pay-btn');
  btn.disabled=true;btn.textContent='Processing...';
  const r=await fetch('/pay/{token}/complete',{{method:'POST'}});
  if(r.ok){{location.reload();}}else{{btn.disabled=false;btn.textContent='Pay Now with Razorpay';}}
}}
</script></body></html>"""
    return HTMLResponse(html)


@router.post("/pay/{token}/complete")
def complete_payment(token: str) -> dict[str, Any]:
    with get_connection() as conn:
        link = _one(conn.execute(select(payment_links).where(payment_links.c.token == token)))
        if not link:
            raise HTTPException(status_code=404, detail="Payment link not found")
        now = _utcnow()
        if link["status"] != "paid":
            link = _one(
                conn.execute(
                    update(payment_links)
                    .where(payment_links.c.id == link["id"])
                    .values(status="paid", paid_at=now)
                    .returning(payment_links)
                )
            )
        booking = _one(conn.execute(select(bookings).where(bookings.c.id == link["booking_id"])))
        inv = _issue_invoice_for_booking(conn, link["business_id"], booking, payment_status="paid")
        code = booking["code"] if booking else f"BK-{link['booking_id']}"
        msg = (
            f"Payment of INR {link['amount']:.2f} received. "
            f"Booking {code} confirmed ({booking['check_in_date']} to {booking['check_out_date']}). "
            f"GST Invoice {inv['invoice_number']} issued."
        )
        conn.execute(
            insert(whatsapp_messages).values(
                business_id=link["business_id"],
                booking_id=link["booking_id"],
                customer_phone=link["customer_phone"],
                customer_name=link["customer_name"],
                direction="outbound",
                message_text=msg,
                template_name="booking_confirmation",
                verification_status="none",
                created_at=now,
            )
        )
        for ceo_row in _all(conn.execute(select(ceos).where(ceos.c.business_id == link["business_id"]))):
            conn.execute(
                insert(notifications).values(
                    business_id=link["business_id"],
                    user_type="ceo",
                    user_id=ceo_row["id"],
                    kind="payment_received",
                    message=f"Payment received from {link['customer_name']} ({link['customer_phone']}) for {code} - INR {link['amount']:.2f}.",
                )
            )
        return {"status": "paid", "payment_link": link, "invoice": inv}


def _mask_aadhaar(value: Any) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return ("•••• •••• " + digits[-4:]) if len(digits) >= 4 else "••••"


@router.get("/exports/csv")
def export_csv(
    branch_id: int | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> Response:
    """Export all branches (CEO) or one branch (Manager/Staff) as a CSV file."""
    biz_id = _require_business_id(user)
    is_ceo_user = user.get("user_type") == "ceo"
    target_branch_id = branch_id if is_ceo_user else user.get("branch_id")
    if not is_ceo_user and branch_id is not None and branch_id != user.get("branch_id"):
        raise HTTPException(status_code=403, detail="You can only export your own branch")

    with get_connection() as conn:
        if target_branch_id is not None:
            br = _one(
                conn.execute(
                    select(branches).where(
                        branches.c.id == target_branch_id,
                        branches.c.business_id == biz_id,
                    )
                )
            )
            if not br:
                raise HTTPException(status_code=404, detail="Branch not found")

        def scoped(tbl):
            q = select(tbl).where(tbl.c.business_id == biz_id)
            if target_branch_id is not None and "branch_id" in tbl.c:
                q = q.where(tbl.c.branch_id == target_branch_id)
            return _all(conn.execute(q.order_by(tbl.c.id)))

        br_q = select(branches).where(branches.c.business_id == biz_id)
        if target_branch_id is not None:
            br_q = br_q.where(branches.c.id == target_branch_id)
        branch_rows = _all(conn.execute(br_q.order_by(branches.c.id)))
        branch_names = {b["id"]: b["location"] for b in branch_rows}

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Section", "Branch", "ID", "Name / Reference", "Status / Role", "Amount / Qty", "Details"])

        for b in branch_rows:
            writer.writerow(["Branch", b["location"], b["id"], b["location"], "Active", "", b.get("timezone") or "UTC"])
        for r in scoped(rooms):
            writer.writerow(["Room", branch_names.get(r["branch_id"], r["branch_id"]), r["id"], f"Room {r['room_number']}", r.get("room_type", "normal"), r.get("rate") or "", f"Cap {r.get('capacity', 1)}"])
        for bk in scoped(bookings):
            writer.writerow(["Booking", branch_names.get(bk["branch_id"], bk["branch_id"]), bk["id"], bk["code"], bk.get("primary_guest_name") or "", "", f"{bk['check_in_date']} to {bk['check_out_date']}"])
        for st in scoped(stays):
            writer.writerow(["Stay", branch_names.get(st["branch_id"], st["branch_id"]), st["id"], f"Room {st['room_id']}", st["status"], "", f"{st['check_in_date']} to {st['check_out_date']}"])
        for c in scoped(customers):
            writer.writerow(["Customer", branch_names.get(c["branch_id"], c["branch_id"]), c["id"], c["name"], c.get("booking_id") or "", "", f"{c.get('phone_number') or ''} | Aadhaar {_mask_aadhaar(c.get('aadhaar_number'))}"])
        for inv in scoped(invoices):
            writer.writerow(["GST Invoice", branch_names.get(inv["branch_id"], inv["branch_id"]), inv["id"], inv["invoice_number"], inv["payment_status"], inv["total_amount"], f"{inv['customer_name']} (SAC {inv['sac_code']})"])
        for pl in scoped(payment_links):
            writer.writerow(["Payment Link", branch_names.get(pl["branch_id"], pl["branch_id"]), pl["id"], pl["customer_name"], pl["status"], pl["amount"], pl["customer_phone"]])
        for res in scoped(resources):
            writer.writerow(["Resource", branch_names.get(res["branch_id"], res["branch_id"]), res["id"], res["name"], res.get("category") or "", res.get("quantity") or 0, res.get("unit") or ""])
        for emp in scoped(employees):
            writer.writerow(["Staff", branch_names.get(emp["branch_id"], emp["branch_id"]), emp["id"], emp["name"], emp["role"], emp.get("salary") or "", emp["email"]])

    suffix = f"branch-{target_branch_id}" if target_branch_id is not None else "all-branches"
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="hotel-export-{suffix}.csv"'},
    )
