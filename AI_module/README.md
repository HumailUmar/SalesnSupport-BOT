# AI Module ("Bot Engine") — README

Confidential — Internal Use Only

Module 1 of a three-module Multimodal AI Sales & Support Platform
(WhatsApp / App / Web Chat). This module owns the entire client-facing
conversation loop; Module 2 ("Engine Room") owns pricing/negotiation/CRM;
Module 3 is the Admin Panel. See `ARCHITECTURE.md` for the API contract
between this module and Engine Room.

## What This Module Does

- Receives client messages over WhatsApp (Cloud API) — plus a growing set of
  other channel adapters (Telegram, Slack, LINE, DingTalk, WeChat, web widget).
- Detects whether a message needs **Sales** or **Support** handling per
  message (`services/mode_detector.py`).
- Keeps a rolling conversation memory + summary per client per product
  (`services/memory_service.py`), so replies stay context-aware without
  replaying the entire history to the LLM every turn.
- Matches Support queries against a per-product **Question Bank** (40
  scripted scenarios) and returns the exact configured response/action
  instead of a freelanced LLM answer (`services/question_bank_service.py`).
- Identifies which of a client's active orders a Support conversation
  concerns (`services/order_identifier.py`), and hands Sales queries off to
  Engine Room's pricing/negotiation engine via a CRM bridge client
  (`services/crm_client.py`) — this module never talks to the CRM directly.
- Detects escalation triggers (refund/cancellation, aggression, explicit
  human request) and silences the bot until a human releases the
  conversation (`services/escalation_service.py`).
- Transcribes voice notes (STT) and reads shared files/images for their text
  content, gated per-product behind feature flags.
- Detects client language (Arabic/English/mixed) and replies in kind while
  keeping the stored conversation history in English
  (`services/language_detector.py`).
- Adds human-like typing delays ("mimicry") based on the client's own
  recent messaging pace (`services/mimicry_service.py`).
- Dedupes retried webhook deliveries and debounces rapid-fire message bursts
  into a single reply cycle (`services/dedupe_service.py`,
  `services/debounce_service.py`).

Full phase-by-phase build history (what was reconstructed vs. newly built,
and why) is in `CLAUDE.md` and the `PHASE_*_REPORT.md` files.

## Tech Stack

