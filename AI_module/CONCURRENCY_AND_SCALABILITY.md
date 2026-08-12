# Concurrency & Scalability

How this module (the Bot Engine) handles simultaneous conversations — what's
verified from the code, what's genuinely unknown, and what to check before
relying on a specific capacity number in production.

## TL;DR

- **Yes, the module is asynchronous end-to-end** — every layer of the message
  pipeline (API → database → LLM provider → Engine Room) uses non-blocking
  async I/O, not synchronous/threaded code.
- **It can serve many simultaneous users on the same bot concurrently.**
  Different conversations do not block each other anywhere in the code path
  that was checked.
- **There is no hard, code-imposed cap on concurrent users.** The practical
  ceiling comes from three external factors — the LLM provider's rate limits,
  Engine Room's own capacity, and running as a single process — not from this
  module's own architecture.
- **No real number is claimed here.** "How many concurrent users" is a load-test
  question, not a code-read question. This document gives the reasoning and
  the levers, not a fabricated figure.

---

## 1. What "asynchronous" means here, concretely

The entire request path for a chat message is built on Python's `asyncio` via
FastAPI, with every I/O-bound step using a non-blocking driver:

| Layer | Library / mechanism | Blocking? |
|---|---|---|
| Web framework | FastAPI, `async def` handlers throughout | No |
| Database | MongoDB via **Motor** (the async driver), not PyMongo | No |
| LLM calls | OpenAI/Anthropic/Google SDKs' **async streaming clients** | No |
| Engine Room (CRM/pricing/payments) | `httpx.AsyncClient` | No |
| Queueing/notifications | Redis (async client) | No |

Because every wait (a database round trip, an LLM token stream, an HTTP call
to Engine Room) is an `await`, the single event loop is free to work on
**other users' requests** while any one request is waiting on I/O. This is
the standard model for how a modern async Python web service reaches high
concurrency without needing a thread or process per connection.

### Evidence this isn't just "async in name only"

A codebase can claim to be async and still have a hidden serialization point
(a global lock held too long, a synchronous call slipped into an async
function, etc.). This was checked directly rather than assumed:

- **`app/services/debounce_service.py`** has one module-level `asyncio.Lock()`
  guarding the "which message in a burst should actually fire" bookkeeping.
  It is only held for the two tiny dictionary read/writes around the actual
  wait — the `await asyncio.sleep(window_seconds)` (the real delay, 2+
  seconds) happens **outside** the lock. This means many different
  conversations can all be sleeping through their own debounce windows at
  the same time without blocking each other. If this lock were instead held
  across the sleep, the entire service would effectively process one message
  at a time — it isn't.
- No other cross-conversation lock, global mutex, or synchronous blocking
  call was found in the message-processing path
  (`bot/engine.py::process_message`, `bot/full_script_engine.py::
  process_full_script_turn`).

---

## 2. What actually limits how many users can be served at once

None of the following are bugs — they're the real, external constraints that
determine capacity, in the order they're likely to bite first.

### 2.1 The LLM provider's own rate limits (most likely first bottleneck)

Every conversational turn makes at least one call to the configured LLM
provider (OpenAI, Anthropic, etc.), often two rounds when tool calls are
involved (e.g. a pricing lookup, then the reply). These calls are billed and
rate-limited **by the provider**, against the account's API key and pricing
tier — requests per minute (RPM) and tokens per minute (TPM). This module has
no control over that ceiling; it will be reached before this module's own
code becomes the limiting factor, for any account below a high-volume tier.

**Action if this matters:** check the current OpenAI (or other provider)
account's rate-limit tier, and size expected concurrent conversations against
it — not against anything in this codebase.

### 2.2 Engine Room's own capacity and latency

Every pricing lookup, payment-link creation, instalment call, and order
creation is a live call to Engine Room's backend. Its latency and concurrency
ceiling are entirely outside this module. During this session's own testing,
Engine Room's real backend was observed to be occasionally slow or to return
transient errors under back-to-back testing — a preview of what real
concurrent load would encounter.

### 2.3 Single process, single event loop

The Docker image's start command is:

```
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "3001"]
```

No `--workers N` flag — this runs as **one Python process**. Async
concurrency inside one process handles many simultaneous I/O-bound requests
well (which is most of what this workload is), but:

