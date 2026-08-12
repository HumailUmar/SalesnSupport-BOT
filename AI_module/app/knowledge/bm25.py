"""BM25 keyword search index per knowledge base."""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass, field
from collections import defaultdict

from app.knowledge.rerank import _tokenize


@dataclass
class _ChunkEntry:
    chunk_id: str
    content: str
    term_freqs: dict[str, int] = field(default_factory=dict)
    doc_len: int = 0


@dataclass
class _CorpusStats:
    chunks: list[_ChunkEntry]
    avgdl: float = 0.0
    idf: dict[str, float] = field(default_factory=dict)


class Bm25Index:
    """Pure-Python BM25 scorer with per-knowledge-base caching."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self._cache: dict[str, _CorpusStats] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _get_lock(self, kb_id: str) -> asyncio.Lock:
        if kb_id not in self._locks:
            self._locks[kb_id] = asyncio.Lock()
        return self._locks[kb_id]

    def invalidate(self, kb_id: str) -> None:
        self._cache.pop(kb_id, None)

    async def _load_chunks(self, kb_id: str) -> list[_ChunkEntry]:
        from beanie.operators import In
        from app.mongo.documents.knowledge import Document, DocumentChunk

        # Mongo cutover: no cross-collection JOIN -- DocumentChunk already
        # carries its own `knowledge_base_id` (denormalized in the unified
        # schema), so only the Document.status filter needs a first lookup.
        completed_doc_ids = [
            d.id
            for d in await Document.find(
                Document.knowledge_base_id == kb_id, Document.status == "COMPLETED"
            ).to_list()
        ]
        if not completed_doc_ids:
            return []

        chunks = await DocumentChunk.find(
            DocumentChunk.knowledge_base_id == kb_id,
            In(DocumentChunk.document_id, completed_doc_ids),
        ).to_list()

        entries: list[_ChunkEntry] = []
        for chunk in chunks:
            text = (chunk.content or "").lower()
            tokens = _tokenize(text)
            tf: dict[str, int] = {}
            for t in tokens:
                tf[t] = tf.get(t, 0) + 1
            entries.append(
                _ChunkEntry(
                    chunk_id=chunk.id,
                    content=chunk.content or "",
                    term_freqs=tf,
                    doc_len=len(tokens),
                )
            )
        return entries

    async def build_index(self, kb_id: str) -> None:
        entries = await self._load_chunks(kb_id)
        if not entries:
            self._cache[kb_id] = _CorpusStats(chunks=[], avgdl=0.0, idf={})
            return

        num_docs = len(entries)
        total_len = sum(e.doc_len for e in entries)
        avgdl = total_len / num_docs if num_docs > 0 else 0.0

        df: dict[str, int] = defaultdict(int)
        for entry in entries:
            for term in entry.term_freqs:
                df[term] += 1

        idf: dict[str, float] = {}
        for term, freq in df.items():
            idf[term] = math.log(
                (num_docs - freq + 0.5) / (freq + 0.5) + 1.0
            )

        self._cache[kb_id] = _CorpusStats(
            chunks=entries, avgdl=avgdl, idf=idf
        )

    async def ensure_index(self, kb_id: str) -> None:
        if kb_id in self._cache:
            return
        lock = self._get_lock(kb_id)
        async with lock:
            if kb_id not in self._cache:
                await self.build_index(kb_id)

    async def search(
        self,
        query: str,
        kb_id: str,
        top_k: int,
        k1: float | None = None,
        b: float | None = None,
    ) -> list[tuple[float, str]]:
        """Return scored (score, chunk_id) pairs."""
        await self.ensure_index(kb_id)
        stats = self._cache.get(kb_id)
        if not stats or not stats.chunks:
            return []

        _k1 = k1 if k1 is not None else self.k1
        _b = b if b is not None else self.b

        query_terms = _tokenize(query)
        if not query_terms:
            return []

        scored: list[tuple[float, str]] = []
        for entry in stats.chunks:
            score = 0.0
            for term in query_terms:
                tf = entry.term_freqs.get(term, 0)
                if tf == 0:
                    continue
                idf_val = stats.idf.get(term, 0.0)
                numerator = tf * (_k1 + 1)
                denominator = tf + _k1 * (
                    1 - _b + _b * (entry.doc_len / stats.avgdl if stats.avgdl > 0 else 1)
                )
                score += idf_val * (numerator / denominator)
            if score > 0:
                scored.append((score, entry.chunk_id))

        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[:top_k]


# Module-level singleton
bm25_index = Bm25Index()