- **Python 3.11** (pinned — see [Requirements](#requirements) for why)
- **FastAPI** (async) + **Uvicorn**
- **MongoDB Atlas** via **Motor** (async driver) + **Beanie** (ODM) — the
  app's real runtime database (see [Database](#database) below)
- **Pydantic v2** + **pydantic-settings** (config from `.env`)
- **Redis 7** — rate limiting / session state
- **httpx** — outbound calls to Engine Room's CRM bridge and channel APIs
- **APScheduler** — proactive/scheduled messaging
- **Loguru** — logging
- **LLM providers** — 4 documented/supported: **OpenAI**, **Anthropic
  (Claude)**, **Google (Gemini)**, **Groq**. Anthropic and Gemini SDKs are
  lazy-imported optional extras (`app/bot/provider.py`) so the app boots fine
  without them installed if unused. (Other OpenAI-compatible endpoints —
  Ollama, DeepSeek, etc. — remain selectable per AI Config with their own
  key/base URL; they just don't get a blanket `.env` fallback key. See
  [LLM Setup](#llm-setup--which-key-actually-makes-it-run) below.)
- **python-jose** + **bcrypt** — internal JWT auth
- **pytest** + **pytest-asyncio** — test suite (runs against a fresh,
  randomly-named MongoDB database per test via Beanie, independent of the
  real Atlas cluster — see `tests/conftest.py`)
- **Docker / Docker Compose** — the supported way to run and develop this
  project (see below)

## Database

**MongoDB Atlas is the only database this project actually creates/uses.**
There is no local database container in `docker-compose.yml` — the `app`
service connects directly to the real Atlas cluster configured via
`MONGODB_URI`/`MONGODB_DATABASE` in `.env` (an existing Atlas connection
string, shared with Engine Room's own collections in the same database —
see `ARCHITECTURE.md` §4). Nothing else is required to boot the app —
Milvus (vector store for RAG) exists as optional code but is **disabled by
default** (`MILVUS_ENABLED=false`), and no other database engine is used
anywhere in the running app.

Schema management is **not Alembic, and there's no separate migration
step**: `app/mongo/client.py::init_mongo()` calls Beanie's `init_beanie()`
on startup, which creates every collection and its declared indexes
directly against Atlas if they don't already exist — idempotent, safe to
run repeatedly, and purely additive (never drops/alters anything).

**Legacy note:** `app/models/*.py` (SQLAlchemy models), `app/core/
database.py`, and `app/core/migrations.py` are still present on disk but
**not used by the running app at all** — kept only because
`scripts/migrate_mysql_to_mongo.py` (the one-time real-data migration
script, not yet run for real) still reads from them as its MySQL-side
source. `DATABASE_URL` in `.env` is likewise only for that script's sake.

## Requirements

- **Docker Desktop** (with Docker Compose) — this is the only supported way
  to run the project. Local Python is often too new (3.13+) for some pinned
  dependencies (`faster-whisper`, etc.), so development and execution
  happen inside the `python:3.11-slim`-based container defined by the
  `Dockerfile`, not a local virtualenv.
- A reachable **MongoDB Atlas** cluster (or any MongoDB instance) —
  `MONGODB_URI`/`MONGODB_DATABASE` in `.env`. This is the one thing Docker
  Compose does *not* provision for you, since it's a real managed database,
  not a disposable local container.
- That's it otherwise — Redis and all Python dependencies are provisioned
  by Docker Compose. You do not need Redis or Python installed locally.

## Quick Start (Docker)

```bash
# 1. From the project root, create your .env from the template
cp .env.example .env
# Fill in MONGODB_URI/MONGODB_DATABASE (your Atlas connection string) and at
# minimum one LLM key (e.g. OPENAI_API_KEY). If you have real WhatsApp
# credentials, also set WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID. Everything
# else has a working default for local development. See "LLM Setup" and
# "WhatsApp Setup" below — an env key alone is necessary but not sufficient
# for either one.

# 2. Build and start the app (creates every Mongo collection + index it
#    needs, and the default admin user, automatically on startup -- no
#    manual migration/seed step needed). Redis is started automatically too
#    since app depends on it.
docker compose up -d --build app

# 3. Tail logs / confirm it's healthy
docker compose logs -f app
curl http://localhost:3001/api/health
```

Or, to bring up every service in one shot:

```bash
docker compose up -d --build
```

The API is then available at `http://localhost:3001` (Swagger UI at
`http://localhost:3001/docs`). A default admin user is bootstrapped on first
startup — see `ADMIN_USERNAME` / `ADMIN_PASSWORD` in `.env.example`
(`admin` / `admin123` unless you change them; **change these before any
real deployment** — the app refuses to start in `ENVIRONMENT=production`
with the default password still set).

**Stop everything:**
```bash
docker compose down            # stop containers, keep local volumes (skills/tenants); uploads live in ./app/uploads
docker compose down -v         # also wipe those local volumes
```

Nothing here touches Atlas — stopping/removing containers only affects this
machine's `app`/`redis` containers and their local volumes, never the real
database.

### Docker images

| Service | Image | Notes |
|---|---|---|
| `redis` | `redis:7-alpine` (pulled from Docker Hub) | Container name: `<compose-project>-redis-1` |
| `app` | built locally from `Dockerfile` (base: `python:3.11-slim`), tagged `<compose-project>-app` | Container name: `<compose-project>-app-1` |

`<compose-project>` is auto-derived by Docker Compose from the folder name
you cloned this repo into (e.g. cloning into a folder that sanitizes to
`salesnsupportbot-reuseableaipart` produces
`salesnsupportbot-reuseableaipart-app`, etc.) — run `docker compose ps` after
starting to see the exact names on your machine. Set `COMPOSE_PROJECT_NAME`
or add a top-level `name:` key to `docker-compose.yml` if you want a fixed
name regardless of folder.

### Inspecting the database directly

Use `mongosh` (or MongoDB Compass) against the same `MONGODB_URI` in `.env`,
or from inside the running app container:
```bash
docker compose exec app python -c "
import asyncio
from app.core.config import settings
from motor.motor_asyncio import AsyncIOMotorClient

async def main():
    client = AsyncIOMotorClient(settings.mongodb_uri)
    db = client[settings.mongodb_database]
    print(await db.list_collection_names())

asyncio.run(main())
"
```

### Management CLI (optional — the app already does this automatically on startup)

Run inside the `app` container (or via `docker compose run --rm app ...`):
```bash
python -m app.cli db init      # sync every Mongo collection + index (init_beanie)
python -m app.cli db migrate   # same as init -- no separate Mongo migration step exists
python -m app.cli db seed      # create the default admin user if missing
python -m app.cli db seed-demo # seed a demo AIConfig/CustomerConfig/Question Bank (see CLAUDE.md)
python -m app.cli run          # uvicorn — same as the container's default CMD
python -m app.cli worker       # start the independent scheduler process
```

## LLM Setup — which key actually makes it run?

**Setting an API key in `.env` alone does not make the bot reply.** There
are two independent pieces, and both are required:

1. **An AI Config row** — created via `POST /api/agent/ai-configs` (or the
   admin panel), specifying `provider` (`openai` / `anthropic` / `google` /
   `groq` / others) and `model`. At least one AI Config must exist and be
   usable (marked `is_default`, or bound to a product's `CustomerConfig.
   ai_config_id`) before any conversation gets an AI reply — nothing is
   auto-created on first startup (unlike the admin user, which is).
2. **A usable API key** for that AI Config — either set directly on the AI
   Config row itself (`api_key` field, via the same endpoint), *or* left
   blank and resolved from the matching `.env` variable at request time
   (`app/services/llm_credentials.py::resolve_api_key`):

   | AI Config `provider` | Falls back to this `.env` var |
   |---|---|
   | `openai` | `OPENAI_API_KEY` |
   | `anthropic` | `ANTHROPIC_API_KEY` |
   | `google` | `GOOGLE_API_KEY` |
   | `groq` | `GROQ_API_KEY` |

   So: an env key with **no** AI Config → nothing happens (there's no
   provider/model selected to use it with). An AI Config with **no** key
   anywhere → `bot/provider.py` raises/returns an auth error at reply time.
   Both together → it works.

Other OpenAI-compatible endpoints (Ollama, DeepSeek, Moonshot, Zhipu,
SiliconFlow, Together, or any custom OpenAI-compatible URL) remain fully
usable — `app/bot/provider.py`'s provider factory still supports them — you
just set that AI Config's own `api_key`/`api_base` directly since they don't
get one of the four blanket `.env` fallback keys above.

## WhatsApp Setup

Same two-piece shape as LLM Setup:

1. **A Channel row** (`channel_type="whatsapp"`, created via `POST /api/
   channels` / the admin panel) whose `config.customer_id` points at the
   product (`CustomerConfig`) this WhatsApp number should talk as. This is
   the one piece that **cannot** come from `.env` — it's the per-tenant
   routing key that lets one deployment serve multiple products/personas,
   so Docker Compose alone never creates it for you.
2. **Credentials** — `access_token`, `phone_number_id` (required to send
   messages/download media), and optionally `verify_token` (Meta's webhook
   handshake) / `app_secret` (`X-Hub-Signature-256` verification). Each can
   be set either directly on that Channel's own `config` JSON, *or* left out
   and resolved from `.env` at request time:

   | Channel `config` key | Falls back to this `.env` var |
   |---|---|
   | `access_token` | `WHATSAPP_TOKEN` |
   | `phone_number_id` | `WHATSAPP_PHONE_NUMBER_ID` |
   | `verify_token` | `WHATSAPP_VERIFY_TOKEN` |
   | `app_secret` | `WHATSAPP_APP_SECRET` |

A Channel's own `config` value always wins when set; `.env` only fills in
what that channel doesn't already carry. So for a single-tenant deployment,
you can create one Channel row with just `config: {"customer_id": "..."}`
and put the real WhatsApp credentials in `.env` — no need to duplicate them
into the Channel config too.

## Testing

The test suite runs against **one shared MongoDB test database**, set up once
per run and dropped at the end — `tests/conftest.py` creates every collection
+ index exactly once, then each test just gets a cheap rebind + a parallel
clear for isolation. **Defaults to a local disposable Mongo container** so the
full 264-test suite runs in ~1-2 minutes (measured: 88s):
```bash
docker run -d --name mchat-test-mongo -p 27018:27017 mongo:7   # once, leave it running
```
The fixture auto-detects whether it's running inside Docker and connects via
`host.docker.internal:27018` in that case (since `localhost:27018` inside the
`app` container isn't the host's `localhost`). Set `TEST_MONGODB_URI` to the
real Atlas connection string (from `.env`) if you actually want to verify
against the real cluster instead — real network round trips make the same
run take ~13-14 minutes (measured), so that's an explicit opt-in, not the
default. All 9 build phases plus the TRD compliance pass and sales/payment
flow (264 tests total) live under `tests/`.

**Run everything with one command** (this is the simplest option — a single
file that calls every phase's test file for you):

```powershell
docker compose run --rm -v "${PWD}/tests:/srv/app/tests" -v "${PWD}/app:/srv/app/app" `
  -v "${PWD}/pyproject.toml:/srv/app/pyproject.toml" `
  app sh -c "pip install -q -e '.[test]' && python tests/all_phases_test.py"
```

(Run from PowerShell — the `${PWD}` bind mounts have been observed to only
resolve correctly from PowerShell on Windows, not every Bash-like shell. On
macOS/Linux `bash`/`zsh`, the equivalent single-line form works fine:)

```bash
docker compose run --rm -v "${PWD}/tests:/srv/app/tests" -v "${PWD}/app:/srv/app/app" -v "${PWD}/pyproject.toml:/srv/app/pyproject.toml" app sh -c "pip install -q -e '.[test]' && python tests/all_phases_test.py"
```

Or run pytest directly against everything (same effect, `-v` for verbose output):
```bash
docker compose run --rm -v "${PWD}/tests:/srv/app/tests" -v "${PWD}/app:/srv/app/app" -v "${PWD}/pyproject.toml:/srv/app/pyproject.toml" app sh -c "pip install -q -e '.[test]' && python -m pytest tests/ -v"
```

What's covered: all 40 Question Bank scenarios, the full mode-detection
matrix (sales vs. support), escalation trigger/silence/release/resume,
message-id dedupe, debounce batching, unsupported-message handling, and
multi-product isolation — run both per-phase and together end-to-end in
`tests/test_phase8_integration.py`. See `PHASE_8_REPORT.md` for the
full signed-off pass/fail report.

## Demo Chat (Streamlit)

`streamlit_app.py` is a standalone chat UI that calls
`POST /api/widget/{customer_id}/chat` — the exact same reply pipeline a
real WhatsApp message goes through, with no WhatsApp number or real Engine
Room deployment needed. See `scenario.md` for guided test scripts (sales
negotiation/payment flow, support order lookup, escalation).

**Prerequisites** (once `docker compose up -d --build app` is running):
```bash
docker compose up -d --build mock-engine-room     # sample clients/orders for support-mode lookups
docker compose exec app python -m app.cli db seed-demo   # demo AI config + product + all 40 Question Bank scenarios
```

**Option A — run on the host** (simplest if you have Python available outside Docker):
```bash
pip install streamlit requests
python -m streamlit run streamlit_app.py
```
Use `python -m streamlit run ...`, not the bare `streamlit run ...` command
— on Windows/PowerShell the bare command frequently isn't on `PATH` even
after a successful `pip install` (its install location depends on which
Python/pip resolved the install), while `python -m streamlit` always works
since it's the same Python interpreter that just installed the package.
Leave the sidebar's "Backend URL" at its default `http://localhost:3001`.

**Option B — run inside Docker** (no local Python/pip needed at all):
```powershell
docker compose run --rm -p 8501:8501 -v "${PWD}/streamlit_app.py:/srv/app/streamlit_app.py" `
  app sh -c "pip install -q 'streamlit==1.39.0' requests && streamlit run streamlit_app.py --server.address 0.0.0.0 --server.headless true"
```
(macOS/Linux `bash`/`zsh`, same command on one line:)
```bash
docker compose run --rm -p 8501:8501 -v "${PWD}/streamlit_app.py:/srv/app/streamlit_app.py" app sh -c "pip install -q 'streamlit==1.39.0' requests && streamlit run streamlit_app.py --server.address 0.0.0.0 --server.headless true"
```
Then open `http://localhost:8501` in your browser. **Pin `streamlit==1.39.0`
specifically** — latest Streamlit (1.40+) requires a newer Starlette than
this project's pinned `starlette>=0.40,<0.41` (needed for FastAPI
compatibility) and fails on import with
`ImportError: cannot import name 'DEFAULT_EXCLUDED_CONTENT_TYPES'`; 1.39.0
is the newest version confirmed to import and serve cleanly against this
project's pins.

> **File upload (TRD §4.5) needs Streamlit >= 1.43** — the paperclip in the
> message box is `st.chat_input(accept_file="multiple")`, which 1.39 does not
> have. So **Option B cannot exercise file upload**: the app detects this and
> shows a warning, and typing still works. Use Option A (on the host, any
> current Streamlit) to test uploads. Several files can be picked in one
> submit; they are sent as **one turn** and get **one** reply, because a
> client's single enquiry is often split across a brief, a screenshot of the
> deadline and an enrolment letter.

In the sidebar, change **"Backend URL" to `http://app:3001`**
(not `localhost`) — inside this container, `app` is the Docker Compose
service's own hostname on the shared network; `localhost` would mean the
Streamlit container itself, not the API.

### Testing a specific Engine Room bot through this UI

By default the demo drives the seeded demo product, which is **not linked to
any Engine Room bot** — so every record a demo conversation creates over there
(CRM client/order, negotiation state, payment, instalment plan) lands untagged,
and Engine Room shows untagged records under *every* bot's workspace. To test
one bot end to end, drive that bot's own product instead:

```bash
python -m app.cli diag bot-scoping        # list products, their engine_room_bot_id, conversation counts
```
Then either open the demo at `http://localhost:8501/?product=<customer_config_id>`
(or set `MCHAT_CUSTOMER_CONFIG_ID`) to drive the linked product, or link the
demo product itself:
```bash
python -m app.cli db link-bot --product 00000000-0000-0000-0000-000000000001 --bot <engine_room_bot_id>
```
`diag bot-scoping --conversation <id>` resolves an existing conversation to the
config that handled it — the fastest way to check why a conversation's records
came out untagged.

## How This Connects to Engine Room (Module 2)

See `ARCHITECTURE.md` for the full API contract. In short: this module calls
Engine Room for pricing/negotiation/CRM data; Engine Room calls this module
to push proactive/follow-up messages and to release an escalated
conversation back to the bot. Until a real Engine Room deployment exists,
`tests/mocks/engine_room.py` stands in for it (also runnable standalone via
`uvicorn tests.mocks.engine_room:app --port 9100` for manual cross-repo
testing).

## Further Reading

- `ARCHITECTURE.md` — API contract with Engine Room, config-driven product
  model, escalation sequence
- `STRUCTURE_ai_module.md` — reusable-vs-new breakdown of every folder
- `CLAUDE.md` — full build history, phase-by-phase, with design rationale
- `PHASE_0B_REPORT.md` through `PHASE_8_REPORT.md` — per-phase implementation
  and verification reports
