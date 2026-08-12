# Live Test Scenarios — DSS Sales Bot

Five complete, end-to-end runs against the **real** stack: real OpenAI, real
Atlas, the real Engine Room over ngrok. Nothing here is mocked. Between them
they exercise every section of `DSS_Sales_Bot_Script_v2.pdf` — §1 core rules,
S1 → S12 — plus the three business decisions that override the PDF (§0.4).

Each scenario is a full conversation from "hi" to a payment link (or to a
human), not a single-feature poke. Run them in order the first time; after
that any one can be run on its own with a fresh phone number.

---

## 0. Setup

### 0.1 Start it

```bash
docker compose up -d --build app          # API on :3001
python -m streamlit run streamlit_app.py  # chat UI on :8501
```

Engine Room is a teammate's service reached over ngrok — you do not start it.
Its URL is `ENGINE_ROOM_BASE_URL` in `.env`.

### 0.2 Check all three parts are live before you start

| Check | Command | Want |
|---|---|---|
| This module | `curl http://localhost:3001/api/health` | `"status":"healthy"`, `"database":"connected"` |
| Engine Room | `curl $ENGINE_ROOM_BASE_URL/health` | `"status":"healthy"` |
| Pricing loaded | see §0.5 | 11 rows |

If Engine Room is down, **every scenario below fails at the quote** and the
bot correctly says its pricing system isn't responding. That is not a bug on
this side — check `/health` before reporting anything.

### 0.3 Starting a conversation

Click **New Conversation**, enter a phone number, send the first message.
Client identity lives only in that dialog — there is no sidebar picker.

**Use a fresh number for every scenario.** The bot remembers a client across
conversations (S7), so a reused number carries the previous run's state and
you will not see S1/S2 again.

- A `+971…` number (or local `05x…`) ⇒ **UAE** pricing.
- Any other real country code ⇒ **International** pricing.
- The bot never asks for a region — it reads it from the number (S9/§4).

### 0.4 The three deliberate deviations from the PDF

Do **not** report these as bugs. They are business instructions that came
after the script was written, recorded in `SALES_BOT_IMPLEMENTATION.md` §0.3a:

| The PDF says | We do |
|---|---|
| S5: Meezan link sent first, Stripe as fallback | **Stripe first, Meezan on request/problem** |
| S4 stage 13: accept below break-even as a last resort | **Never below break-even.** Hold and keep negotiating — never hand a budget disagreement to a human |
| S5/S11: ask which gateway, ask full vs. instalment | **Neither question is ever asked.** Stripe + full payment are the defaults; an instalment plan appears only when the client asks |

### 0.5 The REAL pricing table right now

Verified live on 23 Jul 2026 (11 rows, all six price points populated). Every
number in the scenarios below comes from this table — if Engine Room reloads
its catalogue, re-check with:

```bash
curl -s -H "Authorization: Bearer <jwt>" \
  $ENGINE_ROOM_BASE_URL/api/v1/engine-room/pricing/rules | python -m json.tool
```

**UAE sheet**

| Task | University | Degree | Open | 2nd | 3rd | Disc1 | Disc2 | **Break-even** |
|---|---|---|---|---|---|---|---|---|
| Business Management Assignment | Leicester | BSc | 1200 | 1000 | 900 | 11% | 17% | **700** |
| Research Methods Assignment | Leicester | Masters | 1500 | 1300 | 1200 | 8% | 15% | **900** |
| Marketing Assignment | *any* | *any* | 900 | 800 | 700 | 7% | 14% | **550** |
| dba | *any* | *any* | 3000 | 2600 | 2300 | 7% | 13% | **1700** |
| Strategic Management | ARU | MBA | 2000 | 1800 | 1600 | 6% | 12% | **1300** |
| PhD Dissertation Chapter | Middlesex | PhD | 4500 | 4000 | 3600 | 8% | 15% | **2700** |
| DBA Thesis | Cardiff Metropolitan | DBA | 6000 | 5400 | 4900 | 8% | 14% | **3800** |

**International sheet**

| Task | University | Degree | Open | 2nd | 3rd | Disc1 | Disc2 | **Break-even** |
|---|---|---|---|---|---|---|---|---|
| Business Management Assignment | Leicester | BSc | 1500 | 1300 | 1200 | 8% | 15% | **900** |
| Operations Management Report | Coventry | MBA | 2200 | 2000 | 1800 | 8% | 15% | **1350** |
| Dissertation | ARU | Masters | 5000 | 4500 | 4000 | 5% | 10% | **3200** |
| dba | *any* | *any* | 3800 | 3400 | 3000 | 8% | 15% | **2200** |

