"""RAG service - retrieve and augment prompts with knowledge."""

from __future__ import annotations

from loguru import logger

from app.knowledge.embedder import embedder_for_config
from app.knowledge.milvus_client import milvus_client
from app.knowledge.rag_config import (
    KnowledgeBaseRagSettings,
    rag_settings_from_kb,
)
from app.knowledge.rerank import RankedChunk, reciprocal_rank_fusion, rerank_chunks
from app.schemas.knowledge import SearchResponse, SearchResult


class RagService:
    """Retrieval-Augmented Generation service."""

    def __init__(self, rag_settings: KnowledgeBaseRagSettings | None = None) -> None:
        self.rag_settings = rag_settings or KnowledgeBaseRagSettings()

    async def _load_kb(self, knowledge_base_id: str | None):
        if not knowledge_base_id:
            return None
        try:
            from app.mongo.documents.knowledge import KnowledgeBase

            return await KnowledgeBase.get(knowledge_base_id)
        except Exception as e:
            logger.warning(f"Failed to load knowledge base {knowledge_base_id}: {e}")
            return None

    async def _resolve_settings(
        self, knowledge_base_id: str | None
    ) -> KnowledgeBaseRagSettings:
        if knowledge_base_id:
            kb = await self._load_kb(knowledge_base_id)
            if kb is not None:
                return rag_settings_from_kb(kb)
        if self.rag_settings:
            return self.rag_settings
        return KnowledgeBaseRagSettings()

    async def _load_document_titles(self, document_ids: list[str]) -> dict[str, str]:
        unique_ids = [
            document_id
            for document_id in {doc_id for doc_id in document_ids if doc_id}
        ]
        if not unique_ids:
            return {}

        try:
            from beanie.operators import In
            from app.mongo.documents.knowledge import Document

            docs = await Document.find(In(Document.id, unique_ids)).to_list()
            return {d.id: d.title for d in docs if d.id and d.title}
        except Exception as e:
            logger.warning(f"Failed to load document titles for RAG hits: {e}")
            return {}

    async def search(
        self,
        query: str,
        user_id: str | None = None,
        knowledge_base_id: str | None = None,
        top_k: int | None = None,
        chat_fn=None,
        *,
        conversation_id: str | None = None,
        log_source: str = "admin",
    ) -> SearchResponse:
        from app.services.retrieval_log_service import RetrievalTimer

        settings = await self._resolve_settings(knowledge_base_id)
        retrieval = settings.retrieval_config()
        final_k = top_k or retrieval.top_k
        candidate_k = max(retrieval.candidate_k, final_k)
        timer = RetrievalTimer()
        logged_hits: list[RankedChunk] = []
        query_variants = 1

        try:
            # Generate query variants if rewriting enabled
            queries = [query]
            if retrieval.query_rewrite_enabled and chat_fn is not None:
                from app.knowledge.query_rewriter import QueryRewriter
                rewriter = QueryRewriter(chat_fn=chat_fn)
                queries = await rewriter.rewrite(query, retrieval.query_rewrite_count)
            query_variants = len(queries)

            # Multi-recall: search for each query variant
            all_results: list[list[RankedChunk]] = []
            for q in queries:
                q_results = await self._search_single(
                    q, user_id, knowledge_base_id, settings,
                    candidate_k=candidate_k, final_k=final_k,
                )
                if q_results:
                    all_results.append(q_results)

            if not all_results:
                await self._maybe_log_retrieval(
                    query=query,
                    knowledge_base_id=knowledge_base_id,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    source=log_source,
                    retrieval_mode=settings.retrieval_mode,
                    hits=[],
                    query_variant_count=query_variants,
                    duration_ms=timer.elapsed_ms,
                )
                return SearchResponse(results=[], total=0)

            # Merge multi-query results via RRF
            if len(all_results) > 1:
                results = reciprocal_rank_fusion(all_results)
            else:
                results = all_results[0]

            # Enrich with parent context if enabled
            if retrieval.parent_enabled and results:
                results = await self._enrich_with_parent_context(results)

            if retrieval.rerank_enabled and results:
                from app.core.config import settings as global_settings
                provider = retrieval.rerank_provider or global_settings.rerank_provider or "lexical"
                model = retrieval.rerank_model or global_settings.rerank_model or None
                api_key = global_settings.cohere_api_key or None
                # Rerank against original query for relevance
                results = await rerank_chunks(
                    query, results, retrieval.rerank_top_n,
                    provider=provider,
                    model=model,
                    api_key=api_key,
                )

            logged_hits = results[:final_k]
            response = self._to_response(logged_hits, settings)
            await self._maybe_log_retrieval(
                query=query,
                knowledge_base_id=knowledge_base_id,
                user_id=user_id,
                conversation_id=conversation_id,
                source=log_source,
                retrieval_mode=settings.retrieval_mode,
                hits=logged_hits,
                query_variant_count=query_variants,
                duration_ms=timer.elapsed_ms,
            )
            return response
        except Exception as e:
            logger.error(f"RAG search failed: {e}")
            await self._maybe_log_retrieval(
                query=query,
                knowledge_base_id=knowledge_base_id,
                user_id=user_id,
                conversation_id=conversation_id,
                source=log_source,
                retrieval_mode=settings.retrieval_mode,
                hits=logged_hits,
                query_variant_count=query_variants,
                duration_ms=timer.elapsed_ms,
            )
            return SearchResponse(results=[], total=0)

    async def _maybe_log_retrieval(
        self,
        *,
        query: str,
        knowledge_base_id: str | None,
        user_id: str | None,
        conversation_id: str | None,
        source: str,
        retrieval_mode: str,
        hits: list[RankedChunk],
        query_variant_count: int,
        duration_ms: int,
    ) -> None:
        try:
            from app.services.retrieval_log_service import RetrievalLogService

            await RetrievalLogService().record(
                query=query,
                knowledge_base_id=knowledge_base_id,
                user_id=user_id,
                conversation_id=conversation_id,
                source=source,
                retrieval_mode=retrieval_mode,
                hit_count=len(hits),
                duration_ms=duration_ms,
                hits=hits,
                query_variant_count=query_variant_count,
            )
        except Exception as exc:
            logger.debug("Retrieval log skipped: {}", exc)

    async def _search_single(
        self,
        query: str,
        user_id: str | None,
        knowledge_base_id: str | None,
        settings: KnowledgeBaseRagSettings,
        *,
        candidate_k: int,
        final_k: int,
    ) -> list[RankedChunk]:
        """Run a single query through the retrieval pipeline (no rerank)."""
        retrieval = settings.retrieval_config()
        mode = retrieval.mode
        top_k = candidate_k if retrieval.rerank_enabled else final_k

        if mode == "keyword" or not milvus_client._connected:
            return await self._keyword_chunk_search(
                query=query,
                user_id=user_id,
                knowledge_base_id=knowledge_base_id,
                top_k=top_k,
                settings=settings,
            )
        elif mode == "vector":
            if not milvus_client._connected:
                return []
            return await self._vector_search(
                query=query,
                user_id=user_id,
                knowledge_base_id=knowledge_base_id,
                settings=settings,
                top_k=top_k,
            )
        else:
            if not milvus_client._connected:
                return await self._keyword_chunk_search(
                    query=query,
                    user_id=user_id,
                    knowledge_base_id=knowledge_base_id,
                    top_k=top_k,
                    settings=settings,
                )
            vector_hits = await self._vector_search(
                query=query,
                user_id=user_id,
                knowledge_base_id=knowledge_base_id,
                settings=settings,
                top_k=candidate_k,
            )
            keyword_hits = await self._keyword_chunk_search(
                query=query,
                user_id=user_id,
                knowledge_base_id=knowledge_base_id,
                top_k=candidate_k,
                settings=settings,
            )
            if vector_hits and keyword_hits:
                return reciprocal_rank_fusion([vector_hits, keyword_hits])
            return vector_hits or keyword_hits

    async def _vector_search(
        self,
        query: str,
        user_id: str | None,
        knowledge_base_id: str | None,
        settings: KnowledgeBaseRagSettings,
        top_k: int,
    ) -> list[RankedChunk]:
        if not milvus_client._connected:
            return []

        embedder = embedder_for_config(settings.embedding_config())
        if not embedder.is_configured():
            return []
        query_embedding = await embedder.embed_query(query)
        hits = await milvus_client.search(
            query_embedding=query_embedding,
            top_k=top_k,
            user_id=user_id,
            kb_id=knowledge_base_id,
        )
        titles = await self._load_document_titles(
            [str(hit.get("document_id") or "") for hit in hits]
        )

        ranked: list[RankedChunk] = []
        for hit in hits:
            document_id = str(hit.get("document_id") or "")
            ranked.append(
                RankedChunk(
                    document_id=document_id,
                    knowledge_base_id=str(hit.get("kb_id") or knowledge_base_id or ""),
                    chunk_index=int(hit.get("chunk_index") or 0),
                    content=str(hit.get("content") or ""),
                    title=titles.get(document_id) or f"Chunk {hit.get('chunk_index', 0)}",
                    vector_score=float(hit.get("distance") or 0),
                    fused_score=float(hit.get("distance") or 0),
                )
            )
        return ranked

    async def _keyword_chunk_search(
        self,
        query: str,
        user_id: str | None,
        knowledge_base_id: str | None,
        top_k: int,
        settings: KnowledgeBaseRagSettings | None = None,
    ) -> list[RankedChunk]:
        if not knowledge_base_id:
            return await self._keyword_chunk_search_naive(
                query, user_id, knowledge_base_id, top_k
            )

        retrieval = (settings or self.rag_settings).retrieval_config()

        if retrieval.bm25_enabled:
            return await self._bm25_search(
                query, user_id, knowledge_base_id, top_k, retrieval
            )

        return await self._keyword_chunk_search_naive(
            query, user_id, knowledge_base_id, top_k
        )

    async def _bm25_search(
        self,
        query: str,
        user_id: str | None,
        knowledge_base_id: str,
        top_k: int,
        retrieval,
    ) -> list[RankedChunk]:
        from beanie.operators import In
        from app.knowledge.bm25 import bm25_index as _bm25
        from app.mongo.documents.knowledge import Document, DocumentChunk

        try:
            scored = await _bm25.search(
                query=query,
                kb_id=knowledge_base_id,
                top_k=top_k,
                k1=retrieval.bm25_k1,
                b=retrieval.bm25_b,
            )
            if not scored:
                return []

            chunk_ids = [cid for _, cid in scored]
            score_map = {cid: s for s, cid in scored}

            chunks = await DocumentChunk.find(In(DocumentChunk.id, chunk_ids)).to_list()
            chunk_map = {c.id: c for c in chunks}
            doc_ids = list({c.document_id for c in chunks})
            docs = await Document.find(In(Document.id, doc_ids)).to_list() if doc_ids else []
            titles = {d.id: d.title for d in docs}

            ranked: list[RankedChunk] = []
            for _, chunk_id in scored:
                chunk_row = chunk_map.get(chunk_id)
                if chunk_row is None:
                    continue
                score = score_map.get(chunk_id, 0.0)
                ranked.append(
                    RankedChunk(
                        document_id=chunk_row.document_id,
                        knowledge_base_id=chunk_row.knowledge_base_id,
                        chunk_index=chunk_row.chunk_index,
                        content=chunk_row.content,
                        title=titles.get(chunk_row.document_id) or "Untitled",
                        keyword_score=score,
                        fused_score=score,
                    )
                )
            return ranked
        except Exception as e:
            logger.warning(f"BM25 search failed, falling back to naive: {e}")
            return await self._keyword_chunk_search_naive(
                query, user_id, knowledge_base_id, top_k
            )

    async def _keyword_chunk_search_naive(
        self,
        query: str,
        user_id: str | None,
        knowledge_base_id: str | None,
        top_k: int,
    ) -> list[RankedChunk]:
        from beanie.operators import In
        from app.mongo.documents.knowledge import Document, DocumentChunk, KnowledgeBase

        query_terms = {
            t.lower()
            for t in query.split()
            if len(t) > 1
        }
        if not query_terms:
            query_terms = {query.lower()} if query.strip() else set()

        try:
            doc_criteria = [Document.status == "COMPLETED"]
            if knowledge_base_id:
                doc_criteria.append(Document.knowledge_base_id == knowledge_base_id)
            if user_id:
                kb_ids = [
                    k.id
                    for k in await KnowledgeBase.find(
                        KnowledgeBase.owner_user_id == user_id
                    ).to_list()
                ]
                doc_criteria.append(In(Document.knowledge_base_id, kb_ids))

            docs = await Document.find(*doc_criteria).to_list()
            title_map = {d.id: d.title for d in docs}
            doc_ids = list(title_map.keys())
            if not doc_ids:
                return []

            chunks = await DocumentChunk.find(
                In(DocumentChunk.document_id, doc_ids)
            ).limit(2500).to_list()

            scored: list[tuple[float, RankedChunk]] = []
            for chunk_row in chunks:
                content_lower = (chunk_row.content or "").lower()
                hits = sum(1 for t in query_terms if t in content_lower)
                if hits == 0:
                    continue
                score = hits / max(len(query_terms), 1)
                scored.append(
                    (
                        score,
                        RankedChunk(
                            document_id=chunk_row.document_id,
                            knowledge_base_id=chunk_row.knowledge_base_id,
                            chunk_index=chunk_row.chunk_index,
                            content=chunk_row.content,
                            title=title_map.get(chunk_row.document_id) or "Untitled",
                            keyword_score=score,
                            fused_score=score,
                        ),
                    )
                )

            scored.sort(key=lambda x: x[0], reverse=True)
            return [item for _, item in scored[:top_k]]
        except Exception as e:
            logger.error(f"Keyword chunk search failed: {e}")
            return await self._legacy_document_keyword_search(
                query, user_id, knowledge_base_id, top_k
            )

    async def _legacy_document_keyword_search(
        self,
        query: str,
        user_id: str | None,
        knowledge_base_id: str | None,
        top_k: int,
    ) -> list[RankedChunk]:
        """Fallback when document_chunks table is empty."""
        from beanie.operators import In
        from app.mongo.documents.knowledge import Document, KnowledgeBase

        query_terms = set(query.lower().split())
        try:
            criteria = [Document.status == "COMPLETED"]
            if knowledge_base_id:
                criteria.append(Document.knowledge_base_id == knowledge_base_id)
            if user_id:
                kb_ids = [
                    k.id
                    for k in await KnowledgeBase.find(
                        KnowledgeBase.owner_user_id == user_id
                    ).to_list()
                ]
                criteria.append(In(Document.knowledge_base_id, kb_ids))

            docs = await Document.find(*criteria).to_list()
            ranked: list[RankedChunk] = []
            for doc in docs:
                content_lower = (doc.content or "").lower()
                hits = sum(
                    1
                    for t in query_terms
                    if t in content_lower
                    or t in (doc.title or "").lower()
                )
                if hits > 0:
                    score = hits / max(len(query_terms), 1)
                    ranked.append(
                        RankedChunk(
                            document_id=doc.id,
                            knowledge_base_id=doc.knowledge_base_id,
                            chunk_index=0,
                            content=doc.content or "",
                            title=doc.title or "Untitled",
                            keyword_score=score,
                            fused_score=score,
                        )
                    )
            ranked.sort(key=lambda c: c.keyword_score, reverse=True)
            return ranked[:top_k]
        except Exception as e:
            logger.error(f"Legacy keyword search failed: {e}")
            return []

    async def _enrich_with_parent_context(
        self, chunks: list[RankedChunk]
    ) -> list[RankedChunk]:
        """Replace child chunk content with parent context where available."""
        if not chunks:
            return chunks

        try:
            from app.mongo.documents.knowledge import DocumentChunk

            # Mongo cutover: no single OR-based JOIN query -- one lookup per
            # (document_id, chunk_index) pair. Chunk lists per turn are small
            # (top_k ~= 5-20), so this stays cheap.
            parent_map: dict[tuple[str, int], str] = {}
            for c in chunks:
                row = await DocumentChunk.find_one(
                    DocumentChunk.document_id == c.document_id,
                    DocumentChunk.chunk_index == c.chunk_index,
                )
                if row is not None and row.parent_content:
                    parent_map[(c.document_id, c.chunk_index)] = row.parent_content

            enriched = []
            for c in chunks:
                key = (c.document_id, c.chunk_index)
                if key in parent_map:
                    enriched.append(
                        RankedChunk(
                            document_id=c.document_id,
                            knowledge_base_id=c.knowledge_base_id,
                            chunk_index=c.chunk_index,
                            content=parent_map[key],
                            title=c.title,
                            vector_score=c.vector_score,
                            keyword_score=c.keyword_score,
                            fused_score=c.fused_score,
                            rerank_score=c.rerank_score,
                        )
                    )
                else:
                    enriched.append(c)
            return enriched
        except Exception as e:
            logger.warning(f"Parent context enrichment failed: {e}")
            return chunks

    def _to_response(
        self, chunks: list[RankedChunk], settings: KnowledgeBaseRagSettings
    ) -> SearchResponse:
        results = [
            SearchResult(
                document_id=c.document_id,
                title=c.title,
                content=c.content,
                score=round(c.final_score, 4),
                knowledge_base_id=c.knowledge_base_id,
                chunk_index=c.chunk_index,
                retrieval_mode=settings.retrieval_mode,
            )
            for c in chunks
        ]
        return SearchResponse(results=results, total=len(results))

    async def augment_prompt(
        self,
        query: str,
        user_id: str | None = None,
        knowledge_base_id: str | None = None,
    ) -> str | None:
        search_results = await self.search(
            query=query,
            user_id=user_id,
            knowledge_base_id=knowledge_base_id,
            top_k=3,
        )

        if not search_results.results:
            return None

        context_parts = []
        for r in search_results.results:
            context_parts.append(
                f"[Source: {r.title}] (relevance: {r.score:.2f})\n{r.content}"
            )

        return "\n\n".join(context_parts)
