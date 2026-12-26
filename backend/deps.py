"""Login token checks and endpoint permission checks."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.helpers import _get_ceo, _get_employee, _one, _unauthorized
from backend.security import decode_access_token
from backend.tables import businesses
from sqlalchemy import select
from db.database import (
    always_allowed_endpoint,
    endpoint_matches,
    get_connection,
    is_public_endpoint,
)

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict[str, Any]:
    if credentials is None:
        raise _unauthorized("Not authenticated")
    payload = decode_access_token(credentials.credentials)
    if payload is None:
        raise _unauthorized()

    try:
        user_id = int(payload.get("sub"))
    except (TypeError, ValueError):
        raise _unauthorized()

    user_type = payload.get("user_type")
    token_business_id = payload.get("business_id")
    if not isinstance(token_business_id, int):
        raise _unauthorized("Token is missing business context")

    with get_connection() as conn:
        if user_type == "ceo":
            row = _get_ceo(conn, user_id)
            if row is None:
                raise _unauthorized()
            biz_id = row.get("business_id")
            if biz_id is None or biz_id != token_business_id:
                raise _unauthorized("Business mismatch")
            biz = _one(conn.execute(select(businesses).where(businesses.c.id == biz_id)))
            if biz is None:
                raise _unauthorized("Business not found")
            return {
                "id": row["id"],
                "name": row["name"],
                "role": "ceo",
                "user_type": "ceo",
                "branch_id": None,
                "business_id": biz_id,
                "business_name": biz["name"],
                "permissions": ["*"],
            }
        if user_type == "employee":
            row = _get_employee(conn, user_id)
            if row is None:
                raise _unauthorized()
            biz_id = row.get("business_id")
            if biz_id is None or biz_id != token_business_id:
                raise _unauthorized("Business mismatch")
            biz = _one(conn.execute(select(businesses).where(businesses.c.id == biz_id)))
            if biz is None:
                raise _unauthorized("Business not found")
            # Access comes only from the endpoints the CEO gave this employee.
            # The role is a free name and gives no access by itself.
            perms = row["permissions"] if isinstance(row["permissions"], list) else []
            return {
                "id": row["id"],
                "name": row["name"],
                "email": row["email"],
                "role": row["role"],
                "user_type": "employee",
                "branch_id": row["branch_id"],
                "business_id": biz_id,
                "business_name": biz["name"],
                "manager_id": row["manager_id"],
                "permissions": perms,
            }
    raise _unauthorized()


def require_permission(
    request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    """Allow the request only if the user's endpoint list covers this endpoint."""
    route = request.scope.get("route")
    template = getattr(route, "path", request.url.path)

    if user["user_type"] == "ceo":
        return user
    if is_public_endpoint(request.method, template):
        return user
    if always_allowed_endpoint(request.method, template):
        return user
    # The streaming chat endpoint shares the same access as the regular chat endpoint,
    # so employees who were given POST /ai/chat before streaming was added still work.
    if request.method == "POST" and template == "/ai/chat/stream" and endpoint_matches(
        user["permissions"], "POST", "/ai/chat"
    ):
        return user
    if not endpoint_matches(user["permissions"], request.method, template):
        raise HTTPException(
            status_code=403,
            detail=f"You do not have access to {request.method} {template}",
        )
    return user
