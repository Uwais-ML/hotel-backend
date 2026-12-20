"""CEO registration and login for CEOs and employees."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from backend.deps import get_current_user, require_permission
from backend.helpers import _all, _clean, _one, _token_response
from backend.models import CeoLogin, CeoRegister, EmployeeLogin
from backend.security import create_access_token, hash_password, verify_password
from backend.tables import ceos, employees
from db.database import get_connection

router = APIRouter()


@router.post("/ceos/register", status_code=201)
def register_ceo(payload: CeoRegister) -> dict[str, Any]:
    """Create the first CEO. Only works while no CEO exists."""
    try:
        with get_connection() as conn:
            if conn.execute(select(ceos.c.id).limit(1)).first():
                raise HTTPException(
                    status_code=409,
                    detail="A CEO already exists. Log in as CEO to add more.",
                )
            row = _one(
                conn.execute(
                    insert(ceos)
                    .values(name=payload.name, password=hash_password(payload.password))
                    .returning(ceos)
                )
            )
    except IntegrityError:
        raise HTTPException(status_code=409, detail="CEO name already exists")
    return _clean(row)


@router.post("/auth/ceo/login")
def login_ceo(payload: CeoLogin) -> dict[str, Any]:
    with get_connection() as conn:
        row = _one(conn.execute(select(ceos).where(ceos.c.name == payload.name)))
    if row is None or not verify_password(payload.password, row["password"]):
        raise HTTPException(status_code=401, detail="Invalid name or password")
    token = create_access_token(row["id"], user_type="ceo", role="ceo")
    return _token_response(token, "ceo", "ceo", row)


@router.post("/auth/employee/login")
def login_employee(payload: EmployeeLogin) -> dict[str, Any]:
    email = payload.email.strip().lower()
    with get_connection() as conn:
        row = _one(conn.execute(select(employees).where(employees.c.email == email)))
    if row is None or not verify_password(payload.password, row["password"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    token = create_access_token(
        row["id"],
        user_type="employee",
        role=row["role"],
        branch_id=row["branch_id"],
    )
    return _token_response(token, "employee", row["role"], _clean(row))


@router.get("/auth/me")
def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return user


# --- CEO management (CEO only, via permissions) -----------------------------


@router.get("/ceos", dependencies=[Depends(require_permission)])
def list_ceos() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = _all(conn.execute(select(ceos).order_by(ceos.c.id)))
    return [_clean(row) for row in rows]


@router.post("/ceos", status_code=201, dependencies=[Depends(require_permission)])
def create_ceo(payload: CeoRegister) -> dict[str, Any]:
    try:
        with get_connection() as conn:
            row = _one(
                conn.execute(
                    insert(ceos)
                    .values(name=payload.name, password=hash_password(payload.password))
                    .returning(ceos)
                )
            )
    except IntegrityError:
        raise HTTPException(status_code=409, detail="CEO name already exists")
    return _clean(row)
