"""Bookings and Aadhaar OCR extraction."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import delete, insert, select, update

from backend.deps import require_permission
from backend.helpers import (
    _all,
    _audit,
    _get_booking,
    _get_branch,
    _is_ceo,
    _one,
    _require_branch_access,
)
from backend.models import BookingCreate
from backend.ocr import MAX_IMAGE_BYTES, extract_aadhaar_details
from backend.services.hotel import _active_locks_by_room, _booking_view, _room_conflicts
from backend.services.tickets import _clean_ticket, _ticket_gate
from backend.tables import bookings, customers, rooms, stays
from db.database import get_connection

router = APIRouter()


@router.post("/bookings/extract-aadhaar")
async def extract_aadhaar(
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    """Read name and Aadhaar number from an uploaded Aadhaar card image."""
    content = await file.read(MAX_IMAGE_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    if len(content) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image must be 8 MB or smaller")
    content_type = (file.content_type or "").lower()
    filename = (file.filename or "").lower()
    image_ext = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")
    generic_type = not content_type or content_type == "application/octet-stream"
    if not content_type.startswith("image/") and not (
        generic_type and filename.endswith(image_ext)
    ):
        raise HTTPException(
            status_code=400,
            detail="Upload an image of the Aadhaar card (JPG, PNG or WEBP)",
        )
    return extract_aadhaar_details(content)


@router.post("/bookings", status_code=201)
def create_booking(
    request: Request,
    payload: BookingCreate,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    data = payload.model_dump()
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, payload.model_dump(mode="json"), reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        _require_branch_access(user, data["branch_id"])
        if _get_branch(conn, data["branch_id"]) is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        room_ids = data["room_ids"]
        room_rows = _all(
            conn.execute(
                select(rooms)
                .where(rooms.c.id.in_(room_ids))
                .order_by(rooms.c.id)
                .with_for_update()
            )
        )
        if len(room_rows) != len(room_ids):
            raise HTTPException(status_code=404, detail="One or more rooms were not found")
        if any(room["branch_id"] != data["branch_id"] for room in room_rows):
            raise HTTPException(
                status_code=400, detail="All rooms must belong to the selected branch"
            )
        locks = _active_locks_by_room(conn, room_ids)
        if locks:
            number_by_id = {room["id"]: room["room_number"] for room in room_rows}
            numbers = ", ".join(number_by_id[rid] for rid in room_ids if rid in locks)
            raise HTTPException(
                status_code=409,
                detail=f"These rooms are locked: {numbers}",
            )
        conflicts = _room_conflicts(
            conn, room_ids, data["check_in_date"], data["check_out_date"]
        )
        if conflicts:
            number_by_id = {room["id"]: room["room_number"] for room in room_rows}
            numbers = ", ".join(number_by_id[rid] for rid in room_ids if rid in conflicts)
            raise HTTPException(
                status_code=409,
                detail=f"These rooms are not available for the selected dates: {numbers}",
            )

        booking = _one(
            conn.execute(
                insert(bookings)
                .values(
                    code=f"TMP-{uuid4().hex}",
                    branch_id=data["branch_id"],
                    check_in_date=data["check_in_date"],
                    check_out_date=data["check_out_date"],
                    guest_count=len(data["guests"]),
                    notes=data.get("notes"),
                )
                .returning(bookings)
            )
        )
        code = f"BK{booking['id']:05d}"
        booking = _one(
            conn.execute(
                update(bookings)
                .where(bookings.c.id == booking["id"])
                .values(code=code)
                .returning(bookings)
            )
        )

        guest_rows = []
        for index, guest in enumerate(data["guests"], start=1):
            email = guest.get("email")
            row = _one(
                conn.execute(
                    insert(customers)
                    .values(
                        name=guest["name"],
                        booking_id=f"{code}-G{index}",
                        aadhaar_number=guest["aadhaar_number"],
                        phone_number=guest["phone_number"],
                        email=email.strip().lower() if email else None,
                        branch_id=data["branch_id"],
                    )
                    .returning(customers)
                )
            )
            guest_rows.append(row)

        # Every guest gets a stay row. Guests are spread over the rooms in order.
        for index, guest in enumerate(guest_rows):
            room = room_rows[index % len(room_rows)]
            conn.execute(
                insert(stays).values(
                    customer_id=guest["id"],
                    branch_id=data["branch_id"],
                    booking_id=booking["id"],
                    room_id=room["id"],
                    check_in_date=data["check_in_date"],
                    check_out_date=data["check_out_date"],
                    room_type=room["room_type"],
                    room_number=room["room_number"],
                    notes=data.get("notes"),
                )
            )
        _audit(
            conn,
            user,
            "create_booking",
            "booking",
            booking["id"],
            data["branch_id"],
            None,
            {"code": booking["code"], "room_ids": data["room_ids"]},
        )
        return _booking_view(conn, booking)


@router.get("/bookings")
def list_bookings(
    branch_id: int | None = None, user: dict[str, Any] = Depends(require_permission)
) -> list[dict[str, Any]]:
    if branch_id is not None and not _is_ceo(user) and branch_id != user["branch_id"]:
        raise HTTPException(status_code=403, detail="You can only access your own branch")
    with get_connection() as conn:
        query = select(bookings).order_by(bookings.c.id.desc())
        if not _is_ceo(user):
            query = query.where(bookings.c.branch_id == user["branch_id"])
        elif branch_id is not None:
            query = query.where(bookings.c.branch_id == branch_id)
        rows = _all(conn.execute(query))
        return [_booking_view(conn, row) for row in rows]


@router.get("/bookings/{booking_id}")
def get_booking(
    booking_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        booking = _get_booking(conn, booking_id)
        if booking is None:
            raise HTTPException(status_code=404, detail="Booking not found")
        _require_branch_access(user, booking["branch_id"])
        return _booking_view(conn, booking)


@router.delete("/bookings/{booking_id}")
def delete_booking(
    booking_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_permission),
    reason: str | None = None,
) -> Any:
    with get_connection() as conn:
        ticket = _ticket_gate(conn, request, user, {}, reason)
        if ticket is not None:
            return JSONResponse(status_code=202, content=jsonable_encoder(_clean_ticket(ticket)))
        booking = _get_booking(conn, booking_id)
        if booking is None:
            raise HTTPException(status_code=404, detail="Booking not found")
        _require_branch_access(user, booking["branch_id"])
        row = _one(
            conn.execute(
                delete(bookings).where(bookings.c.id == booking_id).returning(bookings.c.id)
            )
        )
    return {"deleted": True, "id": row["id"]}
