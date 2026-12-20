"""Customer records and manager reviews."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from backend.deps import require_permission
from backend.helpers import (
    _all,
    _get_branch,
    _get_customer,
    _is_ceo,
    _one,
    _require_branch_access,
)
from backend.models import CustomerCreate, CustomerReview, CustomerUpdate
from backend.services.hotel import _stay_view
from backend.tables import customers, stays
from db.database import get_connection

router = APIRouter()


@router.post("/customers", status_code=201)
def create_customer(
    payload: CustomerCreate, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    data = payload.model_dump()
    branch_id = data["branch_id"]
    if branch_id is None:
        if user.get("branch_id") is None:
            raise HTTPException(status_code=400, detail="branch_id is required")
        branch_id = user["branch_id"]
    _require_branch_access(user, branch_id)
    data["branch_id"] = branch_id
    if data.get("email"):
        data["email"] = data["email"].strip().lower()
    with get_connection() as conn:
        if _get_branch(conn, branch_id) is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        try:
            row = _one(conn.execute(insert(customers).values(**data).returning(customers)))
        except IntegrityError:
            raise HTTPException(status_code=409, detail="Booking ID already exists")
    return row


@router.get("/customers")
def list_customers(
    branch_id: int | None = None,
    review: str | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> list[dict[str, Any]]:
    if branch_id is not None and not _is_ceo(user) and branch_id != user["branch_id"]:
        raise HTTPException(status_code=403, detail="You can only access your own branch")
    with get_connection() as conn:
        query = select(customers).order_by(customers.c.id)
        if not _is_ceo(user):
            query = query.where(customers.c.branch_id == user["branch_id"])
        elif branch_id is not None:
            query = query.where(customers.c.branch_id == branch_id)
        if review is not None:
            query = query.where(customers.c.review == review)
        rows = _all(conn.execute(query))
    return rows


@router.get("/customers/{customer_id}")
def get_customer(
    customer_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        row = _get_customer(conn, customer_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Customer not found")
        _require_branch_access(user, row["branch_id"])
        stay_rows = _all(
            conn.execute(
                select(stays)
                .where(stays.c.customer_id == customer_id)
                .order_by(stays.c.check_in_date.desc(), stays.c.id.desc())
            )
        )
    data = dict(row)
    data["stays"] = [_stay_view(stay) for stay in stay_rows]
    return data


@router.patch("/customers/{customer_id}")
def update_customer(
    customer_id: int,
    payload: CustomerUpdate,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    values = payload.model_dump(exclude_unset=True)
    with get_connection() as conn:
        current = _get_customer(conn, customer_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Customer not found")
        _require_branch_access(user, current["branch_id"])
        if "branch_id" in values:
            if values["branch_id"] is None:
                values.pop("branch_id")
            else:
                if not _is_ceo(user) and values["branch_id"] != user["branch_id"]:
                    raise HTTPException(
                        status_code=403,
                        detail="You can only keep customers in your own branch",
                    )
                if _get_branch(conn, values["branch_id"]) is None:
                    raise HTTPException(status_code=404, detail="Branch not found")
        for key in ("name", "booking_id", "aadhaar_number", "phone_number"):
            if key in values and values[key] is None:
                values.pop(key)
        if "email" in values and values["email"] is not None:
            values["email"] = values["email"].strip().lower()
        if not values:
            return current
        try:
            row = _one(
                conn.execute(
                    update(customers)
                    .where(customers.c.id == customer_id)
                    .values(**values)
                    .returning(customers)
                )
            )
        except IntegrityError:
            raise HTTPException(status_code=409, detail="Booking ID already exists")
    return row


@router.patch("/customers/{customer_id}/review")
def review_customer(
    customer_id: int,
    payload: CustomerReview,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    """Manager feedback after checkout. Until then the review stays 'neutral'."""
    review_text = payload.review.strip()
    if not review_text:
        raise HTTPException(status_code=422, detail="review cannot be empty")
    with get_connection() as conn:
        current = _get_customer(conn, customer_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Customer not found")
        _require_branch_access(user, current["branch_id"])
        checked_out = conn.execute(
            select(stays.c.id)
            .where(
                stays.c.customer_id == customer_id,
                or_(
                    stays.c.check_out_at.is_not(None),
                    and_(
                        stays.c.check_in_at.is_(None),
                        stays.c.check_out_date <= date.today(),
                    ),
                ),
            )
            .limit(1)
        ).first()
        if checked_out is None:
            raise HTTPException(
                status_code=400,
                detail="Feedback can be given only after the customer checks out",
            )
        row = _one(
            conn.execute(
                update(customers)
                .where(customers.c.id == customer_id)
                .values(review=review_text, reviewed_at=func.now())
                .returning(customers)
            )
        )
    return row


@router.delete("/customers/{customer_id}")
def delete_customer(
    customer_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    with get_connection() as conn:
        current = _get_customer(conn, customer_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Customer not found")
        _require_branch_access(user, current["branch_id"])
        row = _one(
            conn.execute(
                delete(customers)
                .where(customers.c.id == customer_id)
                .returning(customers.c.id)
            )
        )
    return {"deleted": True, "id": row["id"]}
