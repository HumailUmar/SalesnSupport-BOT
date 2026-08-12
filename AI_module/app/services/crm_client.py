"""Shared HTTP client for Engine Room's CRM bridge (ARCHITECTURE.md §3.1).

**Two contracts, one Python interface.** This module talks to two different
wire formats depending on how it's constructed, but every public method's
signature and returned-dict shape stays identical either way -- nothing in
``support_pipeline.py``/``negotiation_service.py``/``order_fulfillment_service.py``/
``mode_detector.py``/``order_identifier.py``/``escalation_service.py`` needs to
know or care which one is in play:

- **Legacy/mock contract** (``/crm/client/find``, ``/pricing/quote``,
  ``/negotiation/advance`` with a caller-supplied ``current_stage``, no auth) --
  used only when a caller injects ``http_client=`` directly against
  ``tests/mocks/engine_room.py`` (every test in ``tests/`` does this via
  ``httpx.ASGITransport``). Kept byte-for-byte identical to how this module
  always worked, so the existing 574+ test suite -- which proves this
  module's own decision logic, independent of which Engine Room it talks to
  -- needs zero changes.
- **Real backend contract** (``backend/``, prefix ``/api/v1/engine-room``,
  JWT-only auth) -- used whenever no ``http_client`` is injected (i.e. every
  real run of this module, dev or production). Logs in once with a seeded
  service account (``backend/seed_ai_module_service_account.py``) via
  ``POST /console/api/auth/login``, caches the access token process-wide
  (``_SERVICE_SESSION``), and re-logs-in on 401/near-expiry. Every method
  below maps this module's existing request/response shape onto the real
  backend's actual paths/fields (verified against
  ``backend/ENGINE_ROOM_API.md`` and ``backend/src/schemas/*.py``, not
  guessed) -- pricing's ``extra1/extra2/fixed_cost/discount1/discount2/
  break_even`` six-tuple is a straight rename of backend's
  ``opening_price/second_offer/third_offer/first_discount/second_discount/
  break_even_cost`` (confirmed identical via ``pricing_service.py``'s own
  Excel column-mapping table), and backend's 13-stage ``NegotiationService``
  implements the exact same TRD §4.2.1 ladder this module's own mock/docs
  already describe.

Two failure policies, chosen per endpoint's blast radius (unchanged from
this module's original design, applies identically to both contracts):

- **Fail-open** (``find_client``, ``get_orders``, ``get_app_credentials``):
  read paths called on every inbound message / every support-mode turn. A
  CRM outage degrading these to an empty result (instead of blocking the
  conversation) is the same choice Phase 4's ``mode_detector.find_client``
  already made and Support Bot Script §2's "if mode is ambiguous... no
  active order -> sales mode" implies -- conservative, but keeps the bot
  responsive.
- **Raise ``CrmClientError``** (everything else -- client/order creation,
  comments, status updates, pricing, negotiation, instalments, escalation):
  these are either mutations or numbers the bot is about to quote/act on.
  Silently returning an empty dict here would let the bot claim a comment
  was logged, an order was created, or a price was quoted when none of that
  actually happened -- the exact "incorrect or misleading response" Support
  Bot Script §5 says the unanswered-question rule exists to prevent,
  generalised to every write/quote path. Callers decide how to degrade
  (typically: escalate to a human) rather than the client silently lying.
"""

from __future__ import annotations

import asyncio
import difflib
import re
import time
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

import httpx
from loguru import logger

from app.core.config import settings


# When either side of this integration runs behind a free ngrok tunnel
# (ngrok-free.app / ngrok-free.dev), ngrok serves an HTML "visit site"
# interstitial in place of the real response unless this header is present --
# turning a JSON API call into an unparsable-HTML failure. Harmless to send
# unconditionally (ignored by every non-ngrok host, including the real
# Engine Room backend and tests/mocks/engine_room.py).
_NGROK_SKIP_WARNING_HEADERS = {"ngrok-skip-browser-warning": "true"}


# ─── Engine Room multi-bot scoping ──────────────────────────────────────
# Engine Room hosts several independent "Bots" per tenant, each owning its own
# pricing rules, negotiation stages, instalment settings, payments, CRM clients
# and automation sequences. Every record these endpoints CREATE is tagged with
# the `bot_id` query parameter; without it the record lands untagged, and
# untagged data is shown under every bot's workspace -- so a second bot's
# conversations cannot be told apart from the first's.
#
# The exact paths agreed with the Engine Room team. Endpoints deliberately NOT
# here (`/negotiation/advance`, `/negotiation/status/{id}`,
# `/instalments/{plan_id}/schedule`, `/payments/status/{id}`, the per-client
# and per-order CRM reads) locate their row by conversation/plan/payment/client
# id, which already identifies it uniquely.
#
# The parameter is OPTIONAL on all of them: Engine Room accepts these calls
# without it and falls back to tenant-wide behaviour, so a product with no
# linked bot behaves exactly as it did before this existed.
_BOT_SCOPED_PATHS = frozenset(
    {
        "/api/v1/engine-room/crm/client",          # GET find_client / POST create_client
        # GET list_clients -- the support-client roster. Scoped for the
        # obvious reason: unscoped it returns a second bot's clients.
        "/api/v1/engine-room/crm/clients",
        "/api/v1/engine-room/crm/order",           # POST create_order
        "/api/v1/engine-room/negotiation/start",
        "/api/v1/engine-room/payments/create-link",
        "/api/v1/engine-room/instalments/create",
        "/api/v1/engine-room/instalments/calculate",
        # Pricing reads. `/pricing/rules` is this module's actual pricing call
        # -- it pulls the catalogue and matches locally (`match_pricing_rule`),
        # so it is what needs bot scoping here even though Engine Room's list
        # names `/pricing/calculate` and `/pricing/bundle` (which this module
        # does not call). All three are listed so the table stays a faithful
        # copy of the contract if the pricing path ever moves server-side.
        "/api/v1/engine-room/pricing/rules",
        "/api/v1/engine-room/pricing/calculate",
        "/api/v1/engine-room/pricing/bundle",
        # Automation sequences -- contract rows this module has no caller for
        # yet (Engine Room drives its own follow-up automation); listed so a
        # future caller is scoped correctly by construction.
        "/api/v1/engine-room/automation/trigger",
        "/api/v1/engine-room/automation/opt-out",
        # Generic scenario matching (Engine Room's "AI_module Generic SaaS
        # Refactor Brief" item 2, 2026-08-06) -- tenant AND bot scoped, unlike
        # the legacy `/question-bank/match-intent` endpoint (tenant only, no
        # bot_id, deliberately left unscoped and untouched below since it's
        # the academic tenant's own retained legacy path, not a new call site
        # of this module's).
        "/api/v1/engine-room/scenarios/match",
        "/api/v1/engine-room/scenarios",
    }
)


class CrmClientError(Exception):
    """Raised when a non-fail-open Engine Room call errors.

    Per ARCHITECTURE.md §3.3, every Engine Room error response is
    ``{"error_code": "...", "message": "..."}`` -- carried through here
    when available, otherwise filled in from the transport-level failure.
    """

    def __init__(self, message: str, *, error_code: str = "request_failed", status_code: int | None = None):
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.status_code = status_code


# ─── Real-backend service session (module-wide, not per-CrmClient-instance --
# a fresh CrmClient() is constructed on nearly every call site, so caching the
# JWT anywhere less than process-global would mean logging in on every single
# Engine Room call) ─────────────────────────────────────────────────────────


class _ServiceSession:
    """Caches the access token (and the tenant_id it embeds) from logging in
    as the seeded Engine Room service account. Thread/task-safe via a lock so
    concurrent requests don't all trigger their own login on a cold cache."""

    def __init__(self) -> None:
        self._token: str | None = None
        self._tenant_id: str | None = None
        self._expires_at: float = 0.0
        self._lock = asyncio.Lock()

    async def get(self, *, base_url: str, timeout: float, force_refresh: bool = False) -> tuple[str | None, str]:
        if not force_refresh and self._token and time.monotonic() < self._expires_at:
            return self._token, self._resolved_tenant_id()
        async with self._lock:
            if not force_refresh and self._token and time.monotonic() < self._expires_at:
                return self._token, self._resolved_tenant_id()
            email = settings.engine_room_service_email
            password = settings.engine_room_service_password
            if not email or not password:
                logger.warning(
                    "engine_room_service_email/password not configured -- calling "
                    "the real Engine Room backend unauthenticated (every call will 401)"
                )
                return None, self._resolved_tenant_id()
            try:
                async with httpx.AsyncClient(base_url=base_url, timeout=timeout) as client:
                    resp = await client.post(
                        "/console/api/auth/login",
                        json={"email": email, "password": password},
                        headers=_NGROK_SKIP_WARNING_HEADERS,
                    )
                    resp.raise_for_status()
                    body = resp.json()
            except Exception as exc:
                logger.error(
                    "Engine Room service-account login failed: {}", _transport_error_message(exc)
                )
                return None, self._resolved_tenant_id()
            data = body.get("data", body) if isinstance(body, dict) else {}
            token = data.get("access_token")
            expires_in = data.get("expires_in") or 900
            tenants = data.get("tenants") or []
            tenant_id = (tenants[0].get("tenant_id") if tenants else None) or settings.engine_room_tenant_id or None
            self._token = token
            self._tenant_id = tenant_id
            # Refresh 30s before actual expiry so an in-flight request never
            # races a token that just went stale.
            self._expires_at = time.monotonic() + max(float(expires_in) - 30, 30)
            return token, self._resolved_tenant_id()

    def _resolved_tenant_id(self) -> str:
        return self._tenant_id or settings.engine_room_tenant_id or ""


_SERVICE_SESSION = _ServiceSession()


def _transport_error_message(exc: Exception) -> str:
    """A never-empty description of a failed HTTP call.

    ``str(httpx.ReadTimeout())`` and several other httpx transport errors are
    the EMPTY STRING, so the error surfaced to operators read literally
    "Order creation failed: " with no cause -- which is how a hung Engine Room
    looked identical to a bug on this side for an entire debugging session."""
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def _synthetic_client_id(conversation_id: str) -> str:
    """Backend requires a client_id on several calls this module doesn't
    always have one for yet (a brand-new prospect, no CRM record created
    until payment confirms) -- same fallback shape
    ``payment_controller.py``'s own ad-hoc-payment-link path already uses."""
    return f"prospect-{conversation_id}"


def _conversation_id_from_order_ref(order_id: str) -> str:
    """``order_id`` here is always this module's own payment reference,
    ``"QUOTE-<conversation_id>"`` (``support_pipeline.payment_reference_for``)
    -- recover the conversation_id backend's payment/instalment endpoints
    actually key off."""
    if order_id.startswith("QUOTE-"):
        return order_id[len("QUOTE-") :]
    return order_id


# The two values the backend's ``client_region`` enum accepts.
REGION_UAE = "UAE"
REGION_INTERNATIONAL = "International"

