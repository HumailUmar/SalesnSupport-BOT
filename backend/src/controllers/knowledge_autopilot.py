"""
Knowledge Autopilot Controller — Wiki generation and browsing endpoints.

Provides endpoints to enable autopilot on a knowledge base, trigger compilations,
browse wiki articles, and query the wiki graph.
"""

import logging
import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from src.middleware.auth_middleware import get_current_account, get_current_tenant_id
from src.models_mongo.knowledge_base import KnowledgeBase
from src.models_mongo.tenant import Account
from src.models_mongo.wiki_article import WikiArticle, WikiCompilationJob


class CompileRequest(BaseModel):
    llm_config_id: str | None = None


logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/knowledge-bases/{kb_id}/autopilot/llm-configs")
async def list_llm_configs_for_compilation(
    kb_id: str,
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    current_account: Account = Depends(get_current_account),
):
    """List all enabled LLM configs available for wiki compilation (across all tenant agents)."""
    from beanie.operators import In

    from src.models_mongo.agent import Agent
    from src.models_mongo.agent_llm_config import AgentLLMConfig

    # Mongo has no join — batch-load agents for this tenant, then their configs.
    agents = await Agent.find(Agent.tenant_id == str(tenant_id)).to_list()
    agent_names = {a.id: a.agent_name for a in agents}

    configs = await AgentLLMConfig.find(
        In(AgentLLMConfig.agent_id, list(agent_names.keys())),
        AgentLLMConfig.enabled == True,  # noqa: E712
    ).to_list()

    configs.sort(key=lambda c: (agent_names.get(c.agent_id, ""), c.name))

    return {
        "configs": [
            {
                "id": str(c.id),
                "name": c.name,
                "provider": c.provider,
                "model_name": c.model_name,
                "agent_name": agent_names.get(c.agent_id),
            }
            for c in configs
        ]
    }


@router.post("/knowledge-bases/{kb_id}/autopilot/compile")
async def trigger_compilation(
    kb_id: str,
    body: CompileRequest = CompileRequest(),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    current_account: Account = Depends(get_current_account),
):
    """Trigger a manual wiki compilation for a knowledge base (runs as background Celery task)."""
    from src.tasks.knowledge_compiler_task import compile_single_knowledge_wiki

    kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")

    compile_single_knowledge_wiki.delay(kb_id, str(tenant_id), body.llm_config_id)

    return {"status": "queued", "message": "Compilation started in the background. Refresh the page in a moment."}


@router.get("/knowledge-bases/{kb_id}/wiki")
async def list_wiki_articles(
    kb_id: str,
    category: str | None = Query(None),
    status: str = Query("published"),
    limit: int = Query(100, ge=1, le=500),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    current_account: Account = Depends(get_current_account),
):
    """Browse wiki articles for a knowledge base."""
    conditions = [
        WikiArticle.knowledge_base_id == kb_id,
        WikiArticle.tenant_id == str(tenant_id),
        WikiArticle.status == status,
    ]
    if category:
        conditions.append(WikiArticle.category == category)

    articles = await WikiArticle.find(*conditions).sort(WikiArticle.title).limit(limit).to_list()

    # Group by category
    categories: dict[str, list] = {}
    for article in articles:
        cat = article.category or "general"
        if cat not in categories:
            categories[cat] = []
        categories[cat].append(_article_to_dict(article, include_content=False))

    return {
        "articles": [_article_to_dict(a, include_content=False) for a in articles],
        "categories": categories,
        "total": len(articles),
    }


