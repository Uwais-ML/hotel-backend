"""Database & deduplication store for the AI RAG pipeline (hash-dedup + incremental update)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from AI.rag.chunker import ChildChunk, ParentChildResult, ParentChunk, _cosine_similarity, _default_embed


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class DocumentRecord:
    doc_id: str
    business_id: int
    filename: str
    file_hash: str
    parent_ids: list[str] = field(default_factory=list)


@dataclass
class DocumentDedupStore:
    """Tenant-scoped parent-child store with file-hash deduplication and chunk-hash incremental updates."""

    documents: dict[tuple[int, str], DocumentRecord] = field(default_factory=dict)
    file_hash_index: dict[tuple[int, str], str] = field(default_factory=dict)
    parents: dict[str, ParentChunk] = field(default_factory=dict)
    children: dict[str, ChildChunk] = field(default_factory=dict)
    child_hashes: dict[str, str] = field(default_factory=dict)
    child_vectors: dict[str, list[float]] = field(default_factory=dict)

    def insert_new(
        self,
        *,
        business_id: int,
        file_hash: str,
        filename: str,
        result: ParentChildResult,
    ) -> dict[str, Any]:
        key = (business_id, file_hash)
        if key in self.file_hash_index:
            return {
                "status": "duplicate",
                "message": "File already exists.",
                "doc_id": self.file_hash_index[key],
                "added_chunks": 0,
            }

        doc_id = result.parents[0].id if result.parents else file_hash[:16]
        rec = DocumentRecord(
            doc_id=doc_id,
            business_id=business_id,
            filename=filename,
            file_hash=file_hash,
            parent_ids=[p.id for p in result.parents],
        )
        self.documents[(business_id, doc_id)] = rec
        self.file_hash_index[key] = doc_id

        for p in result.parents:
            p.metadata["doc_id"] = doc_id
            p.metadata["business_id"] = business_id
            self.parents[p.id] = p

        vecs = _default_embed([c.text for c in result.children]) if result.children else []
        for c, vec in zip(result.children, vecs):
            c.metadata["doc_id"] = doc_id
            c.metadata["business_id"] = business_id
            self.children[c.id] = c
            self.child_hashes[c.id] = _hash_text(c.text)
            self.child_vectors[c.id] = vec

        return {
            "status": "created",
            "doc_id": doc_id,
            "parents": len(result.parents),
            "added_chunks": len(result.children),
        }

    def upsert_update(
        self,
        *,
        business_id: int,
        parent_doc_id: str | None,
        file_hash: str,
        filename: str,
        result: ParentChildResult,
    ) -> dict[str, Any]:
        """If matching parent doc exists, compare chunk hashes and update only changed chunks."""
        target_doc: DocumentRecord | None = None
        if parent_doc_id and (business_id, parent_doc_id) in self.documents:
            target_doc = self.documents[(business_id, parent_doc_id)]
        else:
            for (bid, _), rec in self.documents.items():
                if bid == business_id and rec.filename == filename:
                    target_doc = rec
                    break

        if target_doc is None:
            return self.insert_new(
                business_id=business_id,
                file_hash=file_hash,
                filename=filename,
                result=result,
            )

        if target_doc.file_hash == file_hash:
            return {
                "status": "unchanged",
                "message": "Document hash matches existing version; no chunks updated.",
                "doc_id": target_doc.doc_id,
                "updated_chunks": 0,
                "kept_chunks": sum(1 for c in self.children.values() if c.metadata.get("doc_id") == target_doc.doc_id),
            }

        old_children = [
            c for c in self.children.values() if c.metadata.get("doc_id") == target_doc.doc_id
        ]
        old_by_hash = {self.child_hashes[c.id]: c for c in old_children if c.id in self.child_hashes}

        new_hashes = [_hash_text(c.text) for c in result.children]
        new_hash_set = set(new_hashes)

        removed = 0
        for old_c in old_children:
            if self.child_hashes.get(old_c.id) not in new_hash_set:
                self.children.pop(old_c.id, None)
                self.child_hashes.pop(old_c.id, None)
                self.child_vectors.pop(old_c.id, None)
                removed += 1

        for old_pid in target_doc.parent_ids:
            self.parents.pop(old_pid, None)
        target_doc.parent_ids = [p.id for p in result.parents]
        target_doc.file_hash = file_hash
        self.file_hash_index[(business_id, file_hash)] = target_doc.doc_id

        for p in result.parents:
            p.metadata["doc_id"] = target_doc.doc_id
            p.metadata["business_id"] = business_id
            self.parents[p.id] = p

        updated_chunks = 0
        kept_chunks = 0
        for c, chash in zip(result.children, new_hashes):
            c.metadata["doc_id"] = target_doc.doc_id
            c.metadata["business_id"] = business_id
            if chash in old_by_hash:
                kept = old_by_hash[chash]
                kept.parent_id = c.parent_id
                kept.parent_index = c.parent_index
                kept.metadata = c.metadata
                kept_chunks += 1
            else:
                self.children[c.id] = c
                self.child_hashes[c.id] = chash
                self.child_vectors[c.id] = _default_embed([c.text])[0]
                updated_chunks += 1

        return {
            "status": "updated",
            "doc_id": target_doc.doc_id,
            "updated_chunks": updated_chunks,
            "kept_chunks": kept_chunks,
            "removed_chunks": removed,
        }

    def search_children(self, business_id: int, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        q_vec = _default_embed([query])[0]
        scored: list[tuple[float, ChildChunk]] = []
        for c in self.children.values():
            if c.metadata.get("business_id") != business_id:
                continue
            vec = self.child_vectors.get(c.id)
            if not vec:
                continue
            scored.append((_cosine_similarity(q_vec, vec), c))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [
            {
                "child_id": c.id,
                "parent_id": c.parent_id,
                "score": round(score, 4),
                "text": c.text,
                "filename": c.metadata.get("filename"),
            }
            for score, c in scored[:top_k]
        ]

    def get_parent_for_child(self, child_id: str) -> ParentChunk | None:
        child = self.children.get(child_id)
        return self.parents.get(child.parent_id) if child else None