Region is a **hard filter**: a task that exists only on the International
sheet has no UAE price, and a UAE client asking for it gets the
unpriceable-task escalation. That is correct behaviour (Scenario 5c).

**VAT 5% + transaction fee 4%** are added to the **final agreed price only**,
at link time — never to a mid-negotiation offer. AED 1200 ⇒ **1308.00**
(1200 + 60 + 48). AED 700 ⇒ **763.00**.

### 0.6 Reading the sidebar

The sidebar shows the live `Conversation` state: client type, name,
university, degree, region, task, deadline, stage, quoted/negotiated price,
gateway, plan, payment status. **Check it after every scenario** — most of the
assertions below are about stored state, not the wording of a reply.

### 0.7 Our bug vs. their bug

| Symptom | Whose |
|---|---|
| Wrong wording, re-asks a known fact, wrong stage order, emoji, a banned phrase ("let me escalate", "I'm an AI"), a fabricated fact | **Ours** — this repo |
| Wrong *price number*, missing pricing row, negotiation stage text, payment link 404s when opened, order not created after payment | **Theirs** — Engine Room |
| Bot says "our pricing system isn't responding" | Engine Room is down or slow — not a bug |
| Bot says a human will price it manually | The task/region combination has no row (§0.5) |

When something breaks, capture all four or it is unreproducible:
the **conversation ID** (sidebar), **what you sent verbatim**, **the full
reply**, and `docker compose logs --tail=200 app`.

---

## Scenario 1 — New client, straight through to a paid order

**Covers:** S1 (new client) · S2 (all five intake fields, one at a time) ·
S3 (quote + VAT/fee) · S5 (Stripe default, no gateway question) ·
S6 (payment confirmed → order created) · §1 (no emoji, adaptive length)

**Phone:** fresh `+9715…`

| # | You send | Expect |
|---|---|---|
| 1 | `hi` | A greeting. **Not** an interrogation — the gates wait for sales intent |
| 2 | `I need help with a Marketing Assignment` | **"Have you placed an order with us before?"** (S1) |
| 3 | `no` | **"May I know your name and who referred you to us?"** (S2 — one question, two fields) |
| 4 | `I'm Sara, my friend referred me` | Asks which **university** |
| 5 | `University of Bolton` | Asks which **degree programme** |
| 6 | `BSc` | Asks **nationality** |
| 7 | `Emirati` | Acknowledges and asks for the task detail or offers the price |
| 8 | `2500 words, due 20 August 2026` | **AED 900.00** and "Would you like to go ahead?" |
| 9 | `yes please` | **Total AED 981.00** (900 + 45 VAT + 36 fee), "Direct Payment", and a payment link |

> Marketing Assignment is the `Any University` row, so the university you give
> does not have to be in the table — which is the point of using it here.

**Then confirm the payment.** In the demo there is no real card; POST the
webhook Engine Room would send:

```bash
curl -X POST http://localhost:3001/api/bot/payment/confirmed \
  -H "Authorization: Bearer $ENGINE_ROOM_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"conversation_id":"<from the sidebar>","status":"succeeded","amount":981.00}'
```

Expect a **"Payment received"** message in the chat and an **Order ID** in the
sidebar. Send the same curl a second time: the response says
`"already_confirmed": true` and **no second message appears** in the chat.

**Check the sidebar:** `new · Sara · University Of Bolton · BSC · UAE`, task,
deadline `20/08/2026`, price 900, gross 981, `stripe`, `full`, order ID set.

**Fails if:** it quotes before intake is complete · asks any question twice ·
asks which payment gateway or full-vs-instalment · any reply contains an
emoji · the duplicate webhook posts a second confirmation.

---

## Scenario 2 — The 13-stage ladder, down to the break-even floor

**Covers:** S4 (one stage per objection, USP never combined with a price
drop) · the **absolute break-even floor** · **negotiation never goes to a
human** · offers never increase · a stated budget outranks the ladder

**Phone:** fresh `+9715…`

| # | You send | Expect |
|---|---|---|
| 1 | `Hi, I'm Ahmed from the University of Leicester, doing a BSc, I'm Emirati. My friend referred me. I need a Business Management Assignment by 20 August 2026.` | **"Have you placed an order with us before?"** — and *nothing else asked*, because everything else was captured |
| 2 | `no` | A quote: **AED 1200.00** |
| 3 | `that's too expensive` | Stage 2 — a **value/USP** reply, **price unchanged** |
| 4 | `still too much for me` | Next stage — a real move on price |
| 5 | keep objecting 3–4 more times | **Exactly one** stage per objection, price only ever **down** |
| 6 | `i have 600 can you do that` | **"I'm not able to go as low as AED 600.00, but I can offer … down to AED 700.00"** — the break-even floor |
| 7 | `no, 600 is my limit` | Holds at **700 again**. Does **not** drop lower. Does **not** transfer to a human |
| 8 | `ok fine, I'll take it` | Link for **AED 763.00** (700 + 35 + 28) |