@router.get("/knowledge-bases/{kb_id}/wiki/article/{slug}")
async def get_wiki_article(
    kb_id: str,
    slug: str,
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    current_account: Account = Depends(get_current_account),
):
    """Get a single wiki article by slug."""
    article = await WikiArticle.find_one(
        WikiArticle.knowledge_base_id == kb_id,
        WikiArticle.tenant_id == str(tenant_id),
        WikiArticle.slug == slug,
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    # Fetch linked articles for display
    from beanie.operators import In

    linked_ids = list(set((article.forward_links or []) + (article.backlinks or [])))
    linked_articles = []
    if linked_ids:
        linked_docs = await WikiArticle.find(In(WikiArticle.id, linked_ids)).to_list()
        linked_articles = [
            {"id": str(a.id), "title": a.title, "slug": a.slug, "category": a.category} for a in linked_docs
        ]

    data = _article_to_dict(article, include_content=True)
    data["linked_articles"] = linked_articles
    return data


@router.get("/knowledge-bases/{kb_id}/wiki/graph")
async def get_wiki_graph(
    kb_id: str,
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    current_account: Account = Depends(get_current_account),
):
    """Get article relationship graph data for visualization."""
    articles = await WikiArticle.find(
        WikiArticle.knowledge_base_id == kb_id,
        WikiArticle.tenant_id == str(tenant_id),
        WikiArticle.status == "published",
    ).to_list()

    nodes = []
    links = []

    for article in articles:
        nodes.append(
            {
                "id": str(article.id),
                "title": article.title,
                "slug": article.slug,
                "category": article.category,
                "staleness": article.staleness_score,
            }
        )

        for target_id in article.forward_links or []:
            links.append(
                {
                    "source": str(article.id),
                    "target": target_id,
                }
            )

    return {"nodes": nodes, "links": links}


@router.post("/knowledge-bases/{kb_id}/wiki/search")
async def search_wiki(
    kb_id: str,
    query: dict,
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    current_account: Account = Depends(get_current_account),
):
    """Search wiki articles by text."""
    from beanie.operators import Or, RegEx

    search_term = query.get("q", "").strip()
    if not search_term:
        raise HTTPException(status_code=400, detail="Search query required")

    # Case-insensitive substring search on title and content
    escaped = re.escape(search_term)
    articles = await WikiArticle.find(
        WikiArticle.knowledge_base_id == kb_id,
        WikiArticle.tenant_id == str(tenant_id),
        WikiArticle.status == "published",
        Or(RegEx(WikiArticle.title, escaped, "i"), RegEx(WikiArticle.content, escaped, "i")),
    ).limit(20).to_list()

    return {
        "results": [_article_to_dict(a, include_content=False) for a in articles],
        "total": len(articles),
    }


@router.get("/knowledge-bases/{kb_id}/autopilot/status")
async def get_autopilot_status(
    kb_id: str,
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    current_account: Account = Depends(get_current_account),
):
    """Get autopilot status including last compilation and article stats."""
    # Latest compilation job
    last_job = await (
        WikiCompilationJob.find(
            WikiCompilationJob.knowledge_base_id == kb_id,
            WikiCompilationJob.tenant_id == str(tenant_id),
        )
        .sort(-WikiCompilationJob.created_at)
        .first_or_none()
    )

    # Article stats + category counts via aggregation
    pipeline = [
        {
            "$match": {
                "knowledge_base_id": kb_id,
                "tenant_id": str(tenant_id),
                "status": "published",
            }
        },
        {
            "$group": {
                "_id": "$category",
                "count": {"$sum": 1},
                "avg_staleness": {"$avg": "$staleness_score"},
            }
        },
    ]
    rows = await WikiArticle.get_motor_collection().aggregate(pipeline).to_list(length=None)

    total_articles = sum(r["count"] for r in rows)
    if total_articles:
        avg_staleness = sum((r["avg_staleness"] or 0) * r["count"] for r in rows) / total_articles
    else:
        avg_staleness = 0.0
    category_counts = {(r["_id"] or "general"): r["count"] for r in rows}

    return {
        "total_articles": total_articles,
        "avg_staleness": round(avg_staleness, 2),
        "category_counts": category_counts,
        "last_compilation": {
            "id": str(last_job.id) if last_job else None,
            "status": last_job.status if last_job else None,
            "started_at": last_job.started_at.isoformat() if last_job and last_job.started_at else None,
            "completed_at": last_job.completed_at.isoformat() if last_job and last_job.completed_at else None,
            "articles_created": last_job.articles_created if last_job else 0,
            "articles_updated": last_job.articles_updated if last_job else 0,
        }
        if last_job
        else None,
    }


def _article_to_dict(article: WikiArticle, include_content: bool = True) -> dict[str, Any]:
    """Convert WikiArticle to API response dict."""
    data = {
        "id": str(article.id),
        "title": article.title,
        "slug": article.slug,
        "category": article.category,
        "summary": article.summary,
        "staleness_score": article.staleness_score,
        "status": article.status,
        "auto_generated": article.auto_generated,
        "source_documents": article.source_documents or [],
        "backlinks": article.backlinks or [],
        "forward_links": article.forward_links or [],
        "last_compiled_at": article.last_compiled_at.isoformat() if article.last_compiled_at else None,
        "created_at": article.created_at.isoformat() if article.created_at else None,
    }
    if include_content:
        data["content"] = article.content
    return data
