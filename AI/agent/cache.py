"""Two-tier semantic similarity cache: Global (greetings/FAQs) + User/Tenant-scoped."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from AI.rag.chunker import EmbedFn, _cosine_similarity, _default_embed


@dataclass(slots=True)
class CacheEntry:
    query: str
    vector: list[float]
    response: str
    created_at: float
    ttl_seconds: float


@dataclass
class TwoTierSemanticCache:
    embed_fn: EmbedFn = _default_embed
    global_threshold: float = 0.88
    user_threshold: float = 0.85
    global_entries: list[CacheEntry] = field(default_factory=list)
    user_entries: dict[tuple[int, str], list[CacheEntry]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.global_entries:
            for q, ans in (
                ("hi", "Hello! How can I help with your hotel operations today?"),
                ("hello", "Hello! Ask me about hotel policies, rooms, or bookings."),
                ("hey", "Hi there! What would you like to check?"),
            ):
                self.set_global(q, ans, ttl_seconds=86400)

    def set_global(self, query: str, response: str, ttl_seconds: float = 3600.0) -> None:
        vec = self.embed_fn([query])[0]
        self.global_entries.append(
            CacheEntry(query=query, vector=vec, response=response, created_at=time.monotonic(), ttl_seconds=ttl_seconds)
        )

    def set_user(
        self, business_id: int, user_key: str, query: str, response: str, ttl_seconds: float = 300.0
    ) -> None:
        vec = self.embed_fn([query])[0]
        bucket = self.user_entries.setdefault((business_id, user_key), [])
        bucket.append(
            CacheEntry(query=query, vector=vec, response=response, created_at=time.monotonic(), ttl_seconds=ttl_seconds)
        )

    def _match(self, entries: list[CacheEntry], q_vec: list[float], threshold: float) -> str | None:
        now = time.monotonic()
        best_score = -1.0
        best_resp: str | None = None
        alive: list[CacheEntry] = []
        for entry in entries:
            if now - entry.created_at > entry.ttl_seconds:
                continue
            alive.append(entry)
            score = _cosine_similarity(q_vec, entry.vector)
            if score >= threshold and score > best_score:
                best_score = score
                best_resp = entry.response
        entries[:] = alive
        return best_resp

    def lookup(self, business_id: int, user_key: str, query: str) -> tuple[str, str] | None:
        """Return (tier, cached_response) if global or user semantic cache matches."""
        q_vec = self.embed_fn([query])[0]
        hit = self._match(self.global_entries, q_vec, self.global_threshold)
        if hit is not None:
            return ("global", hit)
        bucket = self.user_entries.get((business_id, user_key))
        if bucket:
            hit = self._match(bucket, q_vec, self.user_threshold)
            if hit is not None:
                return ("user", hit)
        return None
