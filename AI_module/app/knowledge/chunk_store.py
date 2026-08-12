"""Persist document chunks for keyword / hybrid retrieval."""

from __future__ import annotations

import uuid

from app.mongo.documents.knowledge import DocumentChunk


def _invalidate_bm25(knowledge_base_id: str) -> None:
    try:
        from app.knowledge.bm25 import bm25_index
        bm25_index.invalidate(knowledge_base_id)
    except Exception:
        pass


async def replace_document_chunks(
    *,
    document_id: str,
    knowledge_base_id: str,
    chunks: list[str],
    parents: list[str | None] | None = None,
) -> int:
    """Replace all chunks for a document. Optional parent_content per chunk."""
    await DocumentChunk.find(DocumentChunk.document_id == document_id).delete()
    rows = [
        DocumentChunk(
            id=str(uuid.uuid4()),
            document_id=document_id,
            knowledge_base_id=knowledge_base_id,
            chunk_index=index,
            content=content,
            parent_content=(parents[index] if parents and index < len(parents) else None),
            chunk_type="child",
        )
        for index, content in enumerate(chunks)
    ]
    if rows:
        await DocumentChunk.insert_many(rows)
    _invalidate_bm25(knowledge_base_id)
    return len(chunks)


async def delete_document_chunks(document_id: str) -> None:
    # Look up kb_id before deleting for BM25 invalidation
    existing = await DocumentChunk.find_one(DocumentChunk.document_id == document_id)
    kb_id = existing.knowledge_base_id if existing else None

    await DocumentChunk.find(DocumentChunk.document_id == document_id).delete()

    if kb_id:
        _invalidate_bm25(kb_id)


async def load_document_chunks(document_id: str) -> list[str]:
    """Load chunk texts ordered by index."""
    rows = (
        await DocumentChunk.find(DocumentChunk.document_id == document_id)
        .sort(+DocumentChunk.chunk_index)
        .to_list()
    )
    return [row.content for row in rows if row.content]
