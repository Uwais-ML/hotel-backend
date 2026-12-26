"""File ingestion with upload limits, PDF/OCR extraction, and hash-based deduplication."""

from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path
from typing import Any

from AI.agent.guardrails import validate_upload
from AI.backend.database import DocumentDedupStore
from AI.rag.chunker import ParentChildChunker


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_text_from_bytes(filename: str, data: bytes) -> str:
    ext = validate_upload(filename, len(data))
    if ext in (".txt", ".md", ".csv", ".json"):
        return data.decode("utf-8", errors="replace").strip()

    if ext == ".pdf":
        try:
            from pypdf import PdfReader  # type: ignore

            reader = PdfReader(io.BytesIO(data))
            pages = [p.extract_text() or "" for p in reader.pages]
            text = "\n\n".join(pages).strip()
            if text:
                return text
        except Exception:
            pass
        # Fallback: extract readable ASCII text streams if pypdf is unavailable.
        decoded = data.decode("latin-1", errors="ignore")
        pieces = re.findall(r"[A-Za-z0-9 ,.;:!?@#%&()\-/\n]{6,}", decoded)
        return " ".join(pieces).strip()

    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        try:
            import pytesseract  # type: ignore
            from PIL import Image  # type: ignore

            img = Image.open(io.BytesIO(data))
            return pytesseract.image_to_string(img).strip()
        except Exception:
            return f"[Image uploaded: {Path(filename).name}; OCR engine unavailable in this runtime]"

    return ""


def ingest_document(
    *,
    store: DocumentDedupStore,
    chunker: ParentChildChunker,
    business_id: int,
    filename: str,
    data: bytes,
    mode: str = "new",
    parent_doc_id: str | None = None,
) -> dict[str, Any]:
    """Ingest a document with hash deduplication ('new') or chunk-level diffing ('update')."""
    text = extract_text_from_bytes(filename, data)
    if not text:
        raise ValueError("No readable text could be extracted from the uploaded file.")

    file_hash = sha256_bytes(data)
    result = chunker.split(text, metadata={"filename": Path(filename).name, "business_id": business_id})

    if mode == "update":
        return store.upsert_update(
            business_id=business_id,
            parent_doc_id=parent_doc_id,
            file_hash=file_hash,
            filename=Path(filename).name,
            result=result,
        )
    return store.insert_new(
        business_id=business_id,
        file_hash=file_hash,
        filename=Path(filename).name,
        result=result,
    )
