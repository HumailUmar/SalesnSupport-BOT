"""Shared pytest fixtures: isolated MongoDB test database + authenticated test client.

Deliberately does not trigger app.main's lifespan (init_mongo) directly, since that
binds Beanie to `settings.mongodb_database` (the real "sales_bot" Atlas database).
Defaults to a local disposable Mongo container instead --
`docker run -d --name mchat-test-mongo -p 27018:27017 mongo:7` -- so the full 264-test
suite runs in ~1-2 minutes (measured: 87.68s). Set TEST_MONGODB_URI to point at the
real Atlas cluster (e.g. `settings.mongodb_uri` from `.env`) when you actually want
to verify against it; real network round trips to a remote cluster make the same run
take ~13-14 minutes instead (measured: 819s), so that's an explicit opt-in, not the
default.

The default host name is `host.docker.internal` when running inside a container
(detected via `/.dockerenv`) -- tests are normally run via `docker compose run`
per this project's own convention (see CLAUDE.md), and `localhost:27018` inside
that container is *not* the same `localhost` as the host machine where
`mchat-test-mongo`'s port is actually published. Falls back to plain `localhost`
when not containerized (e.g. an ad-hoc host-side pytest run).

**Performance note:** index creation (`init_beanie()`) happens exactly ONCE for the
whole test run, not once per test, regardless of which Mongo target is used. An
earlier version of this fixture called `init_beanie()` (which creates every
collection + its indexes) AND dropped the whole database on every single test --
harmless-ish against a local container but still real overhead, and devastating
against the real Atlas cluster's network latency (a ~1-2 minute run became ~65
minutes there). Each test now gets a fresh, cheap (no I/O at construction) Motor
client rebound onto the same already-indexed collections via Beanie's
`Document.set_collection()`, then clears every collection's documents in parallel
(`asyncio.gather`) for isolation -- avoids both the repeated index creation and
serializing 31 collections' worth of round trips per test.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest
import pytest_asyncio
from beanie import init_beanie
from httpx import ASGITransport, AsyncClient
from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.core.security import create_access_token, get_password_hash
from app.main import app as fastapi_app
from app.mongo.documents import DOCUMENT_MODELS
from app.mongo.documents.user import User

def _default_test_mongo_host() -> str:
    return "host.docker.internal" if os.path.exists("/.dockerenv") else "localhost"


TEST_MONGO_URI = os.environ.get("TEST_MONGODB_URI") or f"mongodb://{_default_test_mongo_host()}:27018"

# Short (Atlas shared/free-tier clusters cap database names at 38 bytes), one per
# whole test run -- created lazily by the first test, dropped by the last.
_DB_NAME = f"t_{uuid.uuid4().hex[:16]}"
_schema_ready = False


async def _ensure_schema() -> None:
    """Create the test database's collections + indexes exactly once per run."""
    global _schema_ready
    if _schema_ready:
        return
    client = AsyncIOMotorClient(TEST_MONGO_URI)
    await init_beanie(database=client[_DB_NAME], document_models=DOCUMENT_MODELS)
    _schema_ready = True


@pytest_asyncio.fixture(autouse=True)
async def _reset_schema():
    await _ensure_schema()

    # Fresh Motor client per test (cheap -- no network I/O at construction), just
    # rebound onto the collections `_ensure_schema()` already indexed once.
    client = AsyncIOMotorClient(TEST_MONGO_URI)
    db = client[_DB_NAME]
    for model in DOCUMENT_MODELS:
        model.set_collection(db[model.get_collection_name()])

    await asyncio.gather(
        *(db[model.get_collection_name()].delete_many({}) for model in DOCUMENT_MODELS)
    )

    yield
    client.close()


def pytest_sessionfinish(session, exitstatus) -> None:  # noqa: ARG001
    """Drop the whole test database once, after the last test -- not per-test."""
    if not _schema_ready:
        return

    async def _cleanup() -> None:
        client = AsyncIOMotorClient(TEST_MONGO_URI)
        await client.drop_database(_DB_NAME)
        client.close()

    asyncio.run(_cleanup())


async def _make_user(username: str, role: str = "admin") -> User:
    user = User(
        username=username,
        password_hash=get_password_hash("test-password"),
        role=role,
    )
    await user.insert()
    return user


def _auth_headers(user: User) -> dict[str, str]:
    token = create_access_token({"sub": user.id})
    return {"Authorization": f"Bearer {token}"}


def engine_room_headers() -> dict[str, str]:
    """Auth for the Engine-Room-facing bridge endpoints (`/api/bot/*`).

    They authenticate with the shared internal key, NOT the admin JWT the
    `client` fixture sets by default -- and both live in the `Authorization`
    header, so the fixture's admin token reads as a wrong key and 401s. Pass
    this per-request (`headers=engine_room_headers()`) on bridge calls; it is
    empty when no key is configured, which is the dev/mock default."""
    key = (settings.engine_room_api_key or "").strip()
    return {"Authorization": f"Bearer {key}"} if key else {}


def satisfied_intake_fields() -> dict[str, object]:
    """Conversation fields that pre-satisfy the DSS Script S1/S2 gates.

    S1 ("identify new vs recurring before quoting any price") and S2
    ("before quoting any price, the agent must collect ... name, referral
    source, university, degree, nationality") now run ahead of every quote.
    A test whose subject is a LATER stage -- negotiation, gateway fallback,
    instalments, payment confirmation -- must establish that precondition,
    exactly as those same tests already pre-satisfy the deadline gate via
    ``_make_conversation(confirmed_deadline=...)``.

    Spread into a ``Conversation(...)`` constructor::

        Conversation(id=..., product_id=..., **satisfied_intake_fields())

    Tests that are ABOUT intake must not use this -- they need the gate live.
    """
    return {
        "client_type": "new",
        "client_type_asked": True,
        "client_name": "Test Client",
        "referral_source": "friend",
        "client_university": "Bolton",
        "client_degree": "MBA",
        "client_nationality": "UAE",
        "intake_fields_asked": ["name", "referral_source", "university", "degree", "nationality"],
    }


@pytest_asyncio.fixture
async def admin_user() -> User:
    return await _make_user("phase1-admin")


@pytest_asyncio.fixture
async def other_admin_user() -> User:
    return await _make_user("phase1-admin-2")


@pytest_asyncio.fixture
async def client(admin_user: User):
    transport = ASGITransport(app=fastapi_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        ac.headers.update(_auth_headers(admin_user))
        yield ac