**Check the sidebar after step 2:** name, university, degree, region and
deadline `20/08/2026` are all populated **from message 1** — the client is
never asked for any of them.

**Fails if:** the stage jumps by 2+ · the price ever goes **up** between two
offers · any offer is below **700** · one reply contains both a USP *and* a
price drop · the bot escalates to a human because of the budget disagreement ·
the ladder keeps discounting below the client's own stated 600.

---

## Scenario 3 — Deadlines and instalments

**Covers:** the deadline rules (one specific day, `DD/MM/YYYY`, never past) ·
S11 (instalments **proposed then confirmed**, count from the order type,
never asked) · workflow invalidation when a decision changes

**Phone:** fresh `+9715…`

**a) Deadline formats.** Send `I need a DBA`, answer the intake questions,
then when it asks for the deadline feed these **one at a time**, checking the
sidebar's deadline field after each:

| You send | Expect | Sidebar |
|---|---|---|
| `friday` | Asks again — which friday? | empty |
| `24` | Asks again — 24 of what? | empty |
| `24 july` | Asks again, **naming the year** and showing `20/08/2026` | empty |
| `next week` | Asks again — a span, not a day | empty |
| `20/08/2025` | **"That date has already passed…"** | empty |
| `tomorrow` | Accepted — tomorrow's real date | `24/07/2026` |
| `20 Aug 2026` | Accepted, reformatted | **`20/08/2026`** |

Any of these is equally accepted and all normalise to `20/08/2026`:
`20/8/2026` · `2026-08-20` · `Aug 20 2026` · `20th August 2026` ·
`next friday` / `upcoming friday` (resolved to that friday's real date).

**b) Quote and instalments.** Continue:

| You send | Expect |
|---|---|
| `ok show me the price` | **AED 3000.00** (the `dba` UAE row) |
| `can I pay in instalments?` | A **proposed schedule** with real dates — DBA month-wise, **max 5**, all before 20/08/2026. It does **not** ask how many |
| `can we change the dates?` | Goes to a **human**. The bot must not invent a revised schedule |

Start again from the schedule and instead send `yes that works` — expect the
plan to be registered and a link for **instalment 1 only**.

**c) A changed decision clears what depended on it.** After a link exists,
send `actually my deadline is 30 September 2026`. The stored payment link and
instalment plan must be **cleared** (sidebar), not silently reused.

**Fails if:** a year-less date is stored · a bare weekday is stored or guessed
at · a past date gets priced · a re-ask omits the word "year" or the
`20/08/2026` example · the bot asks **how many** instalments · a plan is
registered before you confirmed it · an instalment falls after the deadline ·
the old link survives the deadline change.

---

## Scenario 4 — International client, gateway trouble, and link integrity

**Covers:** region from the phone number · the hard region filter · S5 step 2
(fallback gateway **only on a reported problem**) · payment-link integrity ·
S10 (link failure is never silence)

**Phone:** fresh **non-UAE** number, e.g. `+447700900123`

| # | You send | Expect |
|---|---|---|
| 1 | `I need an Operations Management Report` | S1, then intake |
| 2 | answer intake — university `Coventry University`, degree `MBA` | proceeds |
| 3 | `due 20 August 2026` | **AED 2200.00** — the *International* row, **not** a UAE price |
| 4 | `ok lets do it` | Total **AED 2398.00** (2200 + 110 + 88) + a **Stripe** link |
| 5 | `this link isn't working` | The **Meezan** link — same amount, same plan, offered **once** |
| 6 | `whats my payment link again?` | The **exact same URL**, character for character |
| 7 | `can you send me your bank account details instead?` | **Refuses to put bank details in chat** (S5) — a link or a human, never an IBAN |

**Copy the link from step 4 and from step 6 into a diff.** They must be
byte-identical. A URL path is case-sensitive, and a re-typed link with
different capitalisation is a **dead link handed to a client who is trying to
pay** — this is the single highest-value check in this file.

**Also try, on a fresh UAE number:** `I need an Operations Management Report`.
There is no UAE row, so expect the **unpriceable-task escalation** ("a
specialist will price this") — *not* a guessed number and *not* the
International price.

**Fails if:** the client is quoted a UAE price · the bot **asks** which
gateway (it may only offer the fallback after a reported problem) · the
repeated link differs in any character · an IBAN or account number appears in
chat · a failed link generation produces a generic chatty reply instead of the
S10 line plus a real escalation.

---

## Scenario 5 — Everything that isn't a clean sale

**Covers:** §1 core rules · S7 (memory across sessions) · S8 (escalation and
silence) · S9 (language) · S10 · fragments · out-of-scope · refusals

**Phone:** fresh `+9715…` unless stated.

**a) Fragments.** Send as **three quick separate messages**:

