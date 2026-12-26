"""Parent-child chunking: Semantic + Recursive text splitter."""

from __future__ import annotations

import math
import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

EmbedFn = Callable[[list[str]], list[list[float]]]


@dataclass(slots=True)
class ParentChunk:
    id: str
    text: str
    index: int
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ChildChunk:
    id: str
    parent_id: str
    text: str
    index: int
    parent_index: int
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ParentChildResult:
    parents: list[ParentChunk]
    children: list[ChildChunk]


def _default_embed(texts: list[str]) -> list[list[float]]:
    """Lightweight hashed token + bigram vector fallback when no external embedder is supplied."""
    dim = 128
    vectors: list[list[float]] = []
    for text in texts:
        vec = [0.0] * dim
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        counts = Counter(tokens)
        for i in range(len(tokens) - 1):
            counts[f"{tokens[i]}_{tokens[i + 1]}"] += 1
        for tok, freq in counts.items():
            idx = hash(tok) % dim
            vec[idx] += float(freq)
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        vectors.append([v / norm for v in vec])
    return vectors


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class RecursiveTextSplitter:
    """Split text recursively along ordered separators with overlap."""

    def __init__(
        self,
        chunk_size: int = 400,
        chunk_overlap: int = 60,
        separators: Sequence[str] = ("\n\n", "\n", ". ", " ", ""),
    ) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        if chunk_overlap < 0 or chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must be >= 0 and < chunk_size")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.separators = tuple(separators)

    def split_text(self, text: str) -> list[str]:
        cleaned = text.strip()
        if not cleaned:
            return []
        return self._split(cleaned, list(self.separators))

    def _split(self, text: str, separators: list[str]) -> list[str]:
        if len(text) <= self.chunk_size or not separators:
            return self._hard_split(text) if len(text) > self.chunk_size else [text]

        sep = separators[0]
        rest = separators[1:]
        if sep == "":
            return self._hard_split(text)

        parts = text.split(sep)
        if len(parts) == 1:
            return self._split(text, rest)

        chunks: list[str] = []
        current = ""
        for part in parts:
            piece = part.strip()
            if not piece:
                continue
            candidate = f"{current}{sep}{piece}" if current else piece
            if len(candidate) <= self.chunk_size:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                if len(piece) > self.chunk_size:
                    chunks.extend(self._split(piece, rest))
                    current = ""
                else:
                    overlap_prefix = current[-self.chunk_overlap :].strip() if (current and self.chunk_overlap) else ""
                    if overlap_prefix and len(overlap_prefix) + len(sep) + len(piece) <= self.chunk_size:
                        current = f"{overlap_prefix}{sep}{piece}"
                    else:
                        current = piece
        if current:
            chunks.append(current)
        return chunks

    def _hard_split(self, text: str) -> list[str]:
        step = self.chunk_size - self.chunk_overlap
        return [text[i : i + self.chunk_size] for i in range(0, len(text), step)]


class SemanticTextSplitter:
    """Group adjacent sentences by embedding similarity, splitting at topic shifts."""

    def __init__(
        self,
        embed_fn: EmbedFn | None = None,
        similarity_threshold: float = 0.25,
        breakpoint_percentile: float = 20.0,
        max_chunk_size: int = 1600,
        min_chunk_size: int = 200,
    ) -> None:
        self.embed_fn = embed_fn or _default_embed
        self.similarity_threshold = similarity_threshold
        self.breakpoint_percentile = breakpoint_percentile
        self.max_chunk_size = max_chunk_size
        self.min_chunk_size = min_chunk_size
        self._fallback_recursive = RecursiveTextSplitter(
            chunk_size=max_chunk_size,
            chunk_overlap=min(150, max_chunk_size // 5),
        )

    def split_text(self, text: str) -> list[str]:
        cleaned = text.strip()
        if not cleaned:
            return []
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n{2,}", cleaned) if s.strip()]
        if len(sentences) <= 1:
            return self._fallback_recursive.split_text(cleaned)

        vectors = self.embed_fn(sentences)
        sims = [_cosine_similarity(vectors[i], vectors[i + 1]) for i in range(len(sentences) - 1)]

        sorted_sims = sorted(sims)
        pct_idx = max(0, min(len(sorted_sims) - 1, int(len(sorted_sims) * (self.breakpoint_percentile / 100.0))))
        dynamic_cutoff = min(self.similarity_threshold, sorted_sims[pct_idx])

        groups: list[str] = []
        buf: list[str] = [sentences[0]]
        buf_len = len(sentences[0])

        for i, sim in enumerate(sims):
            nxt = sentences[i + 1]
            would_exceed = buf_len + 1 + len(nxt) > self.max_chunk_size
            topic_shift = sim <= dynamic_cutoff and buf_len >= self.min_chunk_size
            if would_exceed or topic_shift:
                groups.append(" ".join(buf))
                buf = [nxt]
                buf_len = len(nxt)
            else:
                buf.append(nxt)
                buf_len += 1 + len(nxt)

        if buf:
            groups.append(" ".join(buf))

        final_chunks: list[str] = []
        for group in groups:
            if len(group) > self.max_chunk_size:
                final_chunks.extend(self._fallback_recursive.split_text(group))
            else:
                final_chunks.append(group)
        return final_chunks


class ParentChildChunker:
    """Two-stage chunker: Semantic splitter for Parent chunks, Recursive splitter for Child chunks."""

    def __init__(
        self,
        *,
        embed_fn: EmbedFn | None = None,
        parent_max_size: int = 1600,
        parent_min_size: int = 200,
        similarity_threshold: float = 0.25,
        child_chunk_size: int = 380,
        child_overlap: int = 60,
    ) -> None:
        self.parent_splitter = SemanticTextSplitter(
            embed_fn=embed_fn,
            similarity_threshold=similarity_threshold,
            max_chunk_size=parent_max_size,
            min_chunk_size=parent_min_size,
        )
        self.child_splitter = RecursiveTextSplitter(
            chunk_size=child_chunk_size,
            chunk_overlap=child_overlap,
        )

    def split(self, text: str, metadata: dict[str, Any] | None = None) -> ParentChildResult:
        base_meta = dict(metadata or {})
        parent_texts = self.parent_splitter.split_text(text)

        parents: list[ParentChunk] = []
        children: list[ChildChunk] = []

        for p_idx, p_text in enumerate(parent_texts):
            parent_id = str(uuid.uuid4())
            p_meta = {**base_meta, "parent_index": p_idx}
            parents.append(ParentChunk(id=parent_id, text=p_text, index=p_idx, metadata=p_meta))

            child_texts = self.child_splitter.split_text(p_text)
            for c_idx, c_text in enumerate(child_texts):
                c_meta = {**p_meta, "child_index": c_idx}
                children.append(
                    ChildChunk(
                        id=str(uuid.uuid4()),
                        parent_id=parent_id,
                        text=c_text,
                        index=c_idx,
                        parent_index=p_idx,
                        metadata=c_meta,
                    )
                )

        return ParentChildResult(parents=parents, children=children)
