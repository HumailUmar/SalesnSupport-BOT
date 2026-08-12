"""
python -m streamlit run streamlit_app.py run command

Standalone chat demo for the Bot Engine (Module 1) -- talks to the same
`POST /api/widget/{customer_id}/chat` endpoint a real embedded web widget
would use (see app/api/widget.py), so this exercises the exact same
mode-detection / Question Bank / negotiation / escalation pipeline a real
WhatsApp message would go through (`bot/engine.py::process_message` via
`services/support_pipeline.py`) -- just without a WhatsApp number or a real
Engine Room deployment yet.

Setup (see scenario.md for the full walkthrough):
    1. Set OPENAI_API_KEY in .env, then:  docker compose up -d --build app
    2. docker compose up -d mock-engine-room
    3. docker compose exec app python -m app.cli db seed-demo
    4. pip install streamlit requests
    5. python -m streamlit run streamlit_app.py

Run entirely on the host (not inside Docker) -- it just calls the Bot
Engine's published port (http://localhost:3001 by default).

Once a conversation is underway, messages are sent in the background (a
ThreadPoolExecutor, not st.chat_input's normal blocking request) so you can
type several quick fragments in a row -- e.g. "I want" then "to make an
assignment" -- the same way a real WhatsApp client's messages get collapsed
by `services/debounce_service.py`'s reset-on-activity debounce: every
fragment still shows up as its own bubble immediately, but only the last
one in a burst (after `CustomerConfig.debounce_window_seconds` of quiet,
default 2s) actually gets a reply, generated against the full combined
context.

Whether/when the "typing..." indicator appears mirrors the backend's own
completeness check (`_looks_like_incomplete_fragment` below, kept in sync
with `debounce_service.looks_like_incomplete_fragment`) on the *latest*
message sent so far:
  - Looks like a finished thought -> `TYPING_INDICATOR_DELAY_SECONDS` (1s)
    pause, then the dots -- a real person doesn't start "typing..." the
    instant a message arrives either.
  - Looks like an unfinished fragment ("I want", "can you help") with
    nothing after it -> no indicator and no reply at all for
    `INCOMPLETE_FRAGMENT_WAIT_SECONDS` (90s, mirroring
    `debounce_service.INCOMPLETE_FRAGMENT_WAIT_SECONDS`) -- a real chance to
    keep typing before the bot gives up and replies to it alone. If you
    complete the thought in a follow-up message before that wait is over,
    the *new* message is what the indicator timing now follows (it reads as
    complete, so just the normal 1s pause) -- the earlier, now-superseded
    request keeps running quietly in the background and its result is
    discarded once it eventually resolves.

What the sales flow looks like in this demo (DSS Sales Bot Script v2):

    "I need an assignment"
      -> "Have you placed an order with us before?"          (S1)
      -> name + referral, university, degree, nationality    (S2)
      -> task, then deadline
      -> quote  ->  objections advance the 13-stage ladder    (S4)
      -> agreement  ->  the payment LINK, immediately         (S5)

The bot does **not** ask which gateway ("Stripe or Meezan?") and does **not**
ask full-vs-instalment -- both questions were removed. It sends the product's
`default_payment_method` (Stripe, per business instruction, overriding the
PDF's Meezan-first wording) and only offers the fallback if you tell it the
link isn't working. Instalments appear only if you ask for them, and are
PROPOSED with exact dates before anything is registered -- the sidebar shows
"⏳ instalment dates proposed" for that window.

The sidebar shows the state the bot actually has on file for each
conversation: client type, the S2 profile, the negotiation stage and price,
the VAT/fee breakdown once a price is agreed, the order type, and the
payment/plan state. Useful for spotting the difference between "the bot
inferred this" and "the client said it".
"""

from __future__ import annotations

import inspect
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests
import streamlit as st

# Mirrors app/services/debounce_service.py's own constant/behavior -- kept
# in sync manually since this script runs standalone (see the module
# docstring's Setup section) and can't always import the backend package.
INCOMPLETE_FRAGMENT_WAIT_SECONDS = 90.0
_INCOMPLETE_FRAGMENT_RE = re.compile(
    r"\b(i\s*(?:want|need|have|would\s*like|wanna|gotta|got)|"
    r"i'?m\s*(?:looking|trying|hoping)|i'?d\s*like|"
    r"we\s*(?:want|need|have)|"
    r"can\s*you|could\s*you|would\s*you|"
    r"can\s*i|could\s*i)\b\s*$",
    re.IGNORECASE,
)
_INCOMPLETE_FRAGMENT_LEADING_RE = re.compile(
    r"^\s*(my\s*(?:name|order|assignment)|"
    r"it'?s\s*(?:about|regarding|for))\b\s*$",
    re.IGNORECASE,
)
# Deliberately checks *grammatical category* (English articles,
# prepositions, conjunctions, and auxiliary/modal verbs -- closed word
# classes, a fixed exhaustive set, unlike open classes like nouns/verbs),
# not a curated phrase list -- no grammatical English sentence legitimately
# ends on a bare, unattached one of these. No length cap (matches
# debounce_service.py's own fix -- see its comment above this same regex
# for the full reasoning, including the accepted phrasal-verb trade-off).
_DANGLING_TRAILING_WORD_RE = re.compile(
    r"\b("
    r"a|an|the|"
    r"my|your|his|her|our|their|its|it's|"
    r"about|above|across|after|against|along|among|around|as|at|before|"
    r"behind|below|beneath|beside|between|beyond|by|despite|down|during|"
    r"except|for|from|in|inside|into|near|of|off|on|onto|out|outside|"
    r"over|past|regarding|since|through|throughout|to|toward|towards|"
    r"under|underneath|until|unto|up|upon|with|within|without|"
    r"and|or|but|nor|yet|so|because|if|unless|while|although|though|"
    r"whether|whereas|which|"
    r"is|are|was|were|am|be|been|being|"
    r"have|has|had|do|does|did|"
    r"can|could|shall|should|will|would|may|might|must"
    r")\s*$",
    re.IGNORECASE,
)
_BARE_DETERMINER_PHRASE_RE = re.compile(
    r"^(?:the|a|an|my|your|this|these|those)\s+\S+$",
    re.IGNORECASE,
)
_LEADING_CONTINUATION_RE = re.compile(
    r"^(?:to(?!\s+(?:much|expensive|high|costly|pricey|steep)\b)|"
    r"and|or|because|so|which|that|regarding|about|for|with|of|from|on|in)\b",
    re.IGNORECASE,
)
# Ends on a relative/subordinating conjunction immediately followed by a
# personal pronoun with nothing after it ("that I", "if you", "when we")
# -- always incomplete regardless of length (matches debounce_service.py's
# own fix -- see its comment above this same regex for the full reasoning).
_DANGLING_RELATIVE_CLAUSE_RE = re.compile(
    r"\b(?:that|which|who|whom|if|when|while|because|unless|although|"
    r"though|whether|since|as|until|before|after)\s+"
    r"(?:i|you|we|they|he|she|it)\s*$",
    re.IGNORECASE,
)
_KNOWN_COMPLETE_SHORT_REPLIES = {
    "hi", "hello", "hey", "hiya", "yo",
    "yes", "no", "ok", "okay", "sure", "nope", "yep", "yeah", "nah",
    "stripe", "meezan", "full", "instalment", "installment",
    "cancel", "continue", "thanks", "thank you",
    # DSS Script S2 intake answers. Same case as the gateway/plan replies
    # above: these are complete answers to a specific question the bot just
    # asked ("who referred you to us?", "Bachelors or Masters?"), but they
    # are shaped like bare determiner phrases, so the generic fragment
    # detector holds them as unfinished thoughts and the answer arrives
    # ~90s late (or folded into the client's next, unrelated message).
    "my friend", "a friend", "friend", "my classmate", "a classmate",
    "my colleague", "a colleague", "my senior", "a senior", "my brother",
    "my sister", "my cousin", "google", "instagram", "facebook", "tiktok",
    "bachelors", "masters", "bachelor", "master", "no one", "nobody",
}
_ID_LIKE_RE = re.compile(r"^[A-Za-z]{0,4}-?\d{3,}[A-Za-z0-9\-]*$")


