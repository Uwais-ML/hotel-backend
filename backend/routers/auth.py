"""Public business registration, logins, and CEO management (tenant-scoped)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from backend.deps import get_current_user, require_permission
from backend.helpers import (
    _all,
    _clean,
    _one,
    _require_business_id,
    _token_response,
)
from backend.models import CeoLogin, CeoRegister, EmployeeLogin
from backend.rate_limit import limit_ceo_login, limit_employee_login, limit_register
from backend.security import create_access_token, hash_password, verify_password
from backend.tables import businesses, ceos, employees
from db.database import get_connection

router = APIRouter()


@router.post("/ceos/register", status_code=201, dependencies=[Depends(limit_register)])
def register_ceo(payload: CeoRegister) -> dict[str, Any]:
    """Register a new business and its first CEO account."""
    biz_name = (payload.business_name or f"{payload.name}'s Business").strip()
    try:
        with get_connection() as conn:
            biz = _one(
                conn.execute(
                    insert(businesses)
                    .values(name=biz_name)
                    .returning(businesses)
                )
            )
            row = _one(
                conn.execute(
                    insert(ceos)
                    .values(
                        name=payload.name,
                        password=hash_password(payload.password),
                        business_id=biz["id"],
                    )
                    .returning(ceos)
                )
            )
    except IntegrityError as exc:
        err_text = str(getattr(exc, "orig", exc))
        if "ceos_name_key" in err_text or "ceos.name" in err_text or "UNIQUE constraint failed: ceos.name" in err_text:
            raise HTTPException(status_code=409, detail="CEO name already exists")
        raise HTTPException(status_code=500, detail="Registration failed due to a database constraint")
    out = _clean(row)
    out["business_id"] = biz["id"]
    out["business_name"] = biz["name"]
    return out


@router.post("/auth/ceo/login", dependencies=[Depends(limit_ceo_login)])
def login_ceo(payload: CeoLogin) -> dict[str, Any]:
    with get_connection() as conn:
        row = _one(conn.execute(select(ceos).where(ceos.c.name == payload.name)))
        if row is None or not verify_password(payload.password, row["password"]):
            raise HTTPException(status_code=401, detail="Invalid name or password")
        biz_id = row.get("business_id")
        if biz_id is None:
            raise HTTPException(status_code=403, detail="Account is not linked to a business")
        biz = _one(conn.execute(select(businesses).where(businesses.c.id == biz_id)))
        if biz is None:
            raise HTTPException(status_code=403, detail="Account business not found")
    token = create_access_token(
        row["id"],
        user_type="ceo",
        role="ceo",
        business_id=biz_id,
    )
    resp = _token_response(token, "ceo", "ceo", row)
    resp["business_id"] = biz_id
    resp["business_name"] = biz["name"]
    return resp


@router.post("/auth/employee/login", dependencies=[Depends(limit_employee_login)])
def login_employee(payload: EmployeeLogin) -> dict[str, Any]:
    email = payload.email.strip().lower()
    with get_connection() as conn:
        row = _one(conn.execute(select(employees).where(employees.c.email == email)))
        if row is None or not verify_password(payload.password, row["password"]):
            raise HTTPException(status_code=401, detail="Invalid email or password")
        biz_id = row.get("business_id")
        if biz_id is None:
            raise HTTPException(status_code=403, detail="Account is not linked to a business")
        biz = _one(conn.execute(select(businesses).where(businesses.c.id == biz_id)))
        if biz is None:
            raise HTTPException(status_code=403, detail="Account business not found")
    token = create_access_token(
        row["id"],
        user_type="employee",
        role=row["role"],
        branch_id=row["branch_id"],
        business_id=biz_id,
    )
    response = _token_response(token, "employee", row["role"], _clean(row))
    response["permissions"] = list(row["permissions"] or [])
    response["business_id"] = biz_id
    response["business_name"] = biz["name"]
    return response


@router.get("/permission-options")
def permission_options(
    request: Request, user: dict[str, Any] = Depends(require_permission)
) -> list[dict[str, str]]:
    """All API endpoints a CEO can tick for an employee."""
    skip = {
        ("GET", "/auth/me"),
        ("GET", "/permission-options"),
        ("GET", "/health"),
        ("POST", "/ceos/register"),
        ("POST", "/auth/ceo/login"),
        ("POST", "/auth/employee/login"),
    }
    options: list[dict[str, str]] = []
    # The OpenAPI paths list holds every API endpoint with its path values.
    for path, operations in request.app.openapi().get("paths", {}).items():
        if path.startswith(("/ui", "/docs", "/redoc", "/openapi")):
            continue
        for method in operations:
            method = method.upper()
            if method not in ("GET", "POST", "PATCH", "PUT", "DELETE"):
                continue
            if (method, path) in skip:
                continue
            options.append({"method": method, "path": path, "label": f"{method} {path}"})
    options.sort(key=lambda item: (item["path"], item["method"]))
    return options


@router.get("/auth/me")
def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return user


# --- CEO management (CEO only, scoped to caller's business) -----------------


@router.get("/ceos")
def list_ceos(user: dict[str, Any] = Depends(require_permission)) -> list[dict[str, Any]]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        rows = _all(
            conn.execute(
                select(ceos)
                .where(ceos.c.business_id == biz_id)
                .order_by(ceos.c.id)
            )
        )
    return [_clean(row) for row in rows]


@router.post("/ceos", status_code=201)
def create_ceo(
    payload: CeoRegister, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    try:
        with get_connection() as conn:
            row = _one(
                conn.execute(
                    insert(ceos)
                    .values(
                        name=payload.name,
                        password=hash_password(payload.password),
                        business_id=biz_id,
                    )
                    .returning(ceos)
                )
            )
    except IntegrityError as exc:
        err_text = str(getattr(exc, "orig", exc))
        if "ceos_name_key" in err_text or "ceos.name" in err_text or "UNIQUE constraint failed: ceos.name" in err_text:
            raise HTTPException(status_code=409, detail="CEO name already exists")
        raise HTTPException(status_code=500, detail="Registration failed due to a database constraint")
    return _clean(row)
