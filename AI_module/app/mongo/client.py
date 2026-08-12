"""Motor client + Beanie initialization for the MongoDB Atlas target.

Wired into `app/main.py`'s startup lifespan (`init_mongo()`/`close_mongo()`).
Also used standalone by `scripts/migrate_mysql_to_mongo.py` and by ad-hoc
verification scripts against a disposable local Mongo container during the
cutover.

Requires the optional `mongo` dependency group (`pip install -e .[mongo]`) —
`motor`/`beanie` are not part of the base install.
"""

from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorClient
from beanie import init_beanie

from app.core.config import settings
from app.mongo.documents import DOCUMENT_MODELS

_client: AsyncIOMotorClient | None = None


def get_mongo_client() -> AsyncIOMotorClient:
    """Lazily creates the Motor client. Raises loudly if MONGODB_URI is unset
    rather than falling back to a default — there is no sensible default
    Atlas connection string, unlike the local-dev MySQL default.

    Pool/timeout knobs are all configurable per environment (`.env`):
    `MONGODB_MIN_POOL_SIZE`/`MONGODB_MAX_POOL_SIZE` (default 0/100 — Atlas's
    own driver defaults) and `MONGODB_SERVER_SELECTION_TIMEOUT_MS` (default
    10000, i.e. 10s — long enough to ride out a transient Atlas blip without
    hanging a request indefinitely).
    """
    global _client
    if _client is None:
        if not settings.mongodb_uri:
            raise RuntimeError(
                "MONGODB_URI is not set. Add it to your local .env (see "
                ".env.example) — never hardcode a real Atlas connection "
                "string in source or commit it to the repo."
            )
        _client = AsyncIOMotorClient(
            settings.mongodb_uri,
            minPoolSize=settings.mongodb_min_pool_size,
            maxPoolSize=settings.mongodb_max_pool_size,
            serverSelectionTimeoutMS=settings.mongodb_server_selection_timeout_ms,
        )
    return _client


async def init_mongo() -> AsyncIOMotorClient:
    """Registers every AI Engine-owned + unified document model with Beanie.

    Idempotent — safe to call more than once (e.g. once per test module).
    """
    client = get_mongo_client()
    await init_beanie(
        database=client[settings.mongodb_database],
        document_models=DOCUMENT_MODELS,
    )
    return client


async def close_mongo() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None