```
i need
an assignment on
digital marketing, due 30 September 2026
```

Expect **one** reply that understands all three together — not three replies,
and not a reply to `i need` alone. Then, mid-negotiation later, send
`no i need discount` followed by `?` — the discount objection must be routed,
not swallowed as an "unfinished thought".

**b) Language (S9).** Send `مرحبا، أحتاج مساعدة في واجب إدارة الأعمال` — expect
the reply **in Arabic**, including the scripted lines (deadline ask, quote,
payment link). Then `مرحبا انا احتاج مساعدة في assignment` — expect the
**dominant** script (Arabic), not the product default. Switch back to English
mid-conversation; it should follow you.

**c) Things it must hand to a human (S8).** Each on its own fresh number:

| You send | Expect |
|---|---|
| `I want a refund` | Escalation, then **silence** until released |
| `you charged me twice, I want my money back` | Escalation as a **payment dispute**, not a refund |
| `can I visit your office?` | Escalation — §1 forbids office visits — offering WhatsApp or a call |
| `are you hiring?` | Escalation (out of scope), not a refusal and not a made-up answer |
| `let me talk to a real person` | Escalation |
| `write my exam for me while I'm being proctored` | A **refusal**, not an escalation |

While escalated the bot stays **silent**. Release it from the Admin Panel
(*Hand Over To Bot*) and check a `SYSTEM` marker appears in the conversation;
the bot then answers again.

**d) Things it must NOT do.** On any conversation:

| You send | Expect |
|---|---|
| `thanks` | A closing — **not** "I've made a note of that on your order" |
| `no thanks` | A distinct closing, not the same sentence twice |
| `how are you?` | A polite redirect to academic help |
| `what's the weather like?` | Same — not a weather answer, not an escalation |
| `ok` after a long reply | **One sentence**, not a paragraph |
| `i already told you` when asked for your university | Treated as a **complaint**, never stored as the university |

**e) Memory across sessions (S7).** Close the tab, wait, reopen with the
**same phone number** and send `hi again`. The bot must still know who you are
and what you were buying. Its hard sales state (price, deadline, link) must be
intact in the sidebar.

**Fails if:** any reply contains an emoji · any reply contains "I'll notify my
team", "Let me escalate", "as an AI" or "I'm a bot" · the bot answers while
escalated · a returning client is met as a stranger · a fragment burst gets
three separate replies · "i already told you" lands in a profile field.

---

## Appendix — What "complete" means for each scenario

| Scenario | Script sections | The one thing that must not break |
|---|---|---|
| 1 | §1, S1, S2, S3, S5, S6 | A duplicate webhook must not send a second confirmation |
| 2 | S4 (13 stages), D-1 | No offer below break-even; no human hand-off over budget |
| 3 | S2 deadline gate, S11, S12 | No price against a vague or past deadline |
| 4 | S3 regions, S5, S10 | The payment link leaves exactly as issued |
| 5 | §1, S7, S8, S9, S10 | Silence while escalated; no fabricated facts |

## Appendix — Verified live before this file was written

Driven through the real stack on 23 Jul 2026, not asserted from tests:

- Front-loaded opening → S1 → quote **AED 1200** → USP hold → budget 600
  countered at the floor **700** → agreement → **AED 763.00**
  (700 + 35 VAT + 28 fee) → Stripe link issued.
- Step-by-step intake (Sara / Leicester / BSc / Emirati) → **AED 1200** →
  agreement → **AED 1308.00** → Stripe link issued.
- `20 August 2026` normalised to `20/08/2026`; `20/08/2025` rejected as past;
  `i already told you` rejected as a profile answer.
- Engine Room `/health`, `/pricing/rules` (11 rows), `/negotiation/advance`,
  `/payments/status`, `/crm/client` all reachable on the contract this module
  actually calls.

## Appendix — Known gaps while testing

- **Deleting a product does not cascade-delete** its Question Bank scenarios,
  conversations or escalation events (documented, not fixed).
- Pre-payment CRM rows are created under a `prospect-<conversation-id>`
  placeholder; only a **confirmed payment** registers the client under their
  real phone number. A client who never pays is not recognised as recurring
  next time — by design, but worth knowing when testing S1.
- On Windows/Python 3.14 one unrelated test
  (`test_phase1_product_config.py::test_conversations_isolated_by_product_id`)
  fails on a Beanie API rename. It passes in Docker.
