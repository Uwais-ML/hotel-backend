"""Per-business AI token metering (2M free on INR 2,000 plan, INR 100 per 1M overage) & OpenRouter client."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

BASE_PLAN_PRICE_INR = 2000.0
FREE_TOKENS_INCLUDED = 2_000_000
OVERAGE_INR_PER_MILLION = 100.0
DEFAULT_OPENROUTER_MODEL = "openai/gpt-oss-20b"


@dataclass(slots=True)
class BusinessUsage:
    business_id: int
    tokens_used: int = 0

    @property
    def free_remaining(self) -> int:
        return max(0, FREE_TOKENS_INCLUDED - self.tokens_used)

    @property
    def overage_tokens(self) -> int:
        return max(0, self.tokens_used - FREE_TOKENS_INCLUDED)

    @property
    def overage_charge_inr(self) -> float:
        return round((self.overage_tokens / 1_000_000.0) * OVERAGE_INR_PER_MILLION, 2)

    @property
    def total_bill_inr(self) -> float:
        return round(BASE_PLAN_PRICE_INR + self.overage_charge_inr, 2)


@dataclass
class TokenMeter:
    usage_by_business: dict[int, BusinessUsage] = field(default_factory=dict)

    @staticmethod
    def estimate_tokens(text: str) -> int:
        return max(1, (len(text or "") + 3) // 4)

    def _load_db(self, business_id: int) -> int | None:
        try:
            from sqlalchemy import select
            from backend.tables import ai_usage
            from db.database import get_connection

            with get_connection() as conn:
                row = conn.execute(
                    select(ai_usage.c.tokens_used).where(ai_usage.c.business_id == business_id)
                ).mappings().first()
                return int(row["tokens_used"]) if row else 0
        except Exception:
            return None

    def _save_db(self, business_id: int, tokens_used: int) -> None:
        try:
            from sqlalchemy import insert, select, update
            from backend.helpers import _utcnow
            from backend.tables import ai_usage
            from db.database import get_connection

            with get_connection() as conn:
                row = conn.execute(
                    select(ai_usage.c.id).where(ai_usage.c.business_id == business_id)
                ).first()
                if row:
                    conn.execute(
                        update(ai_usage)
                        .where(ai_usage.c.business_id == business_id)
                        .values(tokens_used=tokens_used, updated_at=_utcnow())
                    )
                else:
                    conn.execute(
                        insert(ai_usage).values(
                            business_id=business_id,
                            tokens_used=tokens_used,
                            updated_at=_utcnow(),
                        )
                    )
        except Exception:
            pass

    def record(self, business_id: int, tokens: int) -> BusinessUsage:
        db_val = self._load_db(business_id)
        rec = self.usage_by_business.setdefault(business_id, BusinessUsage(business_id=business_id))
        if db_val is not None:
            rec.tokens_used = max(rec.tokens_used, db_val)
        rec.tokens_used += max(0, int(tokens))
        self._save_db(business_id, rec.tokens_used)
        return rec

    def summary(self, business_id: int) -> dict[str, Any]:
        db_val = self._load_db(business_id)
        rec = self.usage_by_business.setdefault(business_id, BusinessUsage(business_id=business_id))
        if db_val is not None:
            rec.tokens_used = max(rec.tokens_used, db_val)
        return {
            "business_id": business_id,
            "base_plan_inr": BASE_PLAN_PRICE_INR,
            "free_tokens_included": FREE_TOKENS_INCLUDED,
            "tokens_used": rec.tokens_used,
            "free_remaining": rec.free_remaining,
            "overage_tokens": rec.overage_tokens,
            "overage_rate_inr_per_1m": OVERAGE_INR_PER_MILLION,
            "overage_charge_inr": rec.overage_charge_inr,
            "total_bill_inr": rec.total_bill_inr,
        }


async def openrouter_stream(
    system_prompt: str,
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
) -> AsyncIterator[str]:
    """Stream tokens from OpenRouter (defaulting to openai/gpt-oss-20b)."""
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY is not configured")

    chosen_model = model or os.getenv("OPENROUTER_MODEL", DEFAULT_OPENROUTER_MODEL)
    # The agent keeps internal tool roles; OpenAI-style chat APIs only accept
    # user/assistant/system roles, so present tool results as user context.
    chat_messages: list[dict[str, str]] = []
    for message in messages:
        role = message.get("role", "user")
        content = message.get("content", "")
        if role in ("tool", "tool_parent"):
            tool_name = message.get("tool_name") or "tool"
            chat_messages.append(
                {
                    "role": "user",
                    "content": f"[Result of {tool_name}]\n{content}\nUse this result to answer the user or call another tool.",
                }
            )
        else:
            chat_messages.append({"role": role, "content": content})
    payload = {
        "model": chosen_model,
        "stream": True,
        "temperature": 0.0,
        "messages": [{"role": "system", "content": system_prompt}, *chat_messages],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        async with client.stream(
            "POST", "https://openrouter.ai/api/v1/chat/completions", headers=headers, json=payload
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[6:].strip()
                if data == "[DONE]":
                    break
                try:
                    delta = json.loads(data)["choices"][0]["delta"].get("content")
                except Exception:
                    delta = None
                if delta:
                    yield delta