# Shared alias sets -- the single source of truth for "does this text mean the
# client is in the UAE?", used both here and by
# ``negotiation_service.detect_client_region``. Kept in one place so the two
# can't drift.
#
# GCC -> UAE is not a new assumption: ``PricingService.GCC_COUNTRY_CODES`` on
# the backend already prices GCC as UAE, which this function's original
# docstring cited. The original list held only 7 entries and matched the WHOLE
# stripped string, so "i'm from dubai" fell through to International.
UAE_REGION_ALIASES = frozenset({
    "uae", "u.a.e", "u a e", "united arab emirates", "emirati", "emirates",
    "dubai", "abu dhabi", "abudhabi", "sharjah", "ajman", "fujairah",
    "ras al khaimah", "rak", "umm al quwain", "al ain",
})
GCC_REGION_ALIASES = frozenset({
    "saudi", "saudi arabia", "ksa", "riyadh", "jeddah",
    "qatar", "doha", "kuwait", "bahrain", "manama", "oman", "muscat",
})


# UAE dialling code, and the local mobile prefixes a UAE client types when
# they omit it ("0501234567" / "501234567").
_UAE_DIAL_CODE = "971"
_UAE_LOCAL_MOBILE_PREFIXES = ("50", "52", "54", "55", "56", "58")

# The other five GCC dialling codes. These price as UAE, for exactly the
# reason ``GCC_REGION_ALIASES`` above already does -- Engine Room's own
# ``PricingService.GCC_COUNTRY_CODES`` prices GCC as UAE.
#
# Without them the two ways of deciding the same thing DISAGREED: a client who
# typed "I'm Bahraini" was priced as UAE (the alias set), while the identical
# client recognised only by their +973 number was priced as International
# (this function). Live: a Bahraini client asking for a Marketing Assignment
# -- a task that exists on the UAE sheet and not the International one -- was
# told a human would have to price it by hand, because the region filter had
# already ruled the only matching row out.
_GCC_DIAL_CODES = (
    "966",  # Saudi Arabia
    "973",  # Bahrain
    "965",  # Kuwait
    "968",  # Oman
    "974",  # Qatar
)


def normalize_phone(value: str | None) -> str | None:
    """Canonicalise a phone number to ``+<digits>`` for storage, or ``None``
    when ``value`` isn't phone-like at all (a widget visitor token such as
    ``visitor_9f2a3b``, or blank).

    The ``+`` is optional on input -- clients type ``+971501234567`` or
    ``971501234567``, with or without spaces/dashes/parentheses -- and is
    always added when storing, so one client never ends up as two records
    that differ only by punctuation. A ``00`` international prefix is
    rewritten to ``+``.

        "+971 50 123 4567" -> "+971501234567"
        "971501234567"     -> "+971501234567"
        "00971501234567"   -> "+971501234567"
        "visitor_9f2a3b"   -> None
    """
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    # A token carrying letters isn't a phone number -- leave it to the caller.
    if re.search(r"[A-Za-z]", raw):
        return None
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) < 7:
        return None
    return f"+{digits}"


def same_phone(a: str | None, b: str | None) -> bool:
    """True when two phone-ish values are the same number written differently
    (``"971501234567"`` vs ``"+971 50 123 4567"``).

    Used for visitor-token matching so normalising storage doesn't orphan
    conversations saved before normalisation existed -- both sides are
    normalised before comparing, and non-phone tokens fall back to an exact
    string match."""
    if a is None or b is None:
        return a == b
    na, nb = normalize_phone(a), normalize_phone(b)
    if na and nb:
        return na == nb
    return str(a).strip() == str(b).strip()


def detect_region_from_phone(phone: str | None) -> str | None:
    """Derive the pricing region from the client's phone number.

    ``"UAE"`` for a +971 number (or a bare UAE mobile like ``0501234567``),
    **or any other GCC number** -- Saudi, Bahrain, Kuwait, Oman, Qatar, which
    Engine Room's own pricing service prices as UAE and which this module's
    free-text ``nationality`` path already treated that way.
    ``"International"`` for any other real number, and ``None`` when there's
    no usable number at all -- a widget visitor token like
    ``visitor_9f2a...``, or a blank field.

    ``None`` matters: it means "unknown", and the pricing matcher then skips
    the region filter instead of guessing. Guessing is precisely what the old
    ``_to_client_region`` unknown-means-UAE default did, and why every client
    was priced at UAE rates.

    This is how region gets known at all -- the bot deliberately never asks
    for it in conversation. On WhatsApp the number arrives with the message;
    in the Streamlit demo it's the sidebar phone field.
    """
    if not phone:
        return None
    # Keep digits only; a leading "+" or "00" international prefix is noise.
    digits = re.sub(r"\D", "", str(phone))
    if digits.startswith("00"):
        digits = digits[2:]
    # Too short to be a real number (or a non-numeric visitor token that
    # happened to contain a stray digit) -> unknown, don't guess.
    if len(digits) < 7:
        return None
    if digits.startswith(_UAE_DIAL_CODE):
        return REGION_UAE
    # The rest of the GCC prices as UAE -- same rule the free-text
    # nationality path already applied, and the same rule Engine Room's own
    # pricing service applies. See _GCC_DIAL_CODES.
    if digits.startswith(_GCC_DIAL_CODES):
        return REGION_UAE
    # Local UAE format with no country code: 05xxxxxxxx or 5xxxxxxxx.
    local = digits[1:] if digits.startswith("0") else digits
    if len(local) == 9 and local.startswith(_UAE_LOCAL_MOBILE_PREFIXES):
        return REGION_UAE
    return REGION_INTERNATIONAL


def _to_client_region(nationality: str | None) -> str:
    """Backend's ``client_region`` is a strict ``"UAE"`` | ``"International"``
    enum (``NegotiationStartRequest``/``PricingRequest``). This module's own
    ``nationality`` field is free text -- map the UAE/GCC-ish spellings a
    client might actually type to ``"UAE"``, everything else to
    ``"International"``, matching ``PricingService.GCC_COUNTRY_CODES``'
    own UAE-or-GCC-means-UAE-pricing rule on the backend side.

    **Only a fallback for the free-text ``nationality`` argument, and only a
    soft tiebreak.** The real region comes from the client's phone number
    (``detect_region_from_phone``) and is stored on
    ``Conversation.client_region``; that value is what feeds the matcher's hard
    region filter. This unknown-means-UAE default must never decide a real
    price -- it is exactly how every client came to be priced at UAE rates.
    """
    if not nationality:
        return REGION_UAE
    value = " ".join(nationality.strip().lower().split())
    if value in UAE_REGION_ALIASES or value in GCC_REGION_ALIASES:
        return REGION_UAE
    # Substring (word-boundary) pass so a sentence like "i'm from dubai"
    # resolves, not just the bare token.
    for alias in (*UAE_REGION_ALIASES, *GCC_REGION_ALIASES):
        if re.search(rf"\b{re.escape(alias)}\b", value):
            return REGION_UAE
    return REGION_INTERNATIONAL


def _parse_date_or_default(value: Any, *, days_from_now: int) -> str:
    """Best-effort parse of a freeform deadline/due-date string into an ISO
    date backend's strict ``date`` fields require; falls back to a
    reasonable default when unparseable (this module's own
    ``Conversation.confirmed_deadline``/instalment due dates are free text
    or already-ISO, never guaranteed strict ISO)."""
    if value:
        text = str(value).strip()
        for fmt in (
            "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d-%m-%Y", "%d/%m/%Y",
            # Written months. `Conversation.confirmed_deadline` keeps the
            # client's OWN wording ("3 aug 2026", "20 August 2026"), and a
            # caller that passes it instead of the ISO twin used to fall
            # straight through to the +N-days default -- turning a real
            # client-stated deadline into an invented one, silently.
            "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y",
            "%d %b, %Y", "%d %B, %Y", "%b %d, %Y", "%B %d, %Y",
        ):
            try:
                return datetime.strptime(text[:19], fmt).date().isoformat()
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(text).date().isoformat()
        except ValueError:
            pass
        logger.warning(
            "deadline_unparseable value={!r} -- falling back to +{} days; the "
            "caller should be passing the ISO form",
            text, days_from_now,
        )
    return (date.today() + timedelta(days=days_from_now)).isoformat()


def _map_order(order: dict[str, Any]) -> dict[str, Any]:
    """Backend's ``OrderResponse`` (``order_id``, ``task_name``, ``deadline``,
    ``revised_deadline``, ...) onto the field names
    ``services/order_identifier.py`` actually reads (``id``, ``task``/
    ``service_name``, ``status``, ``deadline_date``, ``revised_deadline_date``)
    -- keeps every original field too, so nothing downstream that happens to
    read a raw backend field name breaks either."""
    return {
        **order,
        "id": order.get("order_id") or order.get("id"),
        "task": order.get("task_name") or order.get("task"),
        "deadline_date": order.get("deadline") or order.get("deadline_date"),
        "revised_deadline_date": order.get("revised_deadline") or order.get("revised_deadline_date"),
    }


# Minimum fraction of a pricing rule's own task_name WEIGHT (see
# _token_weights) that the client's description must cover for the rule to be
# considered at all. Half the identifying mass: enough that a client naming the
# distinctive word and omitting a generic one still matches ("operations
# management" -> "Operations Management Report"), while a bare generic word
# still cannot ("assignment" alone covers only its own small weight, so it
# never matches a specific multi-word row).
#
# This is a floor for *eligibility* only -- ranking is by score, so the better
# match still wins among everything that clears it. It was 0.6 against
# unweighted token counts; weighting redistributes the mass toward rare words,
# which made missing one rare word (a typo'd "report") fatal at 0.6.
_PRICING_MATCH_THRESHOLD = 0.5


