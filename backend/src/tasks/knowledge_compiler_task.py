"""
Knowledge Compiler Celery Background Tasks

Handles auto-generation of wiki articles from knowledge base documents.
Part of the Knowledge Autopilot module.
"""

import logging
from datetime import datetime, UTC

from celery import shared_task

from src.models_mongo.wiki_article import WikiArticle, WikiCompilationJob

logger = logging.getLogger(__name__)


@shared_task(name="knowledge.compile_single_knowledge_wiki", bind=True, max_retries=3)
def compile_single_knowledge_wiki(self, kb_id: int, tenant_id: str, llm_config_id: str | None = None):
    """
    Compile wiki articles for a single knowledge base.
    
    This task:
    1. Creates a compilation job record
    2. Fetches all documents from the knowledge base
    3. Uses LLM to generate wiki articles from documents
    4. Updates the compilation job with results
    
    Args:
        kb_id: Knowledge base ID to compile
        tenant_id: Tenant ID (for multi-tenancy)
        llm_config_id: Optional LLM configuration to use
        
    Returns:
        dict: Compilation result with status and article counts
    """
    import asyncio

    async def _compile():
        try:
            logger.info(f"Starting wiki compilation for knowledge base {kb_id}")

            # Create compilation job
            job = WikiCompilationJob(
                tenant_id=tenant_id,
                knowledge_base_id=kb_id,
                status="running",
                started_at=datetime.now(UTC)
            )
            await job.insert()

            try:
                # TODO: Implement actual wiki compilation logic
                # This would involve:
                # 1. Fetching documents from the knowledge base
                # 2. Analyzing documents to identify topics/categories
                # 3. Using LLM to generate wiki articles
                # 4. Creating/updating WikiArticle records
                # 5. Building cross-references between articles

                # For now, just log the action
                logger.info(
                    f"Wiki compilation started for KB {kb_id} "
                    f"(job {job.id}, llm_config={llm_config_id})"
                )

                # Placeholder: Mark job as completed
                job.status = "completed"
                job.completed_at = datetime.now(UTC)
                job.articles_created = 0
                job.articles_updated = 0
                job.compilation_metadata = {
                    "llm_config_id": llm_config_id,
                    "started_at": job.started_at.isoformat(),
                    "completed_at": job.completed_at.isoformat()
                }

                await job.save()

                logger.info(f"Wiki compilation completed for KB {kb_id} (job {job.id})")

                return {
                    "status": "completed",
                    "job_id": str(job.id),
                    "articles_created": job.articles_created,
                    "articles_updated": job.articles_updated
                }

            except Exception as e:
                logger.error(f"Error during wiki compilation: {e}", exc_info=True)

                # Mark job as failed
                job.status = "failed"
                job.completed_at = datetime.now(UTC)
                job.errors = [{"error": str(e), "timestamp": datetime.now(UTC).isoformat()}]
                await job.save()

                raise

        except Exception as e:
            logger.error(f"Error in compile_single_knowledge_wiki: {e}", exc_info=True)
            raise

    # Run async function
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_compile())


@shared_task(name="knowledge.refresh_stale_articles", bind=True)
def refresh_stale_articles(self):
    """
    Refresh wiki articles that have become stale.
    
    Runs periodically via Celery Beat to check for articles
    whose source documents have been updated.
    
    Returns:
        dict: Summary with refreshed_count
    """
    import asyncio

    async def _refresh():
        try:
            # Find articles marked as stale
            stale_articles = await WikiArticle.find(
                WikiArticle.status == "stale"
            ).limit(50).to_list()  # Process batch of 50

            if not stale_articles:
                logger.debug("No stale articles found")
                return {"refreshed_count": 0}

            refreshed_count = 0

            for article in stale_articles:
                try:
                    # TODO: Implement article refresh logic
                    # This would re-generate the article from updated source documents

                    logger.info(f"Refreshing stale article: {article.id} ({article.title})")

                    # For now, just reset staleness
                    article.staleness_score = 0.0
                    article.status = "published"
                    article.last_compiled_at = datetime.now(UTC)
                    await article.save()

                    refreshed_count += 1

                except Exception as e:
                    logger.error(f"Error refreshing article {article.id}: {e}", exc_info=True)

            logger.info(f"Refreshed {refreshed_count} stale articles")
            return {"refreshed_count": refreshed_count}

        except Exception as e:
            logger.error(f"Error in refresh_stale_articles: {e}", exc_info=True)
            raise

    # Run async function
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_refresh())
