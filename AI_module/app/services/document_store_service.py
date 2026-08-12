"""TRD §4.5 — persist a client's uploaded file and make it searchable.

Three jobs, in the order the pipeline needs them:

1. **Keep the original.** The bytes go to the configured storage backend
   (local ``uploads/`` by default, via ``StorageService``), and a ``Document``
   row records where, linked to ``conversation_id`` + ``product_id``.
2. **Keep the text.** Chunked with the same splitter the knowledge base uses,
   embedded, and written to ``document_chunks`` — **with the vectors**, unlike
   the knowledge-base path.
3. **Search it.** ``search_conversation_chunks`` answers a later question
   about the uploaded file from its own chunks.

**Why the vectors live in Mongo here.** ``DocumentChunk``'s original design
put them in Milvus and kept only a pointer (``index_node_id``) in Mongo.
Milvus is disabled in this deployment (``/api/health`` reports
``"milvus": "disabled"``), so a chat upload had nowhere to put a vector at
all. A client's brief is a handful of chunks scoped to one conversation, so
storing the vector next to the text costs nothing and removes the
infrastructure prerequisite entirely.

**Why search is exact, not approximate.** With a per-conversation scope the
candidate set is tiny (single figures), so cosine similarity computed in
process is both exact and instant, and needs no Atlas Search index to exist.
``$vectorSearch`` is used instead when an index name is configured — that is
the path that matters if a conversation ever accumulates many documents.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from typing import Any

from loguru import logger

from app.core.config import settings
from app.mongo.documents.knowledge import Document, DocumentChunk
from app.utils.chat_upload import UPLOAD_PREFIX

# Chunk sizing for a conversational upload. Smaller than the knowledge-base
# default (500/50) because a brief is short and its sections are the useful
# retrieval unit -- an over-large chunk returns the whole document for every
# question, which defeats the point of retrieving at all.
_CHUNK_SIZE = 700
_CHUNK_OVERLAP = 100

# The storage root is already the `uploads/` folder (`settings.upload_dir` =
# `./app/uploads`, inside the repo) -- so this is a subfolder inside it, not a
# second "uploads": files land at `app/uploads/documents/<uuid>.<ext>`.
#
# Imported from `chat_upload` rather than repeated, so this and the
# message-attachment saver can never drift onto two different folders again --
# when they did, every widget upload was written twice under two UUIDs and one
# copy was referenced by nothing.
_STORAGE_PREFIX = UPLOAD_PREFIX


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    document_id: str
    content: str
    score: float


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def store_original_file(
    data: bytes, *, filename: str, content_type: str | None
) -> dict[str, Any]:
    """Save the uploaded bytes and return their storage location.

    Local backend writes under ``<upload_dir>/uploads/`` and returns a signed
    URL; S3/MinIO returns the object URL. Either way the original is kept —
    the extracted text is a derivative and a human may need the real file.
    """
    from app.services.storage_service import storage_service

    stored = storage_service.save_bytes(
        data, filename=filename, content_type=content_type, prefix=_STORAGE_PREFIX
    )
    return {
        "key": stored.key,
        "url": stored.url,
        "local_path": str(stored.local_path) if stored.local_path else None,
    }


async def create_document(
    *,
    conversation_id: str,
    product_id: str | None,
    title: str,
    text: str,
    filename: str,
    mime_type: str | None,
    file_size: int,
    storage: dict[str, Any] | None,
    extraction_status: str = "PENDING",
    extraction_error: str | None = None,
) -> Document:
    """Create the ``documents`` row for one client upload.

    ``knowledge_base_id`` is deliberately left ``None``: a file a client
    shared inside a conversation is not knowledge-base content and must not
    become retrievable as if it were product knowledge.
    """
    doc = Document(
        id=str(uuid.uuid4()),
        knowledge_base_id=None,
        conversation_id=conversation_id,
        product_id=product_id,
        title=title[:200] or filename[:200],
        content=text or None,
        content_type="text",
        source_type="chat_upload",
        upload_source="chat_upload",
        status="PROCESSING",
        original_filename=filename[:200],
        mime_type=mime_type,
        file_size=file_size,
        s3_key=(storage or {}).get("key"),
        s3_url=(storage or {}).get("url"),
        char_count=len(text or ""),
        word_count=len((text or "").split()) or None,
        extraction_status=extraction_status,
        extraction_error=extraction_error,
    )
    await doc.insert()
    logger.info(
        "document_stored id={} conversation_id={} filename={!r} chars={}",
        doc.id, conversation_id, filename, len(text or ""),
    )
    return doc


def _split(text: str) -> list[str]:
    """Chunk with the knowledge base's own splitter, falling back to a plain
    fixed-size split if that import ever fails — losing retrieval is far
    better than losing the upload."""
    try:
        from app.knowledge.chunking import ChunkConfig, chunk_text

        # "paragraph", not the default "fixed": a brief's sections and
        # headings are its natural retrieval units, and a fixed window cuts
        # through the middle of the one sentence that names the deadline.
        chunks = chunk_text(
            text,
            ChunkConfig(strategy="paragraph", size=_CHUNK_SIZE, overlap=_CHUNK_OVERLAP),
        )
        if chunks:
            return [c for c in chunks if c and c.strip()]
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("chunk_text unavailable, using fixed split: {}", exc)

    step = max(1, _CHUNK_SIZE - _CHUNK_OVERLAP)
    return [
        text[i : i + _CHUNK_SIZE].strip()
        for i in range(0, len(text), step)
        if text[i : i + _CHUNK_SIZE].strip()
    ]


async def index_document_text(document: Document, text: str) -> int:
    """Chunk, embed and store ``text`` for ``document``. Returns chunk count.

    Embedding failure is not fatal: the chunks are still written (with a null
    vector) so keyword/BM25 retrieval and the extracted fields both survive,
    and the funnel — which never depended on retrieval — is untouched.
    """
    if not (text or "").strip():
        document.status = "ERROR"
        document.chunk_count = 0
        await document.save()
        return 0

    chunks = _split(text)
    if not chunks:
        document.status = "ERROR"
        document.chunk_count = 0
        await document.save()
        return 0

    vectors: list[list[float] | None] = [None] * len(chunks)
    model_name: str | None = None
    try:
        from app.knowledge.embedder import EmbeddingService

        embedder = EmbeddingService()
        if embedder.is_configured():
            model_name = embedder.model
            embedded = await embedder.embed_documents(chunks)
            # A degraded provider returns all-zero vectors rather than
            # raising; storing those would make every similarity 0.0 and
            # silently return arbitrary chunks. Keep them null instead.
            vectors = [v if (v and any(v)) else None for v in embedded]
        else:
            logger.warning("embedding not configured -- chunks stored without vectors")
    except Exception as exc:
        logger.warning("embedding failed for document {}: {}", document.id, exc)

    await DocumentChunk.find(DocumentChunk.document_id == document.id).delete()
    rows = [
        DocumentChunk(
            id=str(uuid.uuid4()),
            document_id=document.id,
            knowledge_base_id=None,
            conversation_id=document.conversation_id,
            chunk_index=index,
            content=content,
            chunk_type="child",
            embedding=vectors[index],
            embedding_model=model_name if vectors[index] else None,
            status="completed",
        )
        for index, content in enumerate(chunks)
    ]
    if rows:
        await DocumentChunk.insert_many(rows)

    document.chunk_count = len(rows)
    document.status = "COMPLETED"
    await document.save()
    logger.info(
        "document_indexed id={} chunks={} embedded={}",
        document.id, len(rows), sum(1 for v in vectors if v),
    )
    return len(rows)


async def _atlas_vector_search(
    query_vector: list[float], *, conversation_id: str, limit: int
) -> list[SearchHit] | None:
    """``$vectorSearch`` when an Atlas index is configured; ``None`` otherwise.

    Returns ``None`` (not an empty list) when unavailable, so the caller can
    tell "no index" from "no results" and fall back rather than answering
    nothing.
    """
    index_name = (getattr(settings, "mongodb_vector_index", "") or "").strip()
    if not index_name:
        return None
    try:
        # Beanie renamed this to `get_pymongo_collection` after the version
        # this repo pins (see CLAUDE.md's note on the 17 call sites still on
        # the old name) -- accept either so this path doesn't break on an
        # upgrade before those are migrated.
        getter = getattr(DocumentChunk, "get_motor_collection", None) or getattr(
            DocumentChunk, "get_pymongo_collection"
        )
        collection = getter()
        cursor = collection.aggregate(
            [
                {
                    "$vectorSearch": {
                        "index": index_name,
                        "path": "embedding",
                        "queryVector": query_vector,
                        "numCandidates": max(limit * 10, 50),
                        "limit": limit,
                        "filter": {"conversation_id": conversation_id},
                    }
                },
                {
                    "$project": {
                        "_id": 1,
                        "document_id": 1,
                        "content": 1,
                        "score": {"$meta": "vectorSearchScore"},
                    }
                },
            ]
        )
        return [
            SearchHit(
                chunk_id=str(row.get("_id")),
                document_id=str(row.get("document_id") or ""),
                content=str(row.get("content") or ""),
                score=float(row.get("score") or 0.0),
            )
            async for row in cursor
        ]
    except Exception as exc:
        logger.warning("Atlas $vectorSearch unavailable, using exact search: {}", exc)
        return None


async def search_conversation_chunks(
    query: str, *, conversation_id: str, limit: int = 4, min_score: float = 0.2
) -> list[SearchHit]:
    """Chunks from this conversation's own uploads most relevant to ``query``.

    Scoped to ``conversation_id`` by construction — one client's uploaded
    brief can never be retrieved into another's conversation, which is the
    multi-product isolation rule applied one level down.
    """
    if not (query or "").strip() or not conversation_id:
        return []

    try:
        from app.knowledge.embedder import EmbeddingService

        embedder = EmbeddingService()
        if not embedder.is_configured():
            return []
        query_vector = await embedder.embed_query(query)
    except Exception as exc:
        logger.warning("query embedding failed: {}", exc)
        return []
    if not query_vector or not any(query_vector):
        return []

    atlas = await _atlas_vector_search(
        query_vector, conversation_id=conversation_id, limit=limit
    )
    if atlas is not None:
        return [hit for hit in atlas if hit.score >= min_score]

    rows = await DocumentChunk.find(
        DocumentChunk.conversation_id == conversation_id
    ).to_list()
    scored = [
        SearchHit(
            chunk_id=row.id,
            document_id=row.document_id,
            content=row.content,
            score=_cosine(query_vector, row.embedding or []),
        )
        for row in rows
        if row.embedding and row.content
    ]
    scored.sort(key=lambda hit: hit.score, reverse=True)
    return [hit for hit in scored[:limit] if hit.score >= min_score]


async def latest_document_for_conversation(conversation_id: str) -> Document | None:
    """The most recent upload on this conversation, if any."""
    if not conversation_id:
        return None
    return await Document.find(
        Document.conversation_id == conversation_id
    ).sort(-Document.created_at).first_or_none()