def _tokenize_task(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _token_weights(rules: list[dict[str, Any]]) -> dict[str, float]:
    """Inverse document frequency over the catalogue's own ``task_name``s.

    Scoring every token equally is what made "Operations Management Report"
    (AED 2200) and "Business Management Assignment" (AED 1500) tie exactly on
    a client who wrote "business management ... report": both matched two of
    their three tokens, and the tiebreak below then picked the pricier row.
    But the two matched tokens are not equally informative -- "management"
    appears in four rows, while "operations" appears in exactly one and is
    precisely what the client did NOT say.

    So a token's weight is 1/(rows containing it): the rarer a word is in the
    catalogue, the more it identifies a specific task, and MISSING a rare word
    is strong evidence the client meant something else. Nothing is
    hardcoded -- the weights come from whatever rows Engine Room returns."""
    frequency: Counter[str] = Counter()
    for rule in rules:
        frequency.update(_tokenize_task(rule.get("task_name", "")))
    return {token: 1.0 / count for token, count in frequency.items()}


def _token_matches(token: str, client_tokens: set[str]) -> bool:
    """Exact match, or a near-match for a longer word -- clients typo the task
    they are trying to buy ("assignement", "reoprt", "disertation") and losing
    the whole word over one transposed letter distorts the score."""
    if token in client_tokens:
        return True
    if len(token) < 5:
        # Too short for edit distance to mean anything ("essay"/"exam").
        return False
    return any(
        abs(len(candidate) - len(token)) <= 2
        and difflib.SequenceMatcher(None, token, candidate).ratio() >= 0.85
        for candidate in client_tokens
    )


def _university_token_matches(rule_token: str, client_token: str) -> bool:
    """True for an exact/prefix match (the existing abbreviation-expansion
    case, e.g. "met" -> "metropolitan"), or a close typo of a long-enough
    word.

    Live transcript: a client typed "university of lecester" (one letter
    missing) for "University of Leicester" -- a real row in the catalogue --
    and :func:`_university_rank`'s old strict ``rule_token.startswith
    (client_token)`` check failed on "leicester"/"lecester" (the missing
    letter breaks prefix alignment), so the WHOLE match failed:
    :func:`match_pricing_rule`'s Stage 3 university ladder returns ``None``
    outright when a known university clears no tier at all, which discarded
    a task-name match that had otherwise succeeded. Same failure mode this
    module already tolerates for the task name itself
    (:func:`_token_matches`, "assignement"/"disertation") -- reused here at
    the same 0.85-similarity, 5+-character threshold rather than inventing a
    second tuning."""
    if rule_token.startswith(client_token):
        return True
    if len(client_token) < 5 or len(rule_token) < 5:
        return False
    return (
        abs(len(rule_token) - len(client_token)) <= 2
        and difflib.SequenceMatcher(None, rule_token, client_token).ratio() >= 0.85
    )


# Wildcard rows in pricing_rules: literal strings, not SQL NULL.
ANY_UNIVERSITY = "Any University"
ANY_DEGREE = "Any Degree"


def _normalize_university(value: str | None) -> str:
    value = " ".join((value or "").strip().lower().split())
    value = re.sub(r"[^\w\s]", "", value)
    return value[4:] if value.startswith("the ") else value


# Words so common across institution names ("University of X", "X
# University", "X College") that naming only one of them says nothing about
# WHICH institution is meant -- the same role `_token_weights` plays for
# task names, but these are frequent enough in practice (present in most
# rows of most catalogues) that a fixed stopword list is simpler and just
# as effective as computing per-catalogue rarity for this specific field.
# Generic across any business that has institutions/branches, not
# education-specific vocabulary tied to one tenant.
_GENERIC_UNIVERSITY_WORDS = frozenset({
    "university", "college", "institute", "institution", "school",
    "academy", "of", "the",
})


def _university_rank(rule_university: str | None, client_university: str | None) -> int:
    """3 = exact row, 2 = the client's abbreviation/partial name expands to
    this row ("Cardiff Met" -> "Cardiff Metropolitan University", "lecester"
    -> "University of Leicester"), 1 = the "Any University" wildcard row,
    0 = no match.

    Live transcript: a client asked for their university simply replied
    "lecester" -- no "University of" prefix at all, which is at least as
    common in casual speech as the full name ("I study at Leicester", not
    "I study at the University of Leicester"). The OLD tier-2 check
    compared tokens POSITIONALLY from index 0
    (``rule_tokens[i].startswith(client_tokens[i])``), which only ever
    worked when the client's wording shared the rule's LEADING words (a
    real abbreviation like "Cardiff Met") -- a client who names only the
    university's distinguishing word, dropping the generic "University of"
    prefix entirely, could never align to position 0 and always scored 0,
    even with PERFECT spelling. Tier 2 now strips generic institution
    words from both sides first (they carry no distinguishing signal --
    the same reasoning `_token_weights` applies to "assignment"/"report" in
    task names, as a fixed list here rather than a computed one) and
    matches what's left order-independently, each rule word consumable by
    at most one client word, via :func:`_university_token_matches` (which
    already covers exact/abbreviation-prefix/typo). A client who said
    ONLY generic words (e.g. just "university") carries no signal and
    cannot reach tier 2 this way."""
    rule_norm = _normalize_university(rule_university)
    client_norm = _normalize_university(client_university)
    if rule_norm and client_norm and rule_norm == client_norm:
        return 3
    if rule_norm == _normalize_university(ANY_UNIVERSITY):
        return 1
    if rule_norm and client_norm:
        rule_words = [t for t in rule_norm.split() if t not in _GENERIC_UNIVERSITY_WORDS]
        client_words = [t for t in client_norm.split() if t not in _GENERIC_UNIVERSITY_WORDS]
        if client_words and rule_words:
            available = list(rule_words)
            matched_all = True
            for client_word in client_words:
                for idx, rule_word in enumerate(available):
                    if _university_token_matches(rule_word, client_word):
                        del available[idx]
                        break
                else:
                    matched_all = False
                    break
            if matched_all:
                return 2
    return 0


def _degree_rank(rule_degree: str | None, client_degree: str | None) -> int:
    """3 = exact row, 2 = the client's degree contains the row's ("MSc
    Healthcare" -> an "MSc" row), 1 = the ``"Any Degree"`` wildcard row,
    0 = no match.

    Deliberately the same shape as :func:`_university_rank`, and deliberately
    ONE rank looser: degree strings are far more variable than university
    names ("MBA", "MBA Programme", "Masters of Business Administration"), so
    a containment match earns tier 2 rather than requiring the prefix-token
    expansion universities use. Anything that still misses falls to the
    wildcard row, and only a catalogue with no wildcard row at all can turn a
    degree mismatch into "no quote".
    """
    rule_norm = _normalize_university(rule_degree)
    client_norm = _normalize_university(client_degree)
    if rule_norm and client_norm and rule_norm == client_norm:
        return 3
    if rule_norm == _normalize_university(ANY_DEGREE):
        return 1
    if rule_norm and client_norm:
        rule_tokens = set(rule_norm.split())
        client_tokens = set(client_norm.split())
        if rule_tokens and rule_tokens.issubset(client_tokens):
            return 2
        if client_tokens and client_tokens.issubset(rule_tokens):
            return 2
    return 0


def _region_for_university(rules: list[dict[str, Any]], university: str | None) -> str | None:
    """The pricing region a known university unambiguously implies, or ``None``.

    ``pricing_rules`` is keyed on (``task_name``, ``client_region``,
    ``university``), and in practice a given university's rows all sit in one
    region -- Northumbria University appears only as ``International``, ARU only
    as ``UAE``. So the university is a STRONGER region signal than the client's
    phone number: a UAE-phone client studying at Northumbria is an
    International order, because that is the only region Northumbria is priced
    in. Returns that region only when every EXACT/abbreviation row for the
    university agrees on it (rank >= 2 -- wildcard ``"Any University"`` rows are
    ignored, they say nothing about a specific university's region); a
    university that spans BOTH regions (e.g. University of Leicester) returns
    ``None`` so the phone-derived region still disambiguates, and an unknown
    university returns ``None`` so the phone region is used unchanged. This can
    only ever pick the region that actually HAS the client's university+task
    row -- it never reintroduces the cross-region highest-price fallback the
    hard filter was added to kill, because it is scoped to one named
    university's own rows."""
    if not university:
        return None
    regions = {
        (rule.get("client_region") or "").strip().upper()
        for rule in (rules or [])
        if rule.get("is_active") is not False
        and _university_rank(rule.get("university"), university) >= 2
        and (rule.get("client_region") or "").strip()
    }
    return next(iter(regions)) if len(regions) == 1 else None


def match_pricing_rule(
    rules: list[dict[str, Any]],
    *,
    task_text: str,
    preferred_region: str | None = None,
    client_region: str | None = None,
    university: str | None = None,
    degree: str | None = None,
) -> dict[str, Any] | None:
    """Pick the ``pricing_rules`` row whose ``task_name`` best matches a
    client's free-form task description, or ``None`` if none clears
    ``_PRICING_MATCH_THRESHOLD``.

    Engine Room's real ``pricing_rules`` table keys on ``task_name`` holding
    the FULL task (subject + type, e.g. "Business Management Assignment"),
    and its ``POST /pricing/calculate`` endpoint additionally requires a
    university to resolve a row. Rather than force the bot to ask for a
    university (which the sales flow deliberately doesn't collect), this
    matches the client's description against the ``task_name`` values from
    ``GET /pricing/rules`` directly -- so a task that genuinely exists in
    the table is priced without a university, and only a task truly absent
    from the table falls through to the unpriceable-task escalation.

    Scoring is asymmetric containment (fraction of the RULE's tokens present
    in the client's text) so conversational filler on the client side
    ("i have an assignment - related to business management") doesn't dilute
    the score.

    ``client_region`` (derived from the client's phone number, see
    ``detect_region_from_phone``) is a HARD FILTER when known: rows for the
    other region are dropped, and no match means no quote. ``preferred_region``
    is the older soft tiebreak and is kept only so existing callers behave
    identically -- it is NOT a filter. That distinction is the fix for the
    original bug: region used to be merely the second element of the sort key,
    so when no row matched the region the tiebreak fell through to the HIGHEST
    ``opening_price`` across all regions, quoting an International price to a
    UAE client.

    ``university`` is likewise only applied when known, via a ladder: an exact
    row, else the client's abbreviation expanding to a row ("Cardiff Met" ->
    "Cardiff Metropolitan University"), else the ``"Any University"`` wildcard
    row. Nothing in the ladder means no quote.

    When both are ``None`` -- a visitor token with no usable phone number, a
    conversation predating these fields, or the legacy/mock contract -- both
    stages are skipped entirely and this behaves exactly as it did before.

    Semester-based / module-bundle rows (``is_semester_based`` /
    ``is_module``) are matched and quoted from their raw six negotiation
    fields like any other row; if Engine Room's ``/pricing/calculate`` would
    apply extra multipliers to those, that refinement is deferred (documented
    here rather than silently assumed correct)."""
    client_tokens = _tokenize_task(task_text)
    if not client_tokens:
        return None
    want_region = (preferred_region or "").strip().upper()

    # Stage 1 -- task_name containment, weighted by how identifying each of the
    # rule's own words is across the catalogue (see _token_weights), and
    # tolerant of typos (_token_matches). Still "what fraction of this rule did
    # the client actually say?", just counting the rare words for more than the
    # words half the catalogue shares.
    weights = _token_weights([r for r in (rules or []) if r.get("is_active") is not False])
    candidates: list[dict[str, Any]] = []
    for rule in rules or []:
        if rule.get("is_active") is False:
            continue
        rule_tokens = _tokenize_task(rule.get("task_name", ""))
        if not rule_tokens:
            continue
        total = sum(weights.get(token, 1.0) for token in rule_tokens)
        matched = sum(
            weights.get(token, 1.0)
            for token in rule_tokens
            if _token_matches(token, client_tokens)
        )
        score = matched / total if total else 0.0
        # Strictly greater: the client must have covered MORE than half a
        # rule's identifying weight. At >=, a client saying "business
        # management assignment" matched a "Marketing Assignment" row on the
        # shared word alone whenever the catalogue was small enough for
        # "assignment" to carry half that row's weight.
        if score <= _PRICING_MATCH_THRESHOLD:
            continue
        candidates.append({"_rule": rule, "_score": score, "_tokens": len(rule_tokens)})
    if not candidates:
        return None

    # Stage 2 -- region hard filter (only when the region is actually known).
    # A KNOWN university that is priced in exactly one region overrides the
    # phone-derived region: the university is the stronger signal, and the
    # phone region often disagrees for an overseas university (a UAE-phone
    # client at Northumbria, priced only as International). This never widens
    # the search beyond the client's own university+task rows, so the hard
    # filter's anti-"highest price across regions" guarantee still holds.
    effective_region = client_region
    if client_region:
        implied = _region_for_university(rules or [], university)
        if implied:
            effective_region = implied
        wanted = effective_region.strip().upper()
        candidates = [
            c for c in candidates
            if (c["_rule"].get("client_region") or "").strip().upper() == wanted
        ]
        if not candidates:
            return None

    # Stage 3 -- university ladder (only when a university is actually known).
    if university:
        ranked = [(c, _university_rank(c["_rule"].get("university"), university)) for c in candidates]
        for tier in (3, 2, 1):
            tier_matches = [c for c, rank in ranked if rank == tier]
            if tier_matches:
                candidates = tier_matches
                break
        else:
            return None

    # Stage 3b -- degree ladder (only when the degree is actually known).
    # DSS Script S2 Scenario A: "Check pricing table using: University +
    # Degree + Task Name". Same skip-when-None discipline as the two stages
    # above, so every legacy caller (and the whole mock/test contract, which
    # passes no degree) is byte-identical.
    #
    # Unlike the university ladder this NEVER returns None on a total miss:
    # the catalogue's rows are degree-specific ("ARU MBA", "ARU DBA") but a
    # client's stated degree is free text, and refusing to quote because
    # "MBA Programme" didn't rank against an "MBA" row would turn a
    # cosmetic mismatch into an unpriceable-task escalation. A miss simply
    # leaves the candidate set as the university ladder left it.
    if degree:
        ranked_degree = [(c, _degree_rank(c["_rule"].get("degree"), degree)) for c in candidates]
        for tier in (3, 2, 1):
            tier_matches = [c for c, rank in ranked_degree if rank == tier]
            if tier_matches:
                candidates = tier_matches
                break

    # Stage 4 -- existing tiebreak. Inert once Stage 2 has run (every survivor
    # already matches the region), but kept so the legacy path is byte-identical.
    best: dict[str, Any] | None = None
    best_key: tuple[float, int, int, float] | None = None
    for c in candidates:
        rule = c["_rule"]
        region_match = 1 if (rule.get("client_region") or "").strip().upper() == want_region else 0
        key = (c["_score"], region_match, c["_tokens"], float(rule.get("opening_price") or 0.0))
        if best_key is None or key > best_key:
            best, best_key = rule, key
    return best


class CrmClient:
    """Thin async wrapper around every Engine Room CRM-bridge endpoint.

    ``http_client`` lets tests wire this straight to the mock ASGI app via
    ``httpx.ASGITransport`` (see ``tests/mocks/engine_room.py::build_async_client``)
    with no real socket -- exactly like ``mode_detector.find_client`` always
    did -- and switches every method below onto the legacy/mock contract
    described in this module's own docstring. When omitted (every real run),
    a real ``httpx.AsyncClient`` is opened against ``base_url`` (the real
    backend) per call, with JWT auth via ``_SERVICE_SESSION``.
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
        http_client: httpx.AsyncClient | None = None,
        bot_id: str | None = None,
        product_id: str | None = None,
    ) -> None:
        self._base_url = (base_url or settings.engine_room_base_url).rstrip("/")
        self._api_key = api_key if api_key is not None else settings.engine_room_api_key
        self._timeout = timeout if timeout is not None else settings.engine_room_timeout_seconds
        self._injected_client = http_client
        self._bot_id = (bot_id or "").strip() or None
        # Diagnostics only -- never sent on the wire. Carried so the
        # "this record landed untagged" warning below can name the product
        # whose config is missing the link, which is the one thing needed to
        # fix it (see `_with_bot_id`).
        self._product_id = (product_id or "").strip() or None

    @classmethod
    def for_config(cls, customer_config: Any | None, **kwargs: Any) -> "CrmClient":
        """A client scoped to the Engine Room bot behind ``customer_config``.

        The one place a ``bot_id`` is read off a product config -- call sites
        say *which product* they are acting for and never handle the id
        themselves, the same rule the payment-gateway names follow. A config
        with no linked bot (``None``, or a product created before the link
        existed) produces an unscoped client, i.e. exactly today's behaviour.
        """
        kwargs.setdefault("product_id", getattr(customer_config, "id", None))
        return cls(bot_id=getattr(customer_config, "engine_room_bot_id", None), **kwargs)

    # ═══════════════════════════════════════════════════════════════════
    # Legacy/mock contract transport (unchanged from this module's
    # original implementation) -- only ever used when ``http_client`` is
    # injected, i.e. only from tests.
    # ═══════════════════════════════════════════════════════════════════

    def _legacy_headers(self) -> dict[str, str]:
        headers = dict(_NGROK_SKIP_WARNING_HEADERS)
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def _legacy_send(
        self, method: str, path: str, *, json: dict[str, Any] | None = None, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        assert self._injected_client is not None
        return await self._injected_client.request(
            method, path, json=json, params=params, headers=self._legacy_headers()
        )

    async def _legacy_fail_open(self, method: str, path: str, *, json=None, params=None, default: Any) -> Any:
        try:
            resp = await self._legacy_send(method, path, json=json, params=params)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            logger.warning("Engine Room (mock) {} {} failed, failing open: {}", method, path, exc)
            return default

    async def _legacy_raise_on_error(self, method: str, path: str, *, json=None, params=None) -> dict[str, Any]:
        try:
            resp = await self._legacy_send(method, path, json=json, params=params)
        except Exception as exc:
            raise CrmClientError(_transport_error_message(exc), error_code="network_error") from exc
        if resp.status_code >= 400:
            body: dict[str, Any] = {}
            try:
                body = resp.json()
            except Exception:
                pass
            raise CrmClientError(
                body.get("message", f"Engine Room {method} {path} returned {resp.status_code}"),
                error_code=body.get("error_code", "request_failed"),
                status_code=resp.status_code,
            )
        return resp.json()

    # ═══════════════════════════════════════════════════════════════════
    # Real-backend contract transport -- JWT session, one retry on 401.
    # ═══════════════════════════════════════════════════════════════════

    def _with_bot_id(self, path: str, params: dict[str, Any] | None) -> dict[str, Any] | None:
        """Add ``?bot_id=`` to a bot-scoped request, or leave it untouched.

        Applied in the transport rather than at each method so no call site
        ever handles the id, and so the contract lives in exactly one table
        (:data:`_BOT_SCOPED_PATHS`). Omits the parameter entirely when this
        client has no bot -- the param is optional on every endpoint and
        Engine Room falls back to tenant-wide behaviour without it, which is
        what an unlinked product must keep doing. An explicit ``bot_id``
        already in ``params`` wins.

        Both outcomes are LOGGED, because the failure mode here is silent by
        construction: an unscoped call succeeds, the record is created, and
        the only symptom is that it shows under *every* bot's workspace in
        Engine Room days later. ``engine_room_call_unscoped`` names the
        product whose ``CustomerConfig.engine_room_bot_id`` is missing, which
        is the whole diagnosis (`python -m app.cli diag bot-scoping` reads the
        same field without needing a live call).
        """
        # An explicit ``bot_id=None`` in ``params`` is a caller opting OUT of
        # scoping for this one call (``find_client``'s untagged-client
        # fallback). The key is stripped rather than sent, because an empty
        # ``?bot_id=`` is a different request from no parameter at all.
        if params is not None and "bot_id" in params and params["bot_id"] is None:
            return {k: v for k, v in params.items() if k != "bot_id"} or None
        if path not in _BOT_SCOPED_PATHS:
            return params
        if params is not None and params.get("bot_id"):
            return params
        if not self._bot_id:
            logger.warning(
                "engine_room_call_unscoped path={} product_id={} -- no "
                "engine_room_bot_id on this product's CustomerConfig; the "
                "record Engine Room creates will be untagged and visible from "
                "every bot's workspace",
                path, self._product_id,
            )
            return params
        logger.debug(
            "engine_room_call_scoped path={} product_id={} bot_id={}",
            path, self._product_id, self._bot_id,
        )
        return {**(params or {}), "bot_id": self._bot_id}

    async def _real_request(
        self, method: str, path: str, *, json: dict[str, Any] | None = None, params: dict[str, Any] | None = None
    ) -> tuple[httpx.Response, str]:
        params = self._with_bot_id(path, params)
        token, tenant_id = await _SERVICE_SESSION.get(base_url=self._base_url, timeout=self._timeout)
        headers = {**_NGROK_SKIP_WARNING_HEADERS, **({"Authorization": f"Bearer {token}"} if token else {})}
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout) as client:
            resp = await client.request(method, path, json=json, params=params, headers=headers)
            if resp.status_code == 401:
                token, tenant_id = await _SERVICE_SESSION.get(
                    base_url=self._base_url, timeout=self._timeout, force_refresh=True
                )
                headers = {**_NGROK_SKIP_WARNING_HEADERS, **({"Authorization": f"Bearer {token}"} if token else {})}
                resp = await client.request(method, path, json=json, params=params, headers=headers)
            return resp, tenant_id

    async def _real_fail_open(self, method: str, path: str, *, json=None, params=None, default: Any) -> Any:
        try:
            resp, _ = await self._real_request(method, path, json=json, params=params)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            logger.warning("Engine Room {} {} failed, failing open: {}", method, path, exc)
            return default

    async def _real_raise_on_error(
        self, method: str, path: str, *, json=None, params=None
    ) -> dict[str, Any]:
        try:
            resp, _ = await self._real_request(method, path, json=json, params=params)
        except Exception as exc:
            raise CrmClientError(_transport_error_message(exc), error_code="network_error") from exc
        if resp.status_code >= 400:
            body: dict[str, Any] = {}
            try:
                body = resp.json()
            except Exception:
                pass
            detail = body.get("detail") if isinstance(body, dict) else None
            if isinstance(detail, str):
                message = detail
            elif isinstance(detail, list):
                # FastAPI's own default 422 validation-error shape --
                # ``[{"loc": [...], "msg": "...", "type": "..."}, ...]`` --
                # was falling all the way through to the generic
                # "Engine Room POST ... returned 422" with the actual
                # rejected-field reason silently discarded, because this
                # branch only ever handled ``detail`` being a plain string.
                # A live order-creation failure logged nothing more useful
                # than "returned 422" for exactly this reason -- the real
                # cause (which field Engine Room's schema rejected) was
                # sitting in the response body the whole time.
                try:
                    message = "; ".join(
                        f"{'.'.join(str(p) for p in item.get('loc', []))}: {item.get('msg', '')}".strip(": ")
                        for item in detail
                        if isinstance(item, dict)
                    ) or None
                except Exception:
                    message = None
            else:
                message = body.get("message") if isinstance(body, dict) else None
            raise CrmClientError(
                message or f"Engine Room {method} {path} returned {resp.status_code}",
                error_code=body.get("error_code", "request_failed") if isinstance(body, dict) else "request_failed",
                status_code=resp.status_code,
            )
        return resp.json()

    async def _real_tenant_id(self) -> str:
        _, tenant_id = await _SERVICE_SESSION.get(base_url=self._base_url, timeout=self._timeout)
        return tenant_id

    # ─── Client ──────────────────────────────────────────────────────

    async def find_client(self, phone_number: str) -> dict[str, Any]:
        """``POST /crm/client/find`` (mock) / ``GET .../crm/client?phone_number=``
        (real) -- called on every inbound message.

        **Retries once UNSCOPED when the bot-scoped lookup misses.** Engine
        Room's filter is a strict ``bot_id == bot_id``, so it 404s for a client
        whose row is untagged -- silently disabling support mode for everyone
        created before their product was linked to a bot, because this call
        fails open: ``detect_mode`` then sees no active orders and treats a
        recurring client as brand new.

        **Engine Room reported this fixed on 29 Jul 2026**
        (`SUPPORT_BOT_IMPLEMENTATION.md` §12.7 -- filter changed to
        ``Or(bot_id == bot_id, bot_id == None)``), and the workaround was
        removed on that basis. It went straight back in: the fix is **not live**
        on the deployment this module talks to. Verified the same day, one
        phone number, two calls, identical apart from the parameter --
        unscoped returns the client with an active order, scoped returns
        **404**. Removing it broke support mode again immediately
        ("I don't see any active orders linked to your account yet." to a
        client with one).

        **Do not remove this again without re-running that two-call check**
        against the live backend. A green code review of their diff is not
        evidence; the deployed service is.
        """
        if self._injected_client is not None:
            return await self._legacy_fail_open(
                "POST", "/crm/client/find", json={"phone_number": phone_number}, default={}
            )
        record = await self._real_fail_open(
            "GET", "/api/v1/engine-room/crm/client", params={"phone_number": phone_number}, default=None
        )
        if not record and self._bot_id:
            record = await self._real_fail_open(
                "GET",
                "/api/v1/engine-room/crm/client",
                # Explicit None = "do not scope this call"; _with_bot_id
                # strips the key rather than sending an empty ?bot_id=.
                params={"phone_number": phone_number, "bot_id": None},
                default=None,
            )
            if record:
                logger.info(
                    "crm_client_found_untagged phone={} bot_id={} -- client exists but "
                    "is not tagged to this bot; found via unscoped fallback",
                    phone_number, self._bot_id,
                )
        if not record:
            return {}
        client_id = record.get("client_id")
        active_orders: list[dict[str, Any]] = []
        if client_id:
            active_orders = await self.get_orders(client_id)
        return {
            "client_id": client_id,
            "is_recurring": bool(record.get("is_recurring")),
            "active_orders": active_orders,
            **record,
        }

    async def get_app_credentials(self, client_id: str) -> dict[str, Any]:
        """``GET /crm/client/{id}/app-credentials`` (mock) / ``GET
        .../crm/credentials/{client_id}`` (real) -- read app username/password
        for Order ID + credentials delivery (Onboarding Guide §19.5).
        Fail-open like ``find_client``/``get_orders``: credentials not being
        ready yet is an expected, retryable state
        (``app_credentials_service.deliver_app_credentials`` handles the
        retry-then-escalate loop), not a hard error.
        """
        if self._injected_client is not None:
            return await self._legacy_fail_open(
                "GET", f"/crm/client/{client_id}/app-credentials", default={}
            )
        return await self._real_fail_open(
            "GET", f"/api/v1/engine-room/crm/credentials/{client_id}", default={}
        )

    async def create_client(
        self,
        *,
        name: str,
        phone: str,
        nationality: str | None = None,
        university: str | None = None,
        degree: str | None = None,
        attributes: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """``POST /crm/client/create`` (mock) / ``POST .../crm/client`` (real)
        -- new client, first order.

        ``attributes`` (Engine Room's "AI_module Generic SaaS Refactor
        Brief" item 4, 2026-08-06): ``ClientCreateRequest`` now carries a
        generic ``attributes: dict[str, str]``, with ``nationality``/
        ``university``/``degree`` kept only as deprecated mirrored fields.
        Both are sent when given -- the named params are NOT removed (the
        existing academic tenant's callers, if any ever pass them, keep
        working byte-identical; today no call site actually does, per
        ``order_fulfillment_service.confirm_payment_and_create_order``'s own
        comment), and a non-academic business's own attributes go through
        the generic dict, which is the one Engine Room's brief says is
        authoritative going forward.

        **Real, live-confirmed bug this closes (2026-08-06)**: the request
        body sent ``"attributes": null`` whenever no attributes were
        collected -- the common case, since most conversations never call
        ``record_client_details`` with anything beyond name/task/deadline.
        Engine Room's real endpoint rejects that outright
        (``body.attributes: Input should be a valid dictionary`` -- their
        schema wants an object or no key at all, never a JSON ``null``),
        which meant `create_client` -- and therefore the entire post-payment
        order-creation flow for any brand-new client -- 400'd every time
        `attributes` was empty. Caught only because a real client's payment
        had genuinely settled and the confirmation flow crashed trying to
        register them. Always send a dict, never ``None``, closing the gap
        the type hint alone didn't catch.
        """
        safe_attributes = attributes if attributes else {}
        if self._injected_client is not None:
            return await self._legacy_raise_on_error(
                "POST",
                "/crm/client/create",
                json={
                    "name": name, "phone": phone, "nationality": nationality,
                    "university": university, "degree": degree, "attributes": safe_attributes,
                },
            )
        tenant_id = await self._real_tenant_id()
        return await self._real_raise_on_error(
            "POST",
            "/api/v1/engine-room/crm/client",
            json={
                "tenant_id": tenant_id,
                "phone_number": phone,
                "full_name": name or "New Client",
                "nationality": nationality,
                "university": university,
                "degree": degree,
                "attributes": safe_attributes,
            },
        )

    async def list_clients(
        self, *, has_orders: bool = True, limit: int = 50
    ) -> list[dict[str, Any]]:
        """``GET /crm/clients`` -- this bot's clients, for the support roster.

        Shipped by Engine Room 29 Jul 2026 (`SUPPORT_BOT_IMPLEMENTATION.md`
        §12.3/§12.7) and served from their local fallback store
        (`LocalCrmClient`/`LocalCrmOrder`) -- the external CRM still has no bulk
        list call, which is the same scope this module's own local derivation
        already assumed, so nothing is lost by preferring it.

        Rows come back as ``{client_id, name, phone, active_order_count,
        last_order_at}``. **Fail-open** (returns ``[]``): the only caller is a
        picker that has a perfectly good local fallback, and an outage there
        must degrade rather than empty the list. Not available on the mock
        contract -- an injected client returns ``[]`` so the existing suite is
        untouched.
        """
        if self._injected_client is not None:
            return []
        result = await self._real_fail_open(
            "GET",
            "/api/v1/engine-room/crm/clients",
            params={"has_orders": "true" if has_orders else "false", "limit": limit},
            default={"clients": []},
        )
        clients = result.get("clients", []) if isinstance(result, dict) else []
        return clients if isinstance(clients, list) else []

    # ─── Orders ──────────────────────────────────────────────────────

    async def get_orders(self, client_id: str) -> list[dict[str, Any]]:
        """``GET /crm/orders?client_id=`` (mock) / ``GET
        .../crm/client/{client_id}/orders`` (real) -- support-mode order
        lookup."""
        if self._injected_client is not None:
            result = await self._legacy_fail_open(
                "GET", "/crm/orders", params={"client_id": client_id}, default={"orders": []}
            )
            return result.get("orders", []) if isinstance(result, dict) else []
        result = await self._real_fail_open(
            "GET",
            f"/api/v1/engine-room/crm/client/{client_id}/orders",
            params={"active_only": "true"},
            default={"orders": []},
        )
        orders = result.get("orders", []) if isinstance(result, dict) else []
        return [_map_order(o) for o in orders]

    async def get_next_due_assignment(self, client_id: str) -> dict[str, Any]:
        """``GET /crm/client/{id}/next-due`` -- the next assignment due on a
        recurring client's module schedule (S1: *"quote from the pricing
        table immediately -- no need to ask"*).

        Returns ``{}`` when there is nothing scheduled, when the client has no
        module schedule loaded, or when the endpoint isn't there yet.
        **Fail-open is the whole design here**: this drives an *optional*
        shortcut. A client we can't pre-empt simply gets asked what they need,
        which is the ordinary flow -- whereas raising would break the funnel
        for every recurring client the moment Engine Room hiccups.

        Engine Room has the data (`module_schedule_service.
        get_next_due_assignment` in their repo) but has not exposed a route
        for it yet, so today this always returns ``{}`` in production. The
        call is written against the agreed contract (`ARCHITECTURE.md` §3.1)
        so the feature lights up the moment the route lands, with no change
        on this side.

        Expected shape: ``{"task_name": ..., "deadline": ...,
        "module_code": ..., "university": ..., "degree": ...}``.
        """
        if self._injected_client is not None:
            result = await self._legacy_fail_open(
                "GET", f"/crm/client/{client_id}/next-due", default={}
            )
        else:
            result = await self._real_fail_open(
                "GET",
                f"/api/v1/engine-room/crm/client/{client_id}/next-due",
                default={},
            )
        if not isinstance(result, dict):
            return {}
        # Accept the value either bare or wrapped, since the route doesn't
        # exist yet and the wrapper is the commoner shape in this API.
        inner = result.get("next_due") or result.get("assignment") or result
        if not isinstance(inner, dict) or not inner.get("task_name"):
            return {}
        return {
            "task_name": inner.get("task_name"),
            "deadline": inner.get("deadline") or inner.get("due_date"),
            "module_code": inner.get("module_code") or inner.get("module"),
            "university": inner.get("university"),
            "degree": inner.get("degree"),
        }

    async def create_order(
        self, *, client_id: str, task: str, price: float, product_id: str,
        conversation_id: str | None = None, deadline: str | None = None,
        sales_details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``POST /crm/orders/create`` (mock) / ``POST .../crm/order`` (real)
        -- sales-mode payment confirmed. ``conversation_id``/``deadline`` are
        additive (the real backend requires both; ``order_fulfillment_service.
        confirm_payment_and_create_order`` -- this method's one call site --
        already has both on the ``conversation`` object in scope).

        ``sales_details`` (S6/G3) carries **everything else the sales
        conversation collected** -- client name, referral source, university,
        degree, nationality, the VAT/fee breakdown, the gateway and the plan.
        The order used to be created with the task, price and deadline alone,
        so every profile answer the client gave was captured on this side and
        then thrown away at the one moment it becomes a permanent record; the
        team fulfilling the order could not see which university it was for.
        Unknown/absent keys are dropped rather than sent as nulls, so a
        conversation that never learned a field doesn't overwrite whatever
        the CRM already knows about that client.
        """
        if self._injected_client is not None:
            return await self._legacy_raise_on_error(
                "POST",
                "/crm/orders/create",
                json={
                    "client_id": client_id, "task": task, "price": price,
                    "product_id": product_id, **(sales_details or {}),
                },
            )
        tenant_id = await self._real_tenant_id()
        body: dict[str, Any] = {
            "tenant_id": tenant_id,
            "client_id": client_id,
            "conversation_id": conversation_id or f"order-{uuid.uuid4().hex[:8]}",
            "task_name": task,
            "task_type": "assignment",
            "agreed_price": price,
            "payment_status": "paid",
            "deadline": _parse_date_or_default(deadline, days_from_now=14),
        }
        for key, value in (sales_details or {}).items():
            if value is not None and value != "":
                body[key] = value
        return await self._real_raise_on_error(
            "POST", "/api/v1/engine-room/crm/order", json=body
        )

    async def log_feedback(
        self, order_id: str, *, feedback: str, client_id: str | None = None
    ) -> dict[str, Any]:
        """``POST /order/{order_id}/feedback`` -- Support Bot Script §7.3/§7.4.

        The script wants two things when a client sends feedback: the text
        logged **against the order's Feedback section** (not as a generic
        comment), and the order's status moved to ``"Feedback"``. Engine Room
        confirmed the contract on 29 Jul 2026 and made the single call do both
        (`SUPPORT_BOT_IMPLEMENTATION.md` §12.7), so there is deliberately no
        follow-up ``update_order_status`` here -- issuing one would race their
        own write.

        Every round of feedback is logged separately (§7.11), so this is called
        once per client message and never deduplicated.

        Raises ``CrmClientError`` like every other mutation. Engine Room
        degrades to a local fallback record when the *external* CRM is
        unreachable, so a raise here means their bridge itself failed.
        """
        if self._injected_client is not None:
            return await self._legacy_raise_on_error(
                "POST", f"/crm/orders/{order_id}/feedback", json={"feedback": feedback}
            )
        tenant_id = await self._real_tenant_id()
        body: dict[str, Any] = {
            "tenant_id": tenant_id,
            "order_id": order_id,
            "feedback": feedback,
        }
        if client_id:
            body["client_id"] = client_id
        return await self._real_raise_on_error(
            "POST", f"/api/v1/engine-room/order/{order_id}/feedback", json=body
        )

    async def add_order_comment(self, order_id: str, *, text: str) -> dict[str, Any]:
        """``POST /crm/orders/{id}/comment`` (mock) / ``POST
        .../crm/order/{id}/comment`` (real) -- any CRM note/log from the
        Question Bank."""
        if self._injected_client is not None:
            return await self._legacy_raise_on_error("POST", f"/crm/orders/{order_id}/comment", json={"text": text})
        tenant_id = await self._real_tenant_id()
        return await self._real_raise_on_error(
            "POST",
            f"/api/v1/engine-room/crm/order/{order_id}/comment",
            json={"order_id": order_id, "tenant_id": tenant_id, "comment": text, "comment_type": "note", "added_by": "bot"},
        )

    async def update_order_status(self, order_id: str, *, status: str, reason: str | None = None) -> dict[str, Any]:
        """``POST /crm/orders/{id}/status`` (mock) / ``PUT .../crm/order/{id}``
        (real) -- feedback/priority/revision updates."""
        if self._injected_client is not None:
            return await self._legacy_raise_on_error(
                "POST", f"/crm/orders/{order_id}/status", json={"status": status, "reason": reason}
            )
        tenant_id = await self._real_tenant_id()
        return await self._real_raise_on_error(
            "PUT",
            f"/api/v1/engine-room/crm/order/{order_id}",
            json={"order_id": order_id, "tenant_id": tenant_id, "status": status, "special_instructions": reason},
        )

    # ─── Pricing / negotiation / instalments ────────────────────────

    async def get_pricing_rules(self) -> list[dict[str, Any]]:
        """``GET /pricing/rules`` -- this bot's full pricing catalogue.

        Extracted out of :meth:`get_pricing_quote` (the legacy pipeline's
        own caller, unchanged) so full-script mode's own pricing lookup can
        share the exact same fetch for its own local fuzzy-match fallback
        (see ``full_script_tools.execute_pricing_lookup``) without
        duplicating the request. Fail-open (empty list): a caller doing
        local matching against this treats "no catalogue" the same as "no
        match found", never a hard error.
        """
        rules = await self._real_fail_open(
            "GET", "/api/v1/engine-room/pricing/rules", default=[]
        )
        return rules if isinstance(rules, list) else []

    async def get_pricing_quote(
        self, *, product_id: str, university: str | None, degree: str | None, task: str, nationality: str | None,
        client_id: str | None = None, conversation_id: str | None = None,
        client_region: str | None = None,
    ) -> dict[str, Any]:
        """``GET /pricing/quote`` (mock) / ``POST .../pricing/calculate``
        (real) -- sales-mode price lookup. ``client_id``/``conversation_id``
        are additive (real-backend-only): when given, this also opens the
        real negotiation state machine for this conversation
        (``POST .../negotiation/start``, idempotent -- see backend's own
        ``NegotiationService.start_negotiation``, a no-op onto an already-
        active negotiation) so the *first* ``advance_negotiation`` call later
        (on the client's first objection) has real state to advance."""
        if self._injected_client is not None:
            return await self._legacy_raise_on_error(
                "GET",
                "/pricing/quote",
                params={"product_id": product_id, "university": university, "degree": degree, "task": task, "nationality": nationality},
            )
        tenant_id = await self._real_tenant_id()
        # The known region (from the client's phone number) is the hard filter.
        # _to_client_region is only the legacy free-text fallback and carries an
        # unknown-means-UAE default, so it must NEVER feed the hard filter --
        # that would smuggle the silent-UAE default back in through the side
        # door. It stays as the soft tiebreak only.
        fallback_region = _to_client_region(nationality)
        # Match against the tenant's pricing_rules table (GET /pricing/rules)
        # rather than POST /pricing/calculate -- calculate demands a university
        # to resolve a row, which isn't collected. The list endpoint carries
        # every price field we need; a task genuinely absent from the table (or
        # absent for this region/university) raises CrmClientError -> the
        # caller's unpriceable-task escalation.
        rules = await self.get_pricing_rules()
        matched = match_pricing_rule(
            rules,
            task_text=task,
            preferred_region=client_region or fallback_region,
            client_region=client_region,
            university=university,
            degree=degree,
        )
        if not matched:
            raise CrmClientError(
                f"No pricing rule matches task={task!r} "
                f"region={client_region!r} university={university!r}",
                error_code="pricing_not_found",
                status_code=404,
            )
        mapped = {
            "extra1": matched.get("opening_price"),
            "extra2": matched.get("second_offer"),
            "fixed_cost": matched.get("third_offer"),
            "discount1": matched.get("first_discount"),
            "discount2": matched.get("second_discount"),
            "break_even": matched.get("break_even_cost"),
            # pricing_rules.currency (defaults to AED backend-side) -- carried
            # so every client-facing price string renders in the currency the
            # backend actually priced in, instead of a hardcoded "$".
            # negotiation_service.format_money consumes this.
            "currency": matched.get("currency") or "AED",
        }
        if conversation_id:
            try:
                # Use the MATCHED row's own task_name/region/id so the
                # negotiation state machine operates on exactly the row this
                # quote's numbers came from, not the raw client wording.
                await self._real_raise_on_error(
                    "POST",
                    "/api/v1/engine-room/negotiation/start",
                    json={
                        "tenant_id": tenant_id,
                        "conversation_id": conversation_id,
                        "client_id": client_id or _synthetic_client_id(conversation_id),
                        "task_name": matched.get("task_name") or task,
                        "client_region": matched.get("client_region") or client_region or fallback_region,
                        "pricing_rule_id": matched.get("id"),
                    },
                )
            except CrmClientError as exc:
                # Don't fail the quote itself over this -- advance_negotiation
                # lazily retries /negotiation/start if it later 404s.
                logger.warning("negotiation/start failed for {}: {}", conversation_id, exc)
        return mapped

    async def start_negotiation(
        self,
        *,
        conversation_id: str,
        task_name: str,
        client_region: str | None,
        pricing_rule_id: str | None = None,
        client_id: str | None = None,
    ) -> bool:
        """``POST /negotiation/start`` -- open Engine Room's own negotiation
        state machine for this conversation. Idempotent server-side (their
        ``NegotiationService.start_negotiation`` is a no-op onto an
        already-active negotiation), so callers may call it on every quote.

        Extracted from :meth:`get_pricing_quote`'s inline call (the legacy
        pipeline's own path, behaviour unchanged) so FULL-SCRIPT mode can
        open a negotiation too. Full-script mode's own pricing lookup
        (:meth:`calculate_pricing`) never did this, which meant Engine
        Room had NO negotiation state for those conversations at all --
        the direct cause of the model having to pick ladder figures out of
        the script itself, and of every price-integrity defect that
        followed from it (Engine Room's 2026-08-07 report).

        Fail-OPEN (returns ``False``, never raises): a quote must not fail
        because the negotiation state machine couldn't be opened, and
        :meth:`advance_negotiation` already lazily retries ``/start`` if it
        later 404s. Returns whether the negotiation is believed open.
        """
        if self._injected_client is not None:
            # The flat test mock has no /negotiation/start route; its
            # /negotiation/advance is stateless and needs no opening call.
            return True
        try:
            tenant_id = await self._real_tenant_id()
        except Exception as exc:  # noqa: BLE001 -- fail-open by contract
            logger.warning("negotiation/start tenant lookup failed for {}: {}", conversation_id, exc)
            return False
        result = await self._real_fail_open(
            "POST",
            "/api/v1/engine-room/negotiation/start",
            json={
                "tenant_id": tenant_id,
                "conversation_id": conversation_id,
                "client_id": client_id or _synthetic_client_id(conversation_id),
                "task_name": task_name,
                "client_region": client_region,
                "pricing_rule_id": pricing_rule_id,
            },
            default=None,
        )
        return result is not None

    async def advance_negotiation(
        self,
        *,
        conversation_id: str,
        current_stage: int,
        client_budget: float | None = None,
        task_name: str | None = None,
        extra1: float | None = None,
        extra2: float | None = None,
        fixed_cost: float | None = None,
        discount1: float | None = None,
        discount2: float | None = None,
        break_even: float | None = None,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        """``POST /negotiation/advance`` -- client objects during sales flow.

        Mock contract: caller-supplied ``current_stage`` advances by exactly
        one server-side, mirrored back as ``next_stage``.

        Real contract: the backend tracks ``current_stage`` itself
        (``NegotiationState``, one row per conversation_id, always +1 per
        call) -- ``current_stage`` here is not sent; this module's own
        ``Conversation.negotiation_stage`` counter stays in lockstep anyway
        since it's set from ``next_stage``/``new_stage`` after every call,
        the same one-call-per-objection cardinality on both sides. If no
        negotiation state exists yet (this conversation's ``get_pricing_quote``
        call never reached the lazy ``/negotiation/start`` above, or it
        failed), starts one now with the best information available, then
        retries the advance once.
        """
        if self._injected_client is not None:
            body: dict[str, Any] = {"conversation_id": conversation_id, "current_stage": current_stage}
            if client_budget is not None:
                body["client_budget"] = client_budget
            if task_name is not None:
                body["task_name"] = task_name
            for key, value in (
                ("extra1", extra1), ("extra2", extra2), ("fixed_cost", fixed_cost),
                ("discount1", discount1), ("discount2", discount2), ("break_even", break_even),
            ):
                if value is not None:
                    body[key] = value
            return await self._legacy_raise_on_error("POST", "/negotiation/advance", json=body)

        async def _advance() -> dict[str, Any]:
            body = {"conversation_id": conversation_id}
            if client_budget is not None:
                body["client_stated_budget"] = client_budget
            return await self._real_raise_on_error("POST", "/api/v1/engine-room/negotiation/advance", json=body)

        try:
            response = await _advance()
        except CrmClientError as exc:
            if exc.status_code != 404:
                raise
            tenant_id = await self._real_tenant_id()
            await self._real_raise_on_error(
                "POST",
                "/api/v1/engine-room/negotiation/start",
                json={
                    "tenant_id": tenant_id,
                    "conversation_id": conversation_id,
                    "client_id": client_id or _synthetic_client_id(conversation_id),
                    "task_name": task_name or "Order",
                    "client_region": "International",
                    "pricing_rule_id": None,
                },
            )
            response = await _advance()

        # The first three keys are this module's own long-standing internal
        # shape, consumed by `negotiation_service.advance_negotiation_for_
        # conversation` (the legacy pipeline) -- unchanged. The rest are
        # Engine Room's own decision fields, passed through verbatim rather
        # than discarded: full-script mode's `advance_negotiation` tool
        # needs `is_at_break_even` specifically (finality language is only
        # permitted when it is true -- Engine Room's 2026-08-07 report:
        # 'Only Break-Even may be called "final"'), and dropping them here
        # was what forced that judgement back onto the model. `None` for
        # any field the backend didn't send, never a fabricated default --
        # `is_at_break_even=None` means "unknown", which callers must treat
        # as "not confirmed at the floor", never as False-means-safe.
        return {
            "next_stage": response.get("new_stage"),
            "script_text": response.get("recommendation"),
            "current_price": response.get("new_price"),
            "discount_applied": response.get("discount_applied"),
            "can_offer_instalment": response.get("can_offer_instalment"),
            "is_at_break_even": response.get("is_at_break_even"),
        }

    async def get_negotiation_state(self, conversation_id: str) -> dict[str, Any]:
        """``GET /negotiation/state/{conversation_id}`` (mock) / ``GET
        .../negotiation/status/{conversation_id}`` (real) -- resume
        negotiation (TRD §7.1). Not currently called from this module's own
        reply pipeline (documented open item, same as before this rewrite) --
        raises like every other decision-critical read in this class
        (``get_pricing_quote``'s precedent) so a future caller can't silently
        restart a script from stage 1."""
        if self._injected_client is not None:
            return await self._legacy_raise_on_error("GET", f"/negotiation/state/{conversation_id}")
        state = await self._real_raise_on_error(
            "GET", f"/api/v1/engine-room/negotiation/status/{conversation_id}"
        )
        return {
            "conversation_id": conversation_id,
            "current_stage": state.get("current_stage"),
            "current_price": state.get("current_price"),
            "script_text": "",
            **state,
        }

    # ─── Payment ──────────────────────────────────────────────────────

    async def create_payment_link(
        self, *, order_id: str, amount: float, payment_method: str,
        client_id: str | None = None, client_name: str | None = None, client_phone: str | None = None,
        is_instalment: bool = False, instalment_plan_id: str | None = None,
        instalment_number: int | None = None,
    ) -> dict[str, Any]:
        """``POST /payment/link`` (mock) / ``POST .../payments/create-link``
        (real) -- price agreed (TRD §7.1). ``payment_method`` is ``"stripe"``
        or ``"meezan"``; the real backend's field is named ``provider``.
        ``client_id``/``client_name``/``client_phone`` are additive
        (real-backend-only, all optional there too -- ``support_pipeline.
        _generate_payment_link``/``_generate_instalment_plan``, this method's
        two call sites, already have ``conversation.crm_client_id``/
        ``client_name``/``client_phone`` in scope to pass through).

        ``is_instalment``/``instalment_plan_id``/``instalment_number`` link
        this payment to a row in an instalment schedule. Engine Room only
        marks an instalment paid (and increments the plan's
        ``instalments_paid``/``amount_paid``) when the Payment record that
        settles carries ALL THREE -- without them the payment itself shows
        succeeded while its instalment stays ``pending`` forever, which is
        exactly what chat-originated instalment payments used to do. Its
        ``PaymentLinkRequest`` schema already accepts the three fields, so
        nothing changes on their side. Defaults keep the full-payment path
        byte-identical."""
        if self._injected_client is not None:
            return await self._legacy_raise_on_error(
                "POST", "/payment/link", json={"order_id": order_id, "amount": amount, "payment_method": payment_method}
            )
        tenant_id = await self._real_tenant_id()
        conversation_id = _conversation_id_from_order_ref(order_id)
        return await self._real_raise_on_error(
            "POST",
            "/api/v1/engine-room/payments/create-link",
            json={
                "tenant_id": tenant_id,
                "conversation_id": conversation_id,
                "client_id": client_id or _synthetic_client_id(conversation_id),
                "client_name": client_name,
                "client_phone": client_phone,
                "amount": amount,
                "currency": "AED",
                "provider": payment_method,
                "description": f"Payment for {order_id}",
                "is_instalment": is_instalment,
                "instalment_plan_id": instalment_plan_id,
                "instalment_number": instalment_number,
            },
        )

    async def get_payment_status(self, order_id: str) -> dict[str, Any]:
        """``GET /payment/status/{order_id}`` (mock) / ``GET
        .../payments/status/{payment_id}`` (real) -- after payment (TRD
        §7.1). Not currently called from this module's own reply pipeline
        (payment confirmation instead arrives via Engine Room's own
        ``POST /api/bot/payment/confirmed`` webhook call, see
        ``order_fulfillment_service.py``) -- the real backend keys status by
        its own ``payment_id`` (returned from ``create_payment_link``, not
        tracked by ``order_id`` today), so this raises ``CrmClientError`` if
        ``order_id`` doesn't happen to resolve rather than guessing."""
        if self._injected_client is not None:
            return await self._legacy_raise_on_error("GET", f"/payment/status/{order_id}")
        return await self._real_raise_on_error(
            "GET", f"/api/v1/engine-room/payments/status/{order_id}"
        )

    async def create_instalment_plan(
        self,
        *,
        order_id: str,
        order_type: str = "single_assignment",
        plan_type: str = "split",
        total_amount: float | None = None,
        order_deadline: str | None = None,
        sale_date: str | None = None,
        chapter_delivery_dates: list[str] | None = None,
        schedule: list[dict[str, Any]] | None = None,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        """``POST /instalments/create`` -- persist the instalment plan the
        client CONFIRMED. Engine Room computes the schedule itself from
        ``order_type``/``plan_type``/``total_amount``/``order_deadline``/
        ``sale_date`` (``InstalmentPlanCreateRequest``), so these MUST be the
        exact same values passed to :meth:`calculate_instalment_plan` for the
        preview -- otherwise the client sees one plan and Engine Room saves a
        different one.

        This previously hardcoded ``order_type="single_assignment"`` /
        ``plan_type="split"`` regardless of what the client picked, so a DBA
        month-wise 5-instalment plan was saved as a 50/50 2-instalment split
        (real bug, conversation a4e6b5fe). Now the caller
        (``support_pipeline._generate_instalment_plan``) passes the confirmed
        order/plan through unchanged.

        The response's ``id`` is the PLAN id (``InstalmentPlanResponse.id``) --
        every payment link for an instalment must carry it or Engine Room can't
        match the settled payment back to a schedule row. ``schedule`` is only
        used by the flat mock (which stores it verbatim); the real backend
        ignores it and computes its own."""
        if self._injected_client is not None:
            return await self._legacy_raise_on_error(
                "POST",
                "/instalments/create",
                json={"order_id": order_id, "plan_type": plan_type, "schedule": schedule or []},
            )
        tenant_id = await self._real_tenant_id()
        conversation_id = _conversation_id_from_order_ref(order_id)
        # Backward-compat for callers that pass only a schedule (the direct
        # unit test): derive the total/deadline from it. The real reply
        # pipeline always passes explicit values.
        if total_amount is None:
            total_amount = sum(float(i.get("amount") or 0) for i in (schedule or [])) or 1.0
        if order_deadline is None and schedule:
            order_deadline = schedule[-1].get("due_date")
        payload: dict[str, Any] = {
            "tenant_id": tenant_id,
            "conversation_id": conversation_id,
            "client_id": client_id or _synthetic_client_id(conversation_id),
            "order_id": order_id,
            "order_type": order_type,
            "plan_type": plan_type,
            "total_amount": total_amount,
            "order_deadline": _parse_date_or_default(order_deadline, days_from_now=30),
        }
        if sale_date:
            payload["sale_date"] = _parse_date_or_default(sale_date, days_from_now=0)
        if chapter_delivery_dates:
            payload["chapter_delivery_dates"] = [
                _parse_date_or_default(d, days_from_now=0) for d in chapter_delivery_dates
            ]
        return await self._real_raise_on_error(
            "POST", "/api/v1/engine-room/instalments/create", json=payload
        )

    async def get_engine_room_settings(self) -> dict[str, Any]:
        """``GET /settings`` (mock) / ``GET /api/v1/engine-room/settings``
        (real) -- the per-tenant, admin-editable settings block. Currently read
        for ``urgent_deadline_days`` (the urgent-order instalment gate: an order
        whose deadline is inside that many days must be full-payment only).

        Fail-open (default ``{}``): a missing or unreachable settings endpoint
        must never block a sale. The caller then falls back to the product-level
        urgency config, and Engine Room still enforces the same threshold
        server-side on every ``/instalments/calculate`` and
        ``/instalments/create`` call, so a stale/absent value can never actually
        create an instalment plan for an urgent order."""
        if self._injected_client is not None:
            return await self._legacy_fail_open("GET", "/settings", default={})
        return await self._real_fail_open(
            "GET", "/api/v1/engine-room/settings", default={}
        )

    async def calculate_instalment_plan(
        self,
        *,
        order_id: str,
        order_type: str,
        plan_type: str,
        total_amount: float,
        order_deadline: str | None,
        sale_date: str | None = None,
        chapter_delivery_dates: list[str] | None = None,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        """``POST /instalments/calculate`` -- PREVIEW the real, server-computed
        instalment schedule (exact due dates) WITHOUT persisting anything, so
        the bot shows Engine Room's own dates rather than inventing them
        (``InstalmentCalculationRequest`` -> ``InstalmentCalculationResponse``:
        ``calculated_instalments[]`` with ``amount``/``due_date``).

        The ``order_type``/``plan_type``/``total_amount``/``order_deadline``/
        ``sale_date`` passed here MUST be reused verbatim by
        :meth:`create_instalment_plan` -- same object, so the shown and saved
        plans can never diverge.

        Raises on error (unlike the fail-open reads) so the urgent-order 400
        ("... instalment plans are not available for urgent orders, full
        payment only.") propagates to the caller, which falls back to offering
        full payment."""
        if self._injected_client is not None:
            return await self._legacy_raise_on_error(
                "POST",
                "/instalments/calculate",
                json={
                    "order_id": order_id,
                    "plan_type": plan_type,
                    "order_type": order_type,
                    "total_amount": total_amount,
                    "order_deadline": order_deadline,
                },
            )
        tenant_id = await self._real_tenant_id()
        payload: dict[str, Any] = {
            "tenant_id": tenant_id,
            "order_type": order_type,
            "plan_type": plan_type,
            "total_amount": total_amount,
            "order_deadline": _parse_date_or_default(order_deadline, days_from_now=30),
        }
        if sale_date:
            payload["sale_date"] = _parse_date_or_default(sale_date, days_from_now=0)
        if chapter_delivery_dates:
            payload["chapter_delivery_dates"] = [
                _parse_date_or_default(d, days_from_now=0) for d in chapter_delivery_dates
            ]
        return await self._real_raise_on_error(
            "POST", "/api/v1/engine-room/instalments/calculate", json=payload
        )

    # ─── Escalation ──────────────────────────────────────────────────

    async def trigger_escalation(
        self, *, conversation_id: str, reason: str, client_id: str | None = None,
        order_id: str | None = None,
    ) -> dict[str, Any]:
        """``POST /escalation/trigger`` (mock) / ``POST .../escalation/flag``
        (real) -- bot detects an escalation trigger. ``client_id`` is
        additive (real-backend-only, required there) -- ``escalation_service.
        trigger_escalation``, this method's one call site, has the full
        ``conversation`` object (and its ``crm_client_id``) in scope.

        ``order_id`` is optional and improves the Team Lead notification
        (§10.13): Engine Room composes that notification server-side from the
        conversation (client name), the latest ``EscalationEvent``
        (``trigger_text`` -- the client's own words) and, when this is
        supplied, the order itself. Sending it is the difference between
        "escalation on conversation X" and a summary naming the order the
        client is upset about."""
        if self._injected_client is not None:
            return await self._legacy_raise_on_error(
                "POST", "/escalation/trigger", json={"conversation_id": conversation_id, "reason": reason}
            )
        tenant_id = await self._real_tenant_id()
        body: dict[str, Any] = {
            "conversation_id": conversation_id,
            "client_id": client_id or _synthetic_client_id(conversation_id),
            "tenant_id": tenant_id,
            "reason": reason,
        }
        # Omitted rather than sent as null when unknown, so a conversation with
        # no confirmed order doesn't look like one whose order went missing.
        if order_id:
            body["order_id"] = order_id
        response = await self._real_raise_on_error(
            "POST", "/api/v1/engine-room/escalation/flag", json=body
        )
        return {"escalation_id": conversation_id, **response}

    async def release_escalation(self, *, escalation_id: str) -> dict[str, Any]:
        """``POST /escalation/release`` (mock) / ``POST
        .../escalation/handover-to-bot`` (real) -- "Hand Over To Bot" or
        15-min auto-release. Not called from this module's own pipeline today
        (``escalation_service.release_escalation``'s own docstring: Engine
        Room resolves its own side and calls this module's
        ``POST /api/bot/mode/force-support`` directly, rather than this
        module calling back into Engine Room) -- ``escalation_id`` here is
        this method's own ``trigger_escalation``'s synthetic
        conversation-id-as-escalation-id, so it round-trips as a
        conversation_id on the real backend too."""
        if self._injected_client is not None:
            return await self._legacy_raise_on_error(
                "POST", "/escalation/release", json={"escalation_id": escalation_id}
            )
        return await self._real_raise_on_error(
            "POST",
            "/api/v1/engine-room/escalation/handover-to-bot",
            json={"conversation_id": escalation_id},
        )


    # ─── Generic scenario matching (Engine Room's "AI_module Generic SaaS
    # Refactor Brief" items 2-3, 2026-08-06) ──────────────────────────────
    # Replaces this module's total absence of any Engine Room scenario
    # integration (there never was one -- AI_module's own local
    # `question_bank_service.py`/`QuestionBankScenario` collection is a
    # SEPARATE, AI_module-owned feature serving the Admin Panel's own
    # Question Bank CRUD, untouched by any of this). This is new: a
    # full-script-mode bot can now consult a tenant's own scenario set
    # (arbitrary codes, keywords, one of seven action primitives, a
    # response template) via Engine Room directly. Deliberately does NOT
    # call the legacy `/question-bank/match-intent` endpoint -- Engine
    # Room's own brief calls it "a trap": no bot_id, hardcoded academic
    # keywords, retained only for the existing academic tenant's own
    # already-working path (this module's local Question Bank system),
    # which is untouched by this addition.

    async def match_scenario(self, *, raw_query: str) -> str | None:
        """``POST /api/v1/engine-room/scenarios/match?bot_id=<id>`` --
        semantic intent match against this bot's own tenant-defined
        scenarios. Returns the matched ``scenario_code``, or ``None`` --
        which is a NORMAL, expected outcome ("unrecognised query"), not an
        error; callers must treat it exactly like the old local pipeline's
        ``fallback_action: "escalate_unanswered"`` (a holding message plus
        escalation), never retry or treat it as a failure.

        Fails open (returns ``None``) on a transport/HTTP error too, same
        reasoning: an Engine Room hiccup degrading to "ask a human" is far
        better than the whole turn failing outright over a support-scenario
        lookup. Not available on the legacy flat mock contract (no such
        route there) -- an injected client returns ``None`` directly, same
        precedent as :meth:`list_clients`.
        """
        if self._injected_client is not None:
            return None
        result = await self._real_fail_open(
            "POST",
            "/api/v1/engine-room/scenarios/match",
            json={"raw_query": raw_query},
            default={"scenario_code": None},
        )
        code = result.get("scenario_code") if isinstance(result, dict) else None
        return str(code) if code else None

    async def list_scenarios(self) -> list[dict[str, Any]]:
        """``GET /api/v1/engine-room/scenarios?bot_id=<id>`` -- this bot's
        own tenant-defined scenario set: ``{code, name, category,
        keywords[], action, action_params{}, response_template,
        requires_crm_data}``. ``action`` is one of seven primitives
        (``reply_only``/``crm_read``/``crm_write``/``escalate``/
        ``log_feedback``/``create_order``/``notify_team``) replacing what
        used to be forty bespoke, hardcoded branches on Engine Room's side.

        Fail-open (``[]``): a caller needing one scenario's full record
        after :meth:`match_scenario` returns a code should degrade to "I
        can't find the details for that" rather than crash the turn.
        """
        if self._injected_client is not None:
            return []
        result = await self._real_fail_open(
            "GET", "/api/v1/engine-room/scenarios", default={"scenarios": []}
        )
        if isinstance(result, list):
            return result
        scenarios = result.get("scenarios") if isinstance(result, dict) else None
        return scenarios if isinstance(scenarios, list) else []

    async def calculate_pricing(
        self,
        *,
        task_name: str,
        university: str | None,
        degree: str | None,
        client_region: str | None,
        is_recurring: bool = False,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        """``POST /api/v1/engine-room/pricing/calculate`` -- the full-script
        mode pricing lookup (FULL_SCRIPT_MIGRATION_PLAN.md §4.3). Unlike
        :meth:`get_pricing_quote` (the legacy pipeline's own lookup, which
        pulls the whole ``/pricing/rules`` table and matches locally with
        ``match_pricing_rule``'s token-weight scoring), this calls Engine
        Room's own documented calculate endpoint directly and trusts its
        match -- full-script mode has no local task-matching logic of its
        own by design: Engine Room's prompt is explicit that nothing except
        the fetched script and this one lookup is reasoned from locally.
        """
        tenant_id = await self._real_tenant_id()
        body: dict[str, Any] = {
            "tenant_id": tenant_id,
            "task_name": task_name,
            "university": university,
            "degree": degree,
            "client_region": client_region,
            "is_recurring": is_recurring,
        }
        if client_id:
            body["client_id"] = client_id
        return await self._real_raise_on_error(
            "POST", "/api/v1/engine-room/pricing/calculate", json=body
        )

    async def calculate_bundle_pricing(
        self,
        *,
        task_names: list[str],
        university: str | None,
        degree: str | None,
        client_region: str | None,
        is_recurring: bool = False,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        """``POST /api/v1/engine-room/pricing/bundle`` -- the full-script
        mode equivalent of :meth:`calculate_pricing` for module/bundle
        (multi-task) orders."""
        tenant_id = await self._real_tenant_id()
        body: dict[str, Any] = {
            "tenant_id": tenant_id,
            "task_names": task_names,
            "university": university,
            "degree": degree,
            "client_region": client_region,
            "is_recurring": is_recurring,
        }
        if client_id:
            body["client_id"] = client_id
        return await self._real_raise_on_error(
            "POST", "/api/v1/engine-room/pricing/bundle", json=body
        )


async def client_for_product(product_id: str | None, **kwargs: Any) -> CrmClient:
    """A :class:`CrmClient` scoped to ``product_id``'s Engine Room bot.

    For the entry points that act on a conversation OUTSIDE
    ``support_pipeline.route_message`` -- the payment webhook and the payment
    poller both create a CRM order, which is a bot-scoped write -- and so
    have no client threaded in from the pipeline. Costs one config read;
    falls back to an unscoped client when there is no product id or the
    config has since been deleted, since an untagged record is still far
    better than a payment that never becomes an order.
    """
    if not product_id:
        return CrmClient(**kwargs)
    from app.mongo.documents.customer import CustomerConfig

    kwargs.setdefault("product_id", product_id)
    try:
        config = await CustomerConfig.get(product_id)
    except Exception as exc:  # pragma: no cover -- storage hiccup, not a contract error
        logger.warning("could not load product {} for Engine Room bot scoping: {}", product_id, exc)
        return CrmClient(**kwargs)
    return CrmClient.for_config(config, **kwargs)