- It uses only one CPU core. Any CPU-bound work in the request path (JSON
  parsing, regex matching, building the system prompt string, etc.) briefly
  blocks the entire event loop for every other in-flight conversation while
  it runs. For this codebase that work is small and fast, but it is not zero.
- There's no process-level redundancy — a crash or a slow synchronous
  operation anywhere in the code stalls every conversation at once, not just
  one.

**Action if this matters:** run multiple worker processes (`uvicorn ...
--workers N`) or multiple container replicas behind a load balancer. See
§3 for what has to change first.

### 2.4 Database connection pool

MongoDB access goes through Motor with:

```python
mongodb_max_pool_size: int = 100
```

100 concurrent connections is generous for this workload (each turn is a
handful of small document reads/writes, not long-running queries) and is very
unlikely to be the binding constraint before §2.1–§2.3 are.

### 2.5 The rate-limit middleware — a throttle, not a capacity cap

`app/middleware/ratelimit.py` enforces a **per-client** token-bucket limit:

- Default: 60 requests / 60 seconds per client (keyed by IP, or IP+token if
  authenticated)
- `/api/widget/*` (the public chat widget): 300 requests / 60 seconds —
  raised from the shared default during this session, after normal widget
  polling plus test traffic was observed exhausting the tighter default and
  producing real `429` errors mid-conversation
- `/api/auth/login`: 5 requests / 60 seconds (unrelated to chat capacity)

This limits how fast **one** client can call the API — it does not cap the
**total number of different concurrent users**, since each distinct
client gets its own bucket. It only becomes a capacity issue if many real
users are unintentionally sharing one bucket key (e.g. all routed through one
shared corporate proxy IP).

---

## 3. The one real architectural caveat before scaling to multiple instances

Three pieces of state currently live in **process memory**, not in MongoDB or
Redis (even though Redis is already part of this stack):

| State | Where | What it does |
|---|---|---|
| Debounce "generation" counters | `debounce_service.py` module-level dict | Decides which message in a rapid burst is the "real" one to process |
| Rate-limit token buckets | `middleware/ratelimit.py`'s `RateLimiter._buckets` | Per-client request throttling |
| Full Script cache | `full_script_service.py`, keyed per `bot_id`, 300s TTL | Avoids re-fetching the same bot's script every turn |

All three are correct and efficient for **one process**. They become
**inconsistent across processes** the moment this runs as multiple workers or
multiple container replicas behind a load balancer:

- A user's messages could be debounced against a *different* worker's view of
  "how many messages just arrived," since each worker has its own counters.
- Rate limits become *per-instance* instead of global — a client could get
  3× the intended limit by being load-balanced across 3 replicas.
- Each replica would fetch and cache its own copy of the Full Script
  independently (mostly harmless — just redundant Engine Room calls — but
  worth knowing).

**None of this blocks running multiple replicas today** — the failure mode is
"slightly inconsistent debounce/rate-limit behavior across instances," not a
crash or data corruption (all conversation state itself lives in MongoDB,
which is already correctly shared). But if horizontal scaling is planned,
moving these three to Redis (already available in the stack) is the
straightforward fix, and should happen before relying on multi-instance
capacity numbers.

---

## 4. So — how many concurrent users, actually?

No number from this document should be treated as a benchmark. What can be
said with confidence:

- The architecture itself imposes **no artificial low ceiling**: no blocking
  global lock across conversations, a generous DB connection pool, and
  genuine async I/O at every layer that was inspected.
- The realistic ceiling, in order of how likely each is to be hit first, is:
  **LLM provider rate limits → Engine Room's capacity → single-process CPU
  headroom for request bursts.**
- Getting an actual number requires a **real load test** against a real
  deployment (real OpenAI tier, real or realistically-mocked Engine Room
  latency, real network conditions) — not a code review. This document should
  be read as "here's why the architecture won't be the bottleneck, and here's
  what to measure instead."

### Recommended next step, if a hard number is needed

1. Confirm the OpenAI (or other provider) account's actual RPM/TPM limits for
   the model in use.
2. Run a load test simulating N concurrent conversations (e.g. with `locust`
   or a simple async script) against a staging deployment, ramping N up until
   response latency degrades or errors appear.
3. Note which of §2.1–§2.4 is hit first — that tells you which lever to pull
   (upgrade the LLM tier, add worker processes, move in-process state to
   Redis per §3) to raise the ceiling further.