def _looks_like_incomplete_fragment(text: str) -> bool:
    stripped = (text or "").strip()
    if not stripped or stripped[-1] in ".?!":
        return False
    if (
        _INCOMPLETE_FRAGMENT_RE.search(stripped)
        or _INCOMPLETE_FRAGMENT_LEADING_RE.match(stripped)
        or _DANGLING_RELATIVE_CLAUSE_RE.search(stripped)
    ):
        return True
    lowered = stripped.lower()
    if lowered in _KNOWN_COMPLETE_SHORT_REPLIES:
        return False
    if _ID_LIKE_RE.match(stripped) or stripped.isdigit():
        return False
    # Applies at any length (matches debounce_service.py's own fix) --
    # checked before the length gate that the two checks below still need.
    if _DANGLING_TRAILING_WORD_RE.search(stripped):
        return True
    words = stripped.split()
    if len(words) > 4:
        return False
    if _BARE_DETERMINER_PHRASE_RE.match(stripped):
        return True
    return bool(_LEADING_CONTINUATION_RE.match(stripped))


def _combine_recent_fragments(current_text: str, preceding_texts_newest_first: list[str]) -> str:
    """Mirrors debounce_service.combine_recent_fragments's own logic -- a
    message that *completes* a prior fragment ("an assignment" finishing "i
    have") often still reads as incomplete on its own (a bare determiner
    phrase, in this example), which used to mean the typing indicator's
    timing was judged on the wrong (still-looks-incomplete) text even
    though the backend had already recognized the combined thought as done
    and was about to reply quickly -- so the indicator never got a chance
    to show before the reply arrived."""
    chain = [current_text]
    for prior_text in preceding_texts_newest_first:
        if _looks_like_incomplete_fragment(prior_text or ""):
            chain.insert(0, prior_text)
        else:
            break
    return " ".join(chain)


def _recent_user_texts_before_current(limit: int = 5) -> list[str]:
    """Prior client messages already in session state, newest first,
    excluding the one just appended for the current turn."""
    prior_messages = st.session_state["messages"][:-1]
    return [
        m["content"] for m in reversed(prior_messages) if m["role"] == "user"
    ][:limit]


# Used only for a message that looks like a complete thought -- see
# _looks_like_incomplete_fragment's use below, which switches to
# INCOMPLETE_FRAGMENT_WAIT_SECONDS instead for an unfinished one.
TYPING_INDICATOR_DELAY_SECONDS = 1.0

_TYPING_DOTS_HTML = """
<style>
    @keyframes typing-bounce {
        0%, 60%, 100% { transform: translateY(0); opacity: 0.4; }
        30% { transform: translateY(-6px); opacity: 1; }
    }
    .typing-dots { display: inline-flex; gap: 5px; align-items: center; padding: 4px 0; }
    .typing-dots span {
        width: 8px; height: 8px; border-radius: 50%;
        background-color: #39ff14;
        box-shadow: 0 0 6px rgba(57, 255, 20, 0.8);
        animation: typing-bounce 1.2s infinite ease-in-out;
    }
    .typing-dots span:nth-child(2) { animation-delay: 0.15s; }
    .typing-dots span:nth-child(3) { animation-delay: 0.3s; }
</style>
<div class="typing-dots"><span></span><span></span><span></span></div>
"""


def _now_hhmm() -> str:
    return datetime.now().strftime("%H:%M")


def _with_timestamp(content: str, ts: str) -> str:
    """WhatsApp-style small timestamp under each bubble."""
    return (
        f"{content}\n\n"
        f'<span style="font-size:0.72rem;color:#7dab7d;opacity:0.75;">{ts}</span>'
    )


def _send_widget_message(base_url: str, customer_id: str, payload: dict) -> dict:
    """Runs on a background thread -- must not touch st.* (not thread-safe).

    timeout is comfortably above debounce_service.INCOMPLETE_FRAGMENT_WAIT_SECONDS
    (90s) plus LLM generation time -- an incomplete-looking fragment holds this
    request open server-side for that whole wait before replying.
    """
    resp = requests.post(
        f"{base_url}/api/widget/{customer_id}/chat", json=payload, timeout=150
    )
    resp.raise_for_status()
    return resp.json()


# TRD §4.5 File & Image Reading -- what the upload control accepts. Kept in
# step with app/services/file_reading_service.py::supported_extensions(); this
# script runs standalone on the host and can't import the app package (same
# hand-maintained-duplicate situation as the fragment regex above).
UPLOAD_TYPES = ["pdf", "docx", "txt", "md", "csv", "jpg", "jpeg", "png"]


def _upload_widget_files(
    base_url: str,
    customer_id: str,
    *,
    uploads: list[tuple[str, bytes, str]],
    conversation_id: str | None,
    visitor_token: str,
    content: str | None = None,
) -> dict:
    """POST one or more files to the widget upload endpoint; return its JSON.

    Every file goes in ONE request, as a repeated ``file`` form field, because
    the server treats them as one turn: a client's single enquiry is routinely
    split across a brief, a screenshot of the deadline and an enrolment letter,
    and posting them separately would produce three replies to one question.

    Deliberately synchronous/blocking, unlike ``_send_widget_message``: an
    upload is a single deliberate act, not one of a burst of typed fragments,
    so there is no debounce to work around and nothing to supersede it. The
    long timeout covers reading every file (a vision call per image) plus the
    funnel's own reply.
    """
    data = {"visitorToken": visitor_token}
    if conversation_id:
        data["conversationId"] = conversation_id
    if content:
        data["content"] = content
    resp = requests.post(
        f"{base_url}/api/widget/{customer_id}/upload",
        files=[
            ("file", (name, payload, mime or "application/octet-stream"))
            for name, payload, mime in uploads
        ],
        data=data,
        timeout=300,
    )
    resp.raise_for_status()
    return resp.json()


