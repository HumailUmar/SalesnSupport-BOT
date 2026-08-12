"""MongoDB Atlas connection and Beanie ODM lifecycle management.

Target datastore for the unified schema described in UNIFIED_DATABASE_SCHEMA.md
(project root). Mirrors the lazy-initialization pattern used for the async
SQLAlchemy engine in src/core/database.py — a single Motor client is created on
first use and reused for the life of the process, disposed of on shutdown.

This module is additive: it runs alongside the existing PostgreSQL connection
during the migration. Nothing here removes or replaces src/core/database.py.
Call init_mongo_db() once at application startup (see src/main.py) to establish
the connection and register Beanie Document models before any query is made.
"""

import logging

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from src.config import settings

logger = logging.getLogger(__name__)

_mongo_client: AsyncIOMotorClient | None = None
_mongo_database: AsyncIOMotorDatabase | None = None

def get_mongo_client() -> AsyncIOMotorClient:
    """
    Get or create the global Motor client (lazy initialization).

    Returns:
        AsyncIOMotorClient: The global async MongoDB client instance.

    Raises:
        RuntimeError: If MONGODB_URI is not configured.
    """
    global _mongo_client
    if _mongo_client is None:
        if not settings.mongodb_uri:
            raise RuntimeError(
                "MONGODB_URI is not set. Add it to your .env file — see "
                ".env.example for the expected format."
            )
        _mongo_client = AsyncIOMotorClient(
            settings.mongodb_uri,
            minPoolSize=settings.mongodb_min_pool_size,
            maxPoolSize=settings.mongodb_max_pool_size,
            serverSelectionTimeoutMS=settings.mongodb_server_selection_timeout_ms,
            uuidRepresentation="standard")
    return _mongo_client

def get_mongo_database() -> AsyncIOMotorDatabase:
    """
    Get or create the global Motor database handle (lazy initialization).

    Returns:
        AsyncIOMotorDatabase: The database configured via MONGODB_DATABASE.
    """
    global _mongo_database
    if _mongo_database is None:
        _mongo_database = get_mongo_client()[settings.mongodb_database]
    return _mongo_database

async def init_mongo_db() -> None:
    """
    Initialize the MongoDB connection and register Beanie Document models.

    Call once during application startup (e.g. FastAPI lifespan/startup event),
    before any Beanie model is queried or written.

    Note:
        The Document model list is intentionally imported lazily inside this
        function to avoid import-time circular dependencies between
        src.models_mongo and src.core.
    """
    from beanie import init_beanie

    from src.models_mongo import ALL_MONGO_DOCUMENTS

    database = get_mongo_database()

    # Fail fast with a clear error rather than a generic timeout deep in a request.
    await database.client.admin.command("ping")
    logger.info("MongoDB Atlas connection established (database=%s)", settings.mongodb_database)

    await init_beanie(database=database, document_models=ALL_MONGO_DOCUMENTS)
    logger.info("Beanie initialized with %d document models", len(ALL_MONGO_DOCUMENTS))

async def close_mongo_db() -> None:
    """
    Close the Motor client and release its connection pool.

    Note:
        Call this when shutting down the application (mirrors close_async_db()
        for the SQLAlchemy engine).
    """
    global _mongo_client, _mongo_database
    if _mongo_client is not None:
        _mongo_client.close()
        _mongo_client = None
        _mongo_database = None
        logger.info("MongoDB Atlas connection closed")