def _engine_room_api_key() -> str:
    """The shared secret ``POST /api/bot/payment/confirmed`` expects as
    ``Authorization: Bearer <key>`` (``settings.engine_room_api_key``). Read
    from the environment, falling back to parsing ``.env`` since this demo
    runs standalone on the host and isn't loaded with the app's env."""
    import os

    key = os.getenv("ENGINE_ROOM_API_KEY", "").strip()
    if key:
        return key
    try:
        with open(".env", encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith("ENGINE_ROOM_API_KEY="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def _simulate_payment_confirmed(base_url: str, conversation_id: str) -> dict:
    """Simulate Engine Room's own Stripe/Meezan gateway confirming a payment
    by calling the same ``POST /api/bot/payment/confirmed`` endpoint it would
    (app/api/engine_room_bridge.py) -- creates the CRM order and returns the
    client-facing "Payment received in full ($X)! Your Order ID is ..."
    confirmation text. Used by the demo's "payment received" button because
    this UI is request/response and can't receive the proactively-pushed
    confirmation a real WhatsApp client would."""
    headers = {}
    key = _engine_room_api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    resp = requests.post(
        f"{base_url}/api/bot/payment/confirmed",
        json={"conversation_id": conversation_id, "status": "paid"},
        headers=headers,
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()


def _get_with_retry(url: str, *, params=None, headers=None, timeout: int = 15):
    """GET with one immediate retry on a transport failure (timeout /
    connection reset). While the server is busy with a long LLM turn -- more
    likely the longer a conversation gets -- a sidebar/history fetch can hit
    its timeout exactly once and succeed straight after; a single retry
    absorbs that without the UI surfacing a scary transient error."""
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=timeout)
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
        resp = requests.get(url, params=params, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp


def _fetch_conversations(base_url: str, customer_id: str, limit: int = 200) -> list:
    """All of this product's conversations for the sidebar list. Operator-level
    data (every client), so the endpoint is gated behind the shared Engine Room
    API key -- same secret the payment webhook uses."""
    headers = {}
    key = _engine_room_api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    resp = _get_with_retry(
        f"{base_url}/api/widget/{customer_id}/conversations",
        params={"limit": limit},
        headers=headers,
        timeout=15,
    )
    return resp.json().get("conversations", [])


def _fmt_when(iso: str | None) -> str:
    """Server timestamp -> 'Jul 20, 09:38' in the VIEWER's local time.

    The API sends UTC with an explicit offset. Previously this stripped the
    'Z' and formatted the raw value, so a UTC timestamp was displayed as if
    it were local -- times in the sidebar were off by the UTC offset."""
    if not iso:
        return ""
    try:
        parsed = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone().strftime("%b %d, %H:%M")


def _fetch_conversation_messages(base_url: str, customer_id: str, conversation_id: str, visitor_token: str) -> list:
    """Fetch this conversation's messages from the server so proactively-
    created messages (the payment confirmation the backend writes on
    ``POST /api/bot/payment/confirmed``) can be surfaced in a request/
    response widget UI that never received them as a direct chat reply."""
    resp = _get_with_retry(
        f"{base_url}/api/widget/{customer_id}/conversation/{conversation_id}/messages",
        params={"visitor_token": visitor_token},
        timeout=15,
    )
    return resp.json().get("messages", [])

# Human-styled avatar for the assistant bubble -- a client using this demo
# should not be visually cued that they're talking to a bot (Streamlit's
# default "assistant" avatar reads as a robot icon). No avatar is passed for
# the "user" role, so it keeps Streamlit's own default there.
ASSISTANT_AVATAR = "🧑‍💼"

DEMO_CUSTOMER_CONFIG_ID = "00000000-0000-0000-0000-000000000001"

# The two fixed entries, always first and in this order. Everything below
# them is a REAL client pulled from the CRM (see `_fetch_support_clients`).
#
# There used to be two hardcoded fixtures here as well -- "Ayesha - 1 active
# order" (15550001111) and "Bilal - 3 active orders" (15550002222). Neither
# existed in any CRM, so picking one produced a client Engine Room returned
# `{}` for: `detect_mode` fell through to its new-client default and the whole
# support path (Support Bot Script §2 "existing active order -> support mode",
# §3 order identification) was unreachable from this demo. They are gone.
NEW_CLIENT_LABEL = "New client — sales mode"
CUSTOM_PHONE_LABEL = "Custom phone number..."

# Used only when the new-conversation dialog was dismissed without choosing a
# client -- the chat still needs a stable visitor token (a fresh random one per
# send would fork a new conversation every turn).
DEFAULT_CLIENT_PHONE = "15550003333"


def _fresh_client_phone() -> str:
    """A number no CRM has seen, so "New client" genuinely starts in sales mode.

    A FIXED new-client number stops being new the moment that client pays: the
    order lands in the CRM, `find_client` starts returning it, and the option
    labelled "sales mode" silently routes to support. Minting a fresh number
    per conversation is what keeps the label true."""
    return f"+9715{uuid.uuid4().int % 100000000:08d}"


def _fetch_support_clients(base_url: str, customer_id: str) -> list:
    """Clients with a created order — the real support-mode roster.

    Operator-level data (every client's name/phone/orders), so the endpoint is
    behind the shared Engine Room API key, same as the conversation list.
    Fails soft: the picker still offers the two fixed entries if this errors,
    because being unable to list existing clients must never block starting a
    new conversation."""
    headers = {}
    key = _engine_room_api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        resp = _get_with_retry(
            f"{base_url}/api/widget/{customer_id}/support-clients",
            params={"limit": 50},
            headers=headers,
            timeout=20,
        )
        return resp.json().get("clients", [])
    except Exception:
        return []


def _support_client_label(client: dict) -> str:
    """`Ahmed — +971501234567 — 2 active orders (Business Management …)`."""
    name = (client.get("client_name") or "").strip() or "Client"
    phone = client.get("phone") or ""
    count = client.get("order_count") or 0
    plural = "order" if count == 1 else "orders"
    label = f"{name} — {phone} — {count} active {plural}"
    orders = client.get("orders") or []
    if orders:
        task = str(orders[0].get("task") or "").strip()
        if task:
            label += f" ({task[:40]})"
    return label


# Mirrors app/services/crm_client.py::detect_region_from_phone. Hand-maintained
# duplicate for the same reason as _looks_like_incomplete_fragment below: this
# script runs standalone on the host and can't import the app package. Keep the
# two in sync -- it only drives the sidebar preview, the server always re-derives
# the authoritative value itself.
_UAE_LOCAL_MOBILE_PREFIXES = ("50", "52", "54", "55", "56", "58")


def _normalize_phone(value: str | None) -> str | None:
    """`+` is optional on input; storage is always `+<digits>`. Mirrors
    crm_client.normalize_phone -- normalising here too keeps the sidebar's
    picker/URL comparisons lined up with what the server stores."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw or re.search(r"[A-Za-z]", raw):
        return None
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("00"):
        digits = digits[2:]
    return f"+{digits}" if len(digits) >= 7 else None


def _region_from_phone(phone: str | None) -> str | None:
    normalized = _normalize_phone(phone)
    if not normalized:
        return None
    digits = normalized.lstrip("+")
    if digits.startswith("971"):
        return "UAE"
    local = digits[1:] if digits.startswith("0") else digits
    if len(local) == 9 and local.startswith(_UAE_LOCAL_MOBILE_PREFIXES):
        return "UAE"
    return "International"

st.set_page_config(page_title="Bot Engine Demo Chat", page_icon="\U0001f4ac", layout="centered")

st.markdown(
    """
    <style>
        :root {
            --neon: #39ff14;
            --neon-dim: #1f8a0d;
            --bg: #0a0a0a;
            --panel: #111411;
        }

        .stApp {
            background: radial-gradient(circle at top, #0d130d 0%, #050505 65%);
            color: #e6ffe6;
        }

        /* Top toolbar (Deploy/menu bar) -- otherwise stays Streamlit's default white */
        header[data-testid="stHeader"] {
            background: #050505 !important;
        }

        header[data-testid="stHeader"] * {
            color: #cdf5cd !important;
            fill: #cdf5cd !important;
        }

        /* Thin accent "decoration" bar Streamlit renders above the header --
           a separate element, not a descendant of stHeader, so it needs its
           own rule or it stays whatever the base theme's accent color is. */
        div[data-testid="stDecoration"] {
            background: transparent !important;
        }

        /* Fixed bottom container that hosts the chat input, and every
           wrapper div inside it (Streamlit nests a couple of unnamed divs
           between stBottom and the chat input, each with their own white
           background) -- descendant selector so nesting depth doesn't matter.
           textarea/button inside keep their own more-specific rules below. */
        div[data-testid="stBottom"],
        div[data-testid="stBottom"] div {
            background: #050505 !important;
        }

        h1, h2, h3, .stTitle {
            color: var(--neon) !important;
            text-shadow: 0 0 8px rgba(57, 255, 20, 0.55);
        }

        p, span, label, .stCaption, .stMarkdown {
            color: #cdf5cd;
        }

        section[data-testid="stSidebar"] {
            background: linear-gradient(180deg, #0b0f0b 0%, #060706 100%);
            border-right: 1px solid var(--neon-dim);
        }

        section[data-testid="stSidebar"] h1,
        section[data-testid="stSidebar"] h2,
        section[data-testid="stSidebar"] h3 {
            color: var(--neon) !important;
        }

        /* Chat bubbles */
        div[data-testid="stChatMessage"] {
            background-color: var(--panel);
            border: 1px solid var(--neon-dim);
            border-radius: 10px;
            box-shadow: 0 0 6px rgba(57, 255, 20, 0.12);
        }

        div[data-testid="stChatMessage"] p {
            color: #eaffea;
        }

        /* Chat input box */
        div[data-testid="stChatInput"] textarea {
            background-color: #0f120f !important;
            color: var(--neon) !important;
            border: 1px solid var(--neon) !important;
            box-shadow: 0 0 10px rgba(57, 255, 20, 0.25);
        }

        div[data-testid="stChatInput"] {
            background-color: transparent !important;
            border-top: 1px solid var(--neon-dim);
        }

        /* The textarea's actual border is styled above, but Streamlit/BaseWeb
           draws its own focus ring on the *wrapper* div around it (in the
           app's default red accent color) -- that's the red border on click.
           Override both the wrapper's border and the no-outline browser default. */
        div[data-testid="stChatInput"] textarea:focus,
        div[data-testid="stChatInput"] textarea:focus-visible {
            border-color: var(--neon) !important;
            outline: none !important;
            box-shadow: 0 0 12px rgba(57, 255, 20, 0.45) !important;
        }

        div[data-testid="stChatInput"] > div,
        div[data-testid="stChatInput"] div[data-baseweb="textarea"],
        div[data-testid="stChatInput"] div[data-baseweb="base-input"] {
            border-color: var(--neon-dim) !important;
        }

        div[data-testid="stChatInput"] div[data-baseweb="textarea"]:focus-within,
        div[data-testid="stChatInput"] div[data-baseweb="base-input"]:focus-within {
            border-color: var(--neon) !important;
            box-shadow: 0 0 12px rgba(57, 255, 20, 0.45) !important;
        }

        /* ── NO WHITE ANYWHERE ──────────────────────────────────────────
           Every surface Streamlit renders defaults to white, and this theme's
           text is light green -- so any surface missed here is unreadable
           rather than merely off-brand. These are the ones that were still
           white: the bottom bar's own block container, the chat input's
           attach/send buttons and the file chip it shows once a file is
           picked, tooltips, and the file uploader (used by the sidebar). */
        div[data-testid="stBottomBlockContainer"],
        div[data-testid="stBottomBlockContainer"] > div,
        div[data-testid="stChatInput"] > div,
        div[data-testid="stChatInput"] div[data-baseweb="base-input"] {
            background-color: #050505 !important;
        }

        /* The paperclip and the send arrow live inside the chat input and
           are plain buttons, outside .stButton -- none of the button rules
           further down reach them. */
        div[data-testid="stChatInput"] button {
            background-color: transparent !important;
            border: none !important;
            color: var(--neon) !important;
        }

        div[data-testid="stChatInput"] button:hover:not(:disabled) {
            background-color: rgba(57, 255, 20, 0.12) !important;
        }

        div[data-testid="stChatInput"] button svg,
        div[data-testid="stChatInput"] button span,
        div[data-testid="stChatInput"] button p {
            color: var(--neon) !important;
            fill: var(--neon) !important;
        }

        div[data-testid="stChatInput"] button:disabled svg {
            fill: var(--neon-dim) !important;
            opacity: 0.7;
        }

        /* The chip listing an attached file, shown above the input between
           picking a file and sending it. */
        div[data-testid="stChatInputFileComponent"],
        div[data-testid="stChatInputFileComponent"] div,
        div[data-testid="stChatUploadedFile"],
        div[data-testid="stChatUploadedFile"] div {
            background-color: var(--panel) !important;
            color: #cdf5cd !important;
            border-color: var(--neon-dim) !important;
        }

        /* Tooltips (help icons, the send-button hint) -- white card, dark
           text, on a black page. */
        div[data-testid="stTooltipContent"],
        div[data-baseweb="tooltip"],
        div[data-baseweb="tooltip"] > div {
            background-color: var(--panel) !important;
            color: #cdf5cd !important;
            border: 1px solid var(--neon-dim) !important;
        }

        div[data-testid="stTooltipContent"] * {
            color: #cdf5cd !important;
        }

        /* st.file_uploader anywhere else in the app (sidebar tooling). */
        section[data-testid="stFileUploaderDropzone"],
        div[data-testid="stFileUploader"] section {
            background-color: #0f120f !important;
            border: 1px dashed var(--neon-dim) !important;
        }

        div[data-testid="stFileUploader"] span,
        div[data-testid="stFileUploader"] p,
        section[data-testid="stFileUploaderDropzone"] * {
            color: #cdf5cd !important;
        }

        /* Same red-focus-ring issue applies to every other input/select in
           the sidebar (phone number field, the client picker) -- cover those too. */
        input:focus,
        textarea:focus,
        select:focus,
        div[data-baseweb="select"]:focus-within > div,
        div[data-baseweb="base-input"]:focus-within {
            border-color: var(--neon) !important;
            outline: none !important;
            box-shadow: 0 0 10px rgba(57, 255, 20, 0.35) !important;
        }

        /* Text inputs / selectboxes in sidebar */
        input, textarea, select {
            background-color: #0f120f !important;
            color: var(--neon) !important;
            border: 1px solid var(--neon-dim) !important;
        }

        div[data-baseweb="select"] > div {
            background-color: #0f120f !important;
            border: 1px solid var(--neon-dim) !important;
            color: var(--neon) !important;
        }

        /* Buttons */
        .stButton > button {
            background-color: #0f120f;
            color: var(--neon);
            border: 1px solid var(--neon);
            box-shadow: 0 0 8px rgba(57, 255, 20, 0.3);
            transition: all 0.15s ease-in-out;
        }

        .stButton > button:hover {
            background-color: var(--neon);
            color: #0a0a0a;
            box-shadow: 0 0 16px rgba(57, 255, 20, 0.75);
        }

        /* Expander (debug panel) */
        details {
            background-color: var(--panel) !important;
            border: 1px solid var(--neon-dim) !important;
            border-radius: 8px;
        }

        summary {
            color: var(--neon) !important;
        }

        /* Divider */
        hr {
            border-color: var(--neon-dim) !important;
        }

        /* Code / json blocks */
        pre, code {
            background-color: #0f120f !important;
            color: #7dffb0 !important;
            border: 1px solid var(--neon-dim);
        }

        /* Modal dialog (st.dialog). Streamlit renders it on its own surface
           that ignores .stApp's background, so it came out WHITE -- neon text
           on white is unreadable. Force the same dark panel as everything
           else, and cover the wrappers Streamlit has used across versions. */
        /* Streamlit builds its modal on BaseWeb (same library as the
           data-baseweb="select"/"base-input" rules above), so the white
           surface is the BaseWeb modal/dialog element -- not just the
           stDialog test id. Cover both, plus the older stModal wrapper. */
        div[data-testid="stDialog"],
        div[data-testid="stDialog"] > div,
        div[data-testid="stDialog"] div[role="dialog"],
        div[data-testid="stModal"],
        div[data-baseweb="modal"],
        div[data-baseweb="dialog"],
        div[data-baseweb="modal"] > div,
        div[data-baseweb="modal"] div[role="dialog"],
        div[role="dialog"] {
            background-color: #131a24 !important;
            color: #cdf5cd !important;
        }
        /* The BaseWeb modal keeps its white fill on an inner surface too. */
        div[data-baseweb="modal"] [class*="Root"],
        div[data-baseweb="modal"] [class*="Dialog"],
        div[data-testid="stDialog"] [class*="Dialog"] {
            background-color: #131a24 !important;
        }
        div[data-testid="stDialog"] div[role="dialog"],
        div[role="dialog"] {
            border: 1px solid var(--neon-dim) !important;
            border-radius: 10px;
            box-shadow: 0 0 24px rgba(57, 255, 20, 0.18);
        }
        div[data-testid="stDialog"] *,
        div[data-baseweb="modal"] *,
        div[role="dialog"] * {
            color: #cdf5cd;
        }
        div[data-testid="stDialog"] h1,
        div[data-testid="stDialog"] h2,
        div[data-testid="stDialog"] h3,
        div[role="dialog"] h1,
        div[role="dialog"] h2,
        div[role="dialog"] h3 {
            color: var(--neon) !important;
        }
        /* The "x" close control sits in its own header button. */
        div[data-testid="stDialog"] button[aria-label="Close"],
        div[data-testid="stDialog"] button[kind="headerNoPadding"],
        div[role="dialog"] button[aria-label="Close"] {
            background: transparent !important;
            color: var(--neon) !important;
            border: none !important;
        }
        div[data-testid="stDialog"] button[aria-label="Close"] svg,
        div[role="dialog"] button[aria-label="Close"] svg {
            fill: var(--neon) !important;
            color: var(--neon) !important;
        }

        /* The selectbox dropdown is rendered in a BaseWeb popover portal at the
           document root -- outside the dialog -- so none of the rules above
           reach it and it stayed white with black text. */
        div[data-baseweb="popover"],
        div[data-baseweb="popover"] > div,
        div[data-baseweb="popover"] div[role="listbox"],
        div[data-baseweb="popover"] ul[role="listbox"],
        div[data-baseweb="menu"],
        ul[data-baseweb="menu"] {
            background-color: #131a24 !important;
            border: 1px solid var(--neon-dim) !important;
        }
        div[data-baseweb="popover"] li,
        div[data-baseweb="popover"] div[role="option"],
        ul[data-baseweb="menu"] li {
            background-color: transparent !important;
            color: #cdf5cd !important;
        }
        div[data-baseweb="popover"] li:hover,
        div[data-baseweb="popover"] div[role="option"]:hover,
        div[data-baseweb="popover"] li[aria-selected="true"],
        div[data-baseweb="popover"] div[aria-selected="true"] {
            background-color: rgba(57, 255, 20, 0.16) !important;
            color: var(--neon) !important;
        }

        /* st.success / st.warning / st.info / st.error boxes default to pale
           pastel fills -- unreadable against this theme (the region preview
           inside the dialog was near-invisible). */
        div[data-testid="stAlert"],
        div[data-testid="stAlertContainer"],
        div[data-testid="stNotification"] {
            background-color: #0f120f !important;
            border: 1px solid var(--neon-dim) !important;
            border-radius: 8px;
        }
        div[data-testid="stAlert"] *,
        div[data-testid="stAlertContainer"] *,
        div[data-testid="stNotification"] * {
            color: #cdf5cd !important;
        }

        ::-webkit-scrollbar { width: 10px; }
        ::-webkit-scrollbar-track { background: #0a0a0a; }
        ::-webkit-scrollbar-thumb { background: var(--neon-dim); border-radius: 5px; }
        ::-webkit-scrollbar-thumb:hover { background: var(--neon); }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("Bot Engine — Sales & Support Demo Chat")
st.caption(
    "Talks to `POST /api/widget/{customer_id}/chat` -- the same reply "
    "pipeline a real WhatsApp message goes through. No WhatsApp/real Engine "
    "Room connected yet; see scenario.md for guided test scripts."
)

base_url = "http://localhost:3001"
# Which product (CustomerConfig) this demo drives. Defaults to the seeded demo
# product, but is overridable because THAT is what decides Engine Room bot
# scoping: every Engine Room record a conversation creates is tagged with the
# `engine_room_bot_id` of the config that handled it, so testing a specific
# Engine Room bot end-to-end means driving *that bot's* config, not the demo
# one (which has no bot and whose records therefore land untagged and show
# under every bot's workspace). `?product=<id>` wins over the env var so a
# tester can switch bots without restarting.
# `python -m app.cli diag bot-scoping` lists the ids and their links.
customer_id = (
    st.query_params.get("product")
    or os.environ.get("MCHAT_CUSTOMER_CONFIG_ID")
    or DEMO_CUSTOMER_CONFIG_ID
).strip()
if customer_id != DEMO_CUSTOMER_CONFIG_ID:
    st.caption(f"Driving product `{customer_id}` (not the default demo product).")

# A full browser refresh wipes st.session_state, which used to silently start
# a brand-new conversation (losing the payment-watch and the message history).
# The active conversation_id + client phone are mirrored into the URL query
# params so a refresh restores the exact same conversation instead.
_restore_cid = st.query_params.get("cid")
_restore_phone = st.query_params.get("phone")

# The "new conversation" dialog is the ONLY place a client identity is chosen
# (there is no sidebar client picker) -- its answer becomes the active client.
_pending_new_phone = st.session_state.pop("pending_new_phone", None)
if _pending_new_phone:
    st.session_state["client_phone"] = _pending_new_phone
    # Mirrored into the URL right away, not just once a conversation exists:
    # a refresh wipes session_state and the `cid` param only appears after the
    # first message is sent, so without this, refreshing before saying anything
    # looked like "no client chosen" and re-opened the dialog.
    st.query_params["phone"] = _pending_new_phone
elif _restore_phone and not st.session_state.get("client_phone"):
    # Refresh: the URL still knows who's chatting, with or without a `cid`.
    st.session_state["client_phone"] = _restore_phone

# The dialog is opened by the ➕ New Conversation button and NOTHING else.
# It used to also auto-open whenever no client was on file, which meant every
# browser refresh before a client was chosen (session_state is wiped by a
# refresh) popped it up unasked. With no client chosen the chat simply uses
# DEFAULT_CLIENT_PHONE.


@st.dialog("New conversation — who's chatting?")
def _new_conversation_dialog() -> None:
    """Ask for the client's phone number before the chat opens.

    The number is the only thing the pricing region is derived from
    (crm_client.detect_region_from_phone), so it has to be a deliberate choice
    rather than "whatever the sidebar happened to be showing". Deliberately a
    sidebar/popup prompt and NOT a question in the chat -- the bot must never
    ask a client for their region."""
    st.caption("The `+` is optional.")

    # Real clients (those with a created order) are fetched once per dialog
    # open and cached -- reopening the dialog picks up an order created in the
    # meantime, while moving the selectbox doesn't re-hit the API on every
    # rerun. Two fixed entries first, in this order, then every real client.
    if "support_clients_cache" not in st.session_state:
        st.session_state["support_clients_cache"] = _fetch_support_clients(
            base_url, customer_id
        )
    _clients = st.session_state["support_clients_cache"]

    _options: dict[str, str] = {
        NEW_CLIENT_LABEL: "",
        CUSTOM_PHONE_LABEL: "",
    }
    for _c in _clients:
        _phone = _c.get("phone")
        if _phone:
            _options[_support_client_label(_c)] = _phone

    _label = st.selectbox("Demo client", list(_options.keys()), key="dlg_client_pick")
    _preset = _options.get(_label) or ""
    # One stable widget key: a key that varies with the selection ("dlg_phone_
    # <label>") leaves orphaned widget state behind every time the picker moves.
    # The field is editable for every client (presets included) -- the number is
    # what the server derives the pricing region from, so it has to be typeable.
    # Picking a different client reseeds the field; the write happens BEFORE the
    # text_input is instantiated in this run, which is the only point Streamlit
    # allows a widget-backed key to be assigned.
    if st.session_state.get("dlg_phone_seeded_for") != _label:
        st.session_state["dlg_phone_seeded_for"] = _label
        if _label == NEW_CLIENT_LABEL:
            st.session_state["dlg_phone"] = _fresh_client_phone()
        else:
            st.session_state["dlg_phone"] = _preset or "+971501234567"
    _number = st.text_input("Phone number", key="dlg_phone")

    if _label not in (NEW_CLIENT_LABEL, CUSTOM_PHONE_LABEL):
        _picked = next(
            (c for c in _clients if c.get("phone") == _preset), {}
        )
        _orders = _picked.get("orders") or []
        if _orders:
            st.caption(
                "Existing orders — this client opens in **support mode**; "
                "asking for a new assignment still opens a sales flow."
            )
            for _o in _orders:
                _line = f"`{_o.get('id')}` — {_o.get('task')} — {_o.get('status')}"
                if _o.get("deadline_date"):
                    _line += f" — due {_o['deadline_date']}"
                st.caption(_line)
        if _picked.get("source") == "local":
            st.caption(
                ":warning: Live order status unavailable (Engine Room unreachable) "
                "— showing the last known snapshot."
            )
    elif _label == NEW_CLIENT_LABEL:
        st.caption("A fresh number no CRM has seen, so this starts in sales mode.")

    _go, _cancel = st.columns(2)
    with _go:
        if st.button("Start chat", type="primary", use_container_width=True):
            st.session_state["pending_new_phone"] = _normalize_phone(_number) or _number
            st.session_state.pop("show_new_convo_dialog", None)
            st.rerun()
    with _cancel:
        if st.button("Cancel", use_container_width=True):
            st.session_state.pop("show_new_convo_dialog", None)
            st.rerun()


if st.session_state.get("show_new_convo_dialog"):
    _new_conversation_dialog()

with st.sidebar:
    # ── New conversation + refresh, then the conversation list ────────────
    _new_col, _refresh_col = st.columns([4, 1])
    with _new_col:
        if st.button("➕ New Conversation", use_container_width=True):
            st.session_state.pop("conversation_id", None)
            st.session_state.pop("messages", None)
            st.session_state.pop("active_phone", None)
            st.session_state.pop("payment_confirmation_shown", None)
            # Drop the client roster so the dialog re-fetches it: an order
            # confirmed since the last open should appear in the picker
            # straight away, which is the whole point of it being live data.
            st.session_state.pop("support_clients_cache", None)
            st.session_state.pop("dlg_phone_seeded_for", None)
            st.query_params.clear()
            # Ask who's chatting BEFORE the chat opens: the phone number is
            # what the pricing region is derived from, so starting a
            # conversation without deciding it silently reuses whoever was
            # selected last.
            st.session_state["show_new_convo_dialog"] = True
            st.rerun()
    with _refresh_col:
        if st.button("🔄", use_container_width=True, help="Refresh conversation list"):
            st.rerun()

    _list_limit = st.session_state.setdefault("conv_list_limit", 200)
    try:
        _conversations = _fetch_conversations(base_url, customer_id, limit=_list_limit)
        st.session_state["conv_list_cache"] = _conversations
    except requests.exceptions.RequestException as e:
        # Transient failure (usually the server busy with a long LLM turn):
        # keep showing the last successfully loaded list instead of blanking
        # the sidebar with an error. The next rerun refreshes it.
        _conversations = st.session_state.get("conv_list_cache") or []
        if _conversations:
            st.caption("↻ showing last loaded list — refresh in a moment")
        else:
            st.caption(f"⚠️ Could not load conversations ({e})")

    _current_cid = st.session_state.get("conversation_id")
    for _c in _conversations:
        _cid = _c["id"]
        _is_current = _cid == _current_cid
        with st.container(border=True):
            _client = (_c.get("client_id") or "—")
            if len(_client) > 18:
                _client = _client[:18] + "…"
            st.markdown(
                f"{'▸ ' if _is_current else ''}**Client {_client}** "
                f"<span style='color:#39ff14;font-size:0.72rem'>{_c.get('status','').lower()}</span>",
                unsafe_allow_html=True,
            )
            st.caption(f"`{_cid}`")
            st.caption(f"{_c.get('message_count', 0)} messages · {_fmt_when(_c.get('updated_at'))}")
            # DSS Script S1/S2: what the bot collected before it could price.
            # Shown so a demo run makes the intake sequence visible -- it is
            # otherwise invisible until a quote appears.
            _profile = " · ".join(
                str(v) for v in (
                    _c.get("client_type"),
                    _c.get("client_name"),
                    _c.get("client_university"),
                    _c.get("client_degree"),
                    _c.get("client_region"),
                ) if v
            )
            if _profile:
                st.caption(_profile)
            if _c.get("price"):
                st.caption(f"Stage {_c.get('negotiation_stage') or 1} · AED {_c['price']:.2f}")
            # S3: the gross the client is actually charged, with the VAT and
            # transaction fee broken out (both are 0 unless the product
            # configures them, in which case this line stays hidden).
            if _c.get("gross_amount") and (_c.get("vat_amount") or _c.get("transaction_fee_amount")):
                st.caption(
                    f"Total AED {_c['gross_amount']:.2f} "
                    f"(+VAT {_c.get('vat_amount') or 0:.2f} "
                    f"+fee {_c.get('transaction_fee_amount') or 0:.2f})"
                )
            if _c.get("order_type"):
                st.caption(str(_c["order_type"]).replace("_", " "))
            # S11: dates offered but not yet accepted -- distinct from an
            # agreed plan, and the one state where nothing has reached the
            # CRM despite the client having discussed instalments.
            if _c.get("instalment_proposed"):
                st.caption("⏳ instalment dates proposed — awaiting confirmation")
            if _c.get("payment_method"):
                _plan = _c.get("payment_plan")
                _plan_note = f" · {_plan}" if _plan else ""
                st.caption(f"{_c['payment_method']}{_plan_note}: {_c.get('payment_status') or ''}")
            if _c.get("order_id"):
                st.caption(f"Order {_c['order_id']}")
            if _is_current:
                st.caption("**current conversation**")
            elif st.button("Open", key=f"open_{_cid}", use_container_width=True):
                # Reuse the proven URL-restore path: point the URL at this
                # conversation + its client, drop the in-memory session, and
                # let the restore block below rebuild it from server history.
                st.session_state.pop("conversation_id", None)
                st.session_state.pop("messages", None)
                st.session_state.pop("active_phone", None)
                st.session_state.pop("payment_confirmation_shown", None)
                st.query_params["cid"] = _cid
                st.query_params["phone"] = _c.get("client_id") or ""
                st.rerun()

    # An OPEN conversation owns its client: the visitor_token must equal the
    # conversation's own client_id or the server refuses to resume it. So the
    # opened/restored client wins; switching client is done by starting a new
    # conversation, which is where the identity is chosen (the dialog above).
    phone = (
        (_restore_phone if _restore_cid else None)
        or st.session_state.get("client_phone")
        or DEFAULT_CLIENT_PHONE
    )

    st.divider()

    # A real client pays via the link the bot just sent, then Engine Room's
    # gateway calls POST /api/bot/payment/confirmed. This widget/demo UI is
    # request/response and can't receive that proactive follow-up, so this
    # button stands in for the gateway webhook: it fires once a payment link
    # has actually been issued (the last bot reply contains one), creates the
    # order, and shows the "Payment received..." confirmation inline.
    _last_bot_msg = next(
        (m["content"] for m in reversed(st.session_state.get("messages", [])) if m["role"] == "assistant"),
        "",
    )
    if "conversation_id" in st.session_state and "payment link" in _last_bot_msg.lower():
        if st.button("💳 Simulate payment received", use_container_width=True):
            try:
                data = _simulate_payment_confirmed(base_url, st.session_state["conversation_id"])
                confirmation = data.get("message") or (
                    "Payment recorded, but no confirmation text was returned."
                )
            except requests.exceptions.RequestException as e:
                confirmation = f"⚠️ Payment confirmation call failed: {e}"
            st.session_state["messages"].append(
                {"role": "assistant", "content": confirmation, "time": _now_hhmm()}
            )
            st.session_state["payment_confirmation_shown"] = True
            st.rerun()

    if "conversation_id" in st.session_state:
        st.caption(f"conversation_id: `{st.session_state['conversation_id']}`")
    st.caption(f"visitor_token (phone): `{phone}`")

    with st.expander("Debug: last raw response"):
        st.json(st.session_state.get("last_response", {}))

# Starting a fresh conversation with a different simulated client should not
# silently continue the old conversation_id under a new phone number.
if st.session_state.get("active_phone") not in (None, phone):
    st.session_state.pop("conversation_id", None)
    st.session_state.pop("messages", None)
    st.session_state.pop("payment_confirmation_shown", None)
    # Don't let a stale URL restore the previous client's conversation.
    if st.query_params.get("phone") not in (None, phone):
        st.query_params.clear()
st.session_state["active_phone"] = phone

if "messages" not in st.session_state:
    st.session_state["messages"] = []

# Restore a conversation from the URL after a browser refresh: pull the full
# message history back from the server so everything -- including any
# proactive "Payment received..." confirmation that arrived while the tab was
# closed/refreshed -- is shown again, and we keep the same conversation_id.
if "conversation_id" not in st.session_state and _restore_cid and phone:
    try:
        _history = _fetch_conversation_messages(base_url, customer_id, _restore_cid, phone)
        st.session_state["conversation_id"] = _restore_cid
        st.session_state["messages"] = [
            {"role": m["role"], "content": m["content"], "time": ""}
            for m in _history
            if m.get("content")
        ]
        if any(
            m["role"] == "assistant" and "payment received" in (m["content"] or "").lower()
            for m in st.session_state["messages"]
        ):
            st.session_state["payment_confirmation_shown"] = True
    except requests.exceptions.RequestException as e:
        # Never swallow this. A 403 here means the visitor_token doesn't match
        # the conversation's owner -- previously it was silently ignored, so
        # conversation_id stayed unset and the next message quietly started a
        # brand new conversation with the history apparently "gone".
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status == 403:
            st.error(
                f"Can't open conversation `{_restore_cid}` as client `{phone}` — "
                "it belongs to a different client. Press ➕ New Conversation to start fresh."
            )
        else:
            st.error(f"Couldn't load that conversation ({e}).")

# Keep the URL in sync with the live conversation so the next refresh restores
# it (see _restore_cid above).
if st.session_state.get("conversation_id"):
    if st.query_params.get("cid") != st.session_state["conversation_id"]:
        st.query_params["cid"] = st.session_state["conversation_id"]
    if st.query_params.get("phone") != phone:
        st.query_params["phone"] = phone

if "active_pending" not in st.session_state:
    # The one request whose reply we're actually waiting to show -- always
    # the *latest* message sent, see the module docstring's "Fragmented
    # typing" note. {"future": Future, "text": str, "submitted_at": float}
    # or None.
    st.session_state["active_pending"] = None
if "stale_futures" not in st.session_state:
    # Superseded-by-a-newer-message requests, still running server-side but
    # no longer relevant to what's on screen -- drained silently below,
    # never rendered.
    st.session_state["stale_futures"] = []
if "executor" not in st.session_state:
    st.session_state["executor"] = ThreadPoolExecutor(max_workers=4)

for msg in st.session_state["messages"]:
    avatar = ASSISTANT_AVATAR if msg["role"] == "assistant" else None
    with st.chat_message(msg["role"], avatar=avatar):
        st.markdown(_with_timestamp(msg["content"], msg.get("time", "")), unsafe_allow_html=True)


def _poll_and_show_payment(base_url, customer_id, conversation_id, visitor_token) -> bool:
    """Poll the server for the proactive "Payment received..." confirmation
    the backend writes when Engine Room's gateway calls
    POST /api/bot/payment/confirmed, and add it to the chat if found. Returns
    True when the confirmation has been captured. Read-only (never creates an
    order) -- safe to call repeatedly, unlike the "Simulate payment" button."""
    if st.session_state.get("payment_confirmation_shown"):
        return True
    try:
        server_msgs = _fetch_conversation_messages(
            base_url, customer_id, conversation_id, visitor_token
        )
    except requests.exceptions.RequestException:
        return False
    already = {m["content"] for m in st.session_state.get("messages", [])}
    for sm in server_msgs:
        if (
            sm.get("role") == "assistant"
            and "payment received" in (sm.get("content") or "").lower()
            and sm["content"] not in already
        ):
            st.session_state["messages"].append(
                {"role": "assistant", "content": sm["content"], "time": _now_hhmm()}
            )
            st.session_state["payment_confirmation_shown"] = True
            return True
    return False


def _rerun_app():
    try:
        st.rerun(scope="app")
    except TypeError:  # older Streamlit without the scope kwarg
        st.rerun()


# Non-blocking auto-poll: on Streamlit >= 1.37 a fragment with run_every polls
# every 3s in the background (chat input stays usable) and surfaces the
# "Payment received..." confirmation the moment it lands -- no page refresh.
# Guarded so an older Streamlit (no st.fragment / no run_every) still loads;
# there the browser-side JS timer below is the fallback.
_HAS_FRAGMENT = hasattr(st, "fragment")
if _HAS_FRAGMENT:
    try:
        @st.fragment(run_every=3)
        def _payment_watch(base_url, customer_id, conversation_id, visitor_token):
            # Polls SILENTLY. The arriving "Payment received..." message is the
            # only feedback the client should see -- a persistent "waiting"
            # caption sat on screen through unrelated turns (e.g. while the
            # client was disputing the price) and read as the bot being stuck.
            if _poll_and_show_payment(base_url, customer_id, conversation_id, visitor_token):
                _rerun_app()
    except TypeError:
        _HAS_FRAGMENT = False

# Watch only while a payment is genuinely outstanding. This used to key off
# the substring "payment link" in the last assistant message, which stayed
# true for the rest of the conversation -- so the banner reappeared on
# unrelated turns (e.g. right after "are you insane? we agreed on 700").
# Structured state is authoritative: the server tells us whether a gateway/plan
# is chosen and whether payment has actually been confirmed.
_conv_state = next(
    (c for c in _conversations if c.get("id") == st.session_state.get("conversation_id")),
    None,
)
_awaiting_payment = bool(
    st.session_state.get("conversation_id")
    and _conv_state
    and _conv_state.get("payment_method")
    and _conv_state.get("payment_status") == "awaiting_payment"
    and not st.session_state.get("payment_confirmation_shown")
)
if _awaiting_payment:
    _conv_id = st.session_state["conversation_id"]

    # (1) Poll once on THIS run -- catches any rerun (returning to the tab,
    # a reload, any interaction).
    if _poll_and_show_payment(base_url, customer_id, _conv_id, phone):
        _rerun_app()

    # (2) Background auto-poll (Streamlit-native), which surfaces the
    # confirmation without any interaction while the tab is focused.
    #
    # There used to be a third layer here: a hand-written setInterval injected
    # via `st.components.v1.html`, which reloaded the page the moment the
    # confirmation landed, covering a backgrounded tab that Streamlit's
    # run_every pauses. `st.components.v1.html` is deprecated (removed after
    # 2026-06-01) and its suggested replacement `st.iframe` takes a src URL,
    # not inline markup -- there is no supported way to run injected JS
    # anymore short of packaging a custom component. Dropped rather than
    # worked around: layer (1) fires on the very next rerun, which includes
    # returning to the tab, so the only thing lost is the confirmation
    # appearing while the tab is in the background and untouched.
    if _HAS_FRAGMENT:
        _payment_watch(base_url, customer_id, _conv_id, phone)

    # No manual "check for payment" control on purpose: the layers above
    # already surface the confirmation on their own, and a button is a chat
    # affordance a real client would never have.

# ── TRD §4.5: file upload ───────────────────────────────────────────────
# The paperclip is Streamlit's OWN, built into the chat input
# (`accept_file="multiple"`): it sits inside the message box, at the bottom of
# the page, beside the send arrow -- which is where a messaging client puts it.
#
# Two earlier attempts are worth not repeating. A `st.popover` above the input
# rendered as an unreadable white button (none of this theme's `.stButton`
# rules reach a popover trigger) and dragged in three more default-white
# surfaces of its own -- the floating panel, the uploader drop zone and its
# browse button -- plus Streamlit's "Limit 200MB per file..." caption. Moving
# that popover next to the input with `st.columns` then UN-PINNED the input:
# `st.chat_input` only docks to the bottom when it has no layout container as
# a parent (`streamlit/elements/widgets/chat.py`: `position = "bottom"` only
# when `ancestor_block_types` is empty). The native control has none of those
# problems and needs no CSS positioning at all.
#
# It also removes the re-upload guard the popover needed: `st.chat_input`
# returns its value only on the run triggered by the submit, so the
# payment-watcher fragment's 3-second reruns can't resend the same file.
#
# `accept_file` landed in Streamlit 1.43. Checked rather than assumed: the
# README's Docker option pins 1.39.0 (newer Streamlit needs a newer Starlette
# than this project's FastAPI pin allows), and calling it there would be a
# bare TypeError from inside the widget. Degrade to the plain input and say
# what to do about it.
_NATIVE_CHAT_UPLOAD = "accept_file" in inspect.signature(st.chat_input).parameters

if _NATIVE_CHAT_UPLOAD:
    _submitted = st.chat_input(
        "Type a message as the client...",
        # "multiple", not True: one enquiry is often split across several files
        # (the brief, a screenshot of the deadline, an enrolment letter), and
        # the server reads a batch as ONE turn. Same paperclip, same layout --
        # the only difference is that the picker no longer stops at one file.
        accept_file="multiple",
        file_type=UPLOAD_TYPES,
    )
else:
    st.warning(
        "File upload needs Streamlit 1.43 or newer (this is "
        f"{st.__version__}). Run the demo on the host with "
        "`python -m pip install -U streamlit` — typing still works below."
    )
    _submitted = st.chat_input("Type a message as the client...")

user_input = None
_uploads = []
if isinstance(_submitted, str):
    # Plain chat input (no `accept_file`) returns the message text itself.
    user_input = _submitted.strip() or None
elif _submitted is not None:
    # With `accept_file` the return value is a ChatInputValue (text + files).
    user_input = (getattr(_submitted, "text", None) or "").strip() or None
    _uploads = list(getattr(_submitted, "files", None) or [])

if _uploads:
    # Every file picked in one submit is ONE turn -- sent together, answered
    # once. Uploading them one at a time would ask the funnel three separate
    # questions about the same enquiry.
    _picked_files = [
        (item.name, item.getvalue(), item.type or "application/octet-stream")
        for item in _uploads
    ]
    _up_ts = _now_hhmm()
    # The client's own caption rides along with the files when they typed one.
    # Two trailing spaces: markdown needs them for a hard line break, so a
    # three-file bubble lists three names instead of running them together.
    _names = "  \n".join(f"📎 **{name}**" for name, _, _ in _picked_files)
    _bubble = _names + (f"\n\n{user_input}" if user_input else "")
    st.session_state["messages"].append(
        {"role": "user", "content": _bubble, "time": _up_ts}
    )
    with st.chat_message("user"):
        st.markdown(_with_timestamp(_bubble, _up_ts), unsafe_allow_html=True)

    with st.chat_message("assistant", avatar=ASSISTANT_AVATAR):
        _ph = st.empty()
        _ph.markdown(_TYPING_DOTS_HTML, unsafe_allow_html=True)
        try:
            _data = _upload_widget_files(
                base_url,
                customer_id,
                uploads=_picked_files,
                conversation_id=st.session_state.get("conversation_id"),
                visitor_token=phone or f"visitor_{uuid.uuid4().hex[:8]}",
                content=user_input,
            )
            st.session_state["last_response"] = _data
            if _data.get("conversationId"):
                st.session_state["conversation_id"] = _data["conversationId"]
            _reply = _data.get("response") or "(empty reply)"
        except requests.exceptions.RequestException as e:
            _reply = f"⚠️ Upload failed — could not reach `{base_url}` ({e})"
        _reply_ts = _now_hhmm()
        _ph.markdown(_with_timestamp(_reply, _reply_ts), unsafe_allow_html=True)
    st.session_state["messages"].append(
        {"role": "assistant", "content": _reply, "time": _reply_ts}
    )
    # The text was sent WITH the files, so it must not also run the plain-text
    # path below and produce a second turn.
    user_input = None

if user_input:
    user_ts = _now_hhmm()
    st.session_state["messages"].append({"role": "user", "content": user_input, "time": user_ts})
    with st.chat_message("user"):
        st.markdown(_with_timestamp(user_input, user_ts), unsafe_allow_html=True)

    payload = {
        "message": user_input,
        "conversationId": st.session_state.get("conversation_id"),
        "visitorToken": phone or f"visitor_{uuid.uuid4().hex[:8]}",
    }

    if st.session_state.get("conversation_id") is None:
        # First message of a new conversation: still send it synchronously
        # (blocking further input) so we have a conversation_id in hand
        # before any later fragment can be fired off in the background
        # (otherwise a fragment sent before this reply returns would have no
        # conversation_id to attach to and would start a second,
        # disconnected conversation) -- but the request itself runs in the
        # background so the typing indicator's timing can still follow the
        # same completeness check as every other message (see the module
        # docstring): no indicator at all yet if the message looks like an
        # unfinished fragment ("hello i have"), instead of flashing "typing"
        # after a blind 1s regardless of how long the real wait will be.
        with st.chat_message("assistant", avatar=ASSISTANT_AVATAR):
            placeholder = st.empty()
            future = st.session_state["executor"].submit(
                _send_widget_message, base_url, customer_id, payload
            )
            submitted_at = time.time()
            completeness_text = _combine_recent_fragments(
                user_input, _recent_user_texts_before_current()
            )
            threshold = (
                INCOMPLETE_FRAGMENT_WAIT_SECONDS
                if _looks_like_incomplete_fragment(completeness_text)
                else TYPING_INDICATOR_DELAY_SECONDS
            )
            shown = False
            while not future.done():
                if not shown and time.time() - submitted_at >= threshold:
                    placeholder.markdown(_TYPING_DOTS_HTML, unsafe_allow_html=True)
                    shown = True
                time.sleep(0.3)
            try:
                data = future.result()
                st.session_state["last_response"] = data
                st.session_state["conversation_id"] = data.get("conversationId")
                reply = data.get("response") or "(empty reply)"
            except requests.exceptions.RequestException as e:
                reply = (
                    f"⚠️ Could not reach the backend at `{base_url}` — is "
                    f"`docker compose up -d --build app` running? ({e})"
                )
            reply_ts = _now_hhmm()
            placeholder.markdown(_with_timestamp(reply, reply_ts), unsafe_allow_html=True)
        st.session_state["messages"].append(
            {"role": "assistant", "content": reply, "time": reply_ts}
        )
    else:
        # Conversation already exists: fire the request in the background
        # and return control immediately so the chat input stays free --
        # this is what makes it possible to actually simulate a client
        # typing several quick fragments in a row (real WhatsApp debounce
        # behavior, mirrored for this widget endpoint -- see
        # app/api/widget.py::widget_chat). Each fragment still shows up as
        # its own bubble right away; only the reply is delayed/collapsed.
        if st.session_state["active_pending"] is not None:
            # A newer message arrived while the previous one was still
            # buffering -- the backend's debounce guarantees the previous
            # call will resolve as `superseded` (it always sleeps out its
            # own window before checking, so it won't return early just
            # because a newer message showed up -- see
            # debounce_service.py::should_process), so there's nothing
            # worth waiting for or displaying from it anymore. Let it finish
            # quietly in the background and discard its result later.
            st.session_state["stale_futures"].append(
                st.session_state["active_pending"]["future"]
            )
        future = st.session_state["executor"].submit(
            _send_widget_message, base_url, customer_id, payload
        )
        st.session_state["active_pending"] = {
            "future": future,
            "text": user_input,
            # Combined with any immediately-preceding fragments that were
            # themselves incomplete -- see _combine_recent_fragments's own
            # docstring for why the raw `text` alone isn't enough (a
            # completing message like "an assignment" often still reads as
            # incomplete in isolation, which used to mean the indicator
            # never got a chance to show before a reply that was actually
            # coming back quickly).
            "completeness_text": _combine_recent_fragments(
                user_input, _recent_user_texts_before_current()
            ),
            "submitted_at": time.time(),
        }

# Drain stale (superseded) requests without rendering anything for them.
st.session_state["stale_futures"] = [
    f for f in st.session_state["stale_futures"] if not f.done()
]

active = st.session_state["active_pending"]
if active is not None:
    future = active["future"]
    if future.done():
        reply = None
        try:
            data = future.result()
            st.session_state["last_response"] = data
            _returned_cid = data.get("conversationId")
            if _returned_cid:
                _prev_cid = st.session_state.get("conversation_id")
                if _prev_cid and _returned_cid != _prev_cid:
                    # The server refused to resume and started a new
                    # conversation instead. Silently adopting the new id is
                    # what made the previous chat look like it vanished --
                    # surface it rather than hiding the fork.
                    st.warning(
                        f"That message started a NEW conversation (`{_returned_cid}`) instead of "
                        f"continuing `{_prev_cid}` — the previous one couldn't be resumed."
                    )
                st.session_state["conversation_id"] = _returned_cid
            if not data.get("superseded"):
                reply = data.get("response") or "(empty reply)"
        except requests.exceptions.RequestException as e:
            reply = f"⚠️ Could not reach the backend at `{base_url}` ({e})"
        if reply is not None:
            reply_ts = _now_hhmm()
            with st.chat_message("assistant", avatar=ASSISTANT_AVATAR):
                st.markdown(_with_timestamp(reply, reply_ts), unsafe_allow_html=True)
            st.session_state["messages"].append(
                {"role": "assistant", "content": reply, "time": reply_ts}
            )
        st.session_state["active_pending"] = None
    else:
        # Still buffering. How long to stay silent before showing the
        # typing indicator depends on whether the latest message -- combined
        # with any incomplete fragment(s) right before it -- looks like a
        # finished thought or not; see the module docstring.
        if _looks_like_incomplete_fragment(active["completeness_text"]):
            threshold = INCOMPLETE_FRAGMENT_WAIT_SECONDS
        else:
            threshold = TYPING_INDICATOR_DELAY_SECONDS
        if time.time() - active["submitted_at"] >= threshold:
            with st.chat_message("assistant", avatar=ASSISTANT_AVATAR):
                st.markdown(_TYPING_DOTS_HTML, unsafe_allow_html=True)
        time.sleep(0.3)
        st.rerun()
