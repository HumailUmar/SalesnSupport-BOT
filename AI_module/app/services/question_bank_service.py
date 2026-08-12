"""Question Bank intent matching (Support Bot Script §4/§5 — Support Mode).

Support mode's core loop, per §4 "How It Works":

1. Bot receives a client message while in support mode.
2. AI intent detection matches it against the nearest scenario in the
   product's question bank (``QuestionBankScenario`` rows) — not exact
   keyword matching, so paraphrased client wording still resolves.
3. Above the configured confidence threshold -> the scenario's exact
   ``bot_response`` and ``action_type`` are returned. The bot **never**
   composes its own wording here; the reply always comes verbatim from the
   matched scenario's config row, never from the LLM's free generation --
   that is what "the bot must never generate an answer outside the matched
   scenario" (Phase 5 build prompt) means in practice.
4. Below threshold (or no scenario at all matches) -> the unanswered-question
   escalation flow (§5): a fixed holding message, and a CRM flag reason of
   "Unrecognised query — human review required" for whichever phase wires up
   the real escalation call.

Matching itself is pluggable via ``match_fn``, following the same pattern as
``memory_service.summarize_fn``: the default (:func:`default_intent_match`)
calls the real LLM through ``bot.provider`` when an ``AIConfig`` with a
usable API key is available, and degrades to a deterministic local
lexical-overlap matcher (:func:`lexical_match`) otherwise -- so question-bank
matching still produces a safe decision (match-or-escalate, never a
freelanced answer) even with no LLM configured, and so tests can exercise
the full matching pipeline against real (if simple) text-similarity scoring
without a live network call.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from loguru import logger

from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.question_bank import QuestionBankScenario
from app.services.question_bank_seed_data import (
    GENERIC_STARTER_SCENARIOS,
    QUESTION_BANK_V2_SCENARIOS,
)

# ─── Support Bot Script §4 "System Action Types" ────────────────

ACTION_CRM_READ_RESPOND = "crm_read_respond"
ACTION_CRM_ACTION_REQUIRED = "crm_action_required"
ACTION_ESCALATE_TO_TEAM_LEAD = "escalate_to_team_lead"
ACTION_TRIGGER_SALES_BOT = "trigger_sales_bot"
ACTION_RESPONSE_ONLY = "response_only"

VALID_ACTION_TYPES = {
    ACTION_CRM_READ_RESPOND,
    ACTION_CRM_ACTION_REQUIRED,
    ACTION_ESCALATE_TO_TEAM_LEAD,
    ACTION_TRIGGER_SALES_BOT,
    ACTION_RESPONSE_ONLY,
}

# Support Bot Script §5 "Unanswered Question Handling" — verbatim text.
UNANSWERED_HOLDING_MESSAGE = "Let me check this for you and get back to you shortly."
UNANSWERED_CRM_FLAG_REASON = "Unrecognised query — human review required"

DEFAULT_CONFIDENCE_THRESHOLD = 0.5

MatchFn = Callable[[str, list[QuestionBankScenario]], Awaitable[tuple[int | None, float]]]


@dataclass
class QuestionBankMatchResult:
    matched: bool
    bot_response: str
    action_type: str | None
    confidence: float
    reason: str
    escalate: bool
    scenario_id: str | None = None
    scenario_number: int | None = None
    # TRD §4.8.2 "order_id_required" -- see QuestionBankScenario's own
    # docstring for why this isn't yet wired into the order-gating sequence.
    order_id_required: bool = True
    # The scenario's own category, so a caller can tell WHICH kind of
    # `crm_action_required` this is. Support Bot Script §7 gives feedback its
    # own CRM treatment (a feedback record + the "Feedback" order status, not
    # a generic comment), and the category is how a scenario declares itself
    # as feedback -- config the team edits in the Admin Panel, rather than a
    # hardcoded scenario-number list that any reorder would invalidate.
    category: str | None = None


def is_feedback_category(category: str | None) -> bool:
    """True for a scenario whose category marks it as client feedback.

    Substring match on purpose: the seeded catalogue uses
    ``feedback_revisions``, but a team adding their own scenario in the Admin
    Panel might type ``Feedback``, ``feedback & revisions``, or
    ``client_feedback``. Over-matching costs a feedback record written for a
    revision-adjacent scenario, which is harmless and arguably correct;
    under-matching silently drops the client's feedback into a generic
    comment, which is the bug §7.3 exists to prevent.
    """
    return "feedback" in (category or "").strip().lower()


# ─── Seeding ──────────────────────────────────────────────────────


async def seed_default_scenarios(
    product_id: str, *, force: bool = False
) -> list[QuestionBankScenario]:
    """Load the 40 Question Bank v2 scenarios for ``product_id``.

    Idempotent: if the product already has any scenario rows, this is a
    no-op (returns the existing rows) unless ``force=True``, so re-running
    the seed on an existing product doesn't duplicate the catalog.
    """
    existing = await load_scenarios(product_id, active_only=False)
    if existing and not force:
        return existing

    rows: list[QuestionBankScenario] = [
        QuestionBankScenario(
            product_id=product_id,
            scenario_number=entry["scenario_number"],
            category=entry["category"],
            trigger_description=entry["trigger_description"],
            bot_response=entry["bot_response"],
            action_type=entry["action_type"],
            sort_order=entry["scenario_number"],
            active=True,
        )
        for entry in QUESTION_BANK_V2_SCENARIOS
    ]
    if rows:
        await QuestionBankScenario.insert_many(rows)
    return rows


async def seed_generic_starter_scenarios(
    product_id: str, *, force: bool = False
) -> list[QuestionBankScenario]:
    """Load the small, industry-neutral starter set
    (``question_bank_seed_data.GENERIC_STARTER_SCENARIOS``) for
    ``product_id`` -- the alternative to :func:`seed_default_scenarios` for
    a tenant that isn't the academic writing business the 40-scenario
    catalogue was written for. Same idempotency contract (no-op if the
    product already has any rows, unless ``force=True``) and the same row
    shape; the only difference is which data list it reads from.
    """
    existing = await load_scenarios(product_id, active_only=False)
    if existing and not force:
        return existing

    rows: list[QuestionBankScenario] = [
        QuestionBankScenario(
            product_id=product_id,
            scenario_number=entry["scenario_number"],
            category=entry["category"],
            trigger_description=entry["trigger_description"],
            bot_response=entry["bot_response"],
            action_type=entry["action_type"],
            sort_order=entry["scenario_number"],
            active=True,
        )
        for entry in GENERIC_STARTER_SCENARIOS
    ]
    if rows:
        await QuestionBankScenario.insert_many(rows)
    return rows


# ─── Loading ──────────────────────────────────────────────────────


async def load_scenarios(
    product_id: str, *, active_only: bool = True
) -> list[QuestionBankScenario]:
    criteria = [QuestionBankScenario.product_id == product_id]
    if active_only:
        criteria.append(QuestionBankScenario.active == True)  # noqa: E712
    return (
        await QuestionBankScenario.find(*criteria)
        .sort(+QuestionBankScenario.sort_order, +QuestionBankScenario.scenario_number)
        .to_list()
    )


# ─── Admin CRUD (ARCHITECTURE.md §7.2 / TRD §4.8.4 step 6: "Team adds new
# scenario to question bank via Admin Panel") -- thin wrappers so
# app/api/agent.py's router stays a routing layer, not business logic. ─────


async def get_scenario(product_id: str, scenario_id: str) -> QuestionBankScenario | None:
    return await QuestionBankScenario.find_one(
        QuestionBankScenario.id == scenario_id, QuestionBankScenario.product_id == product_id
    )


def validate_action_type(action_type: str) -> None:
    """Raises ``ValueError`` for a value outside the five documented
    ``action_type``s (TRD §4.8.3) -- the document model itself keeps this a
    plain ``str`` rather than a Pydantic ``Literal`` (see its own docstring:
    the real MySQL->Mongo migration's own enum-consistency check already
    covers legacy data), so the write-path API boundary is where a typo from
    the Admin Panel should actually get caught."""
    from app.mongo.documents.question_bank import ACTION_TYPES

    if action_type not in ACTION_TYPES:
        raise ValueError(
            f"action_type must be one of {sorted(ACTION_TYPES)}, got {action_type!r}"
        )


async def create_scenario(
    product_id: str,
    *,
    scenario_number: int | None,
    category: str | None,
    trigger_description: str,
    bot_response: str,
    action_type: str,
    order_id_required: bool = True,
    confidence_threshold_override: float | None = None,
    sort_order: int = 0,
    active: bool = True,
) -> QuestionBankScenario:
    validate_action_type(action_type)
    scenario = QuestionBankScenario(
        product_id=product_id,
        scenario_number=scenario_number,
        category=category,
        trigger_description=trigger_description,
        bot_response=bot_response,
        action_type=action_type,
        order_id_required=order_id_required,
        confidence_threshold_override=confidence_threshold_override,
        sort_order=sort_order,
        active=active,
    )
    await scenario.insert()
    return scenario


async def update_scenario(
    product_id: str, scenario_id: str, *, updates: dict[str, Any]
) -> QuestionBankScenario | None:
    scenario = await get_scenario(product_id, scenario_id)
    if scenario is None:
        return None
    if "action_type" in updates and updates["action_type"] is not None:
        validate_action_type(updates["action_type"])
    for key, value in updates.items():
        setattr(scenario, key, value)
    await scenario.save()
    return scenario


async def delete_scenario(product_id: str, scenario_id: str) -> bool:
    scenario = await get_scenario(product_id, scenario_id)
    if scenario is None:
        return False
    await scenario.delete()
    return True


# ─── Lexical fallback matcher (no LLM required) ────────────────────

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "i", "you", "he", "she", "it", "we", "they", "me", "us", "him", "her",
    "them", "my", "your", "his", "its", "our", "their", "this", "that",
    "these", "those", "to", "of", "for", "on", "in", "at", "by", "with",
    "about", "and", "or", "if", "so", "just", "do", "does", "did", "have",
    "has", "had", "will", "would", "could", "can", "please", "kindly",
    "hi", "hello", "hey", "thanks", "thank", "there", "here", "up", "out",
    "any", "some", "no", "not", "yes", "am", "as", "get", "got", "know",
    "let", "still", "quite", "think", "back", "came",
    "what", "when", "who", "why", "how", "which",
    # Generic verbs that recur across many scenario trigger descriptions --
    # stripping them forces matches to hinge on distinguishing content nouns
    # instead of the shared verb ("client asks/wants/reports/requests...").
    "client", "clients", "ask", "asks", "asking", "asked", "want", "wants",
    "wanted", "wanting", "request", "requests", "requested", "requesting",
    "report", "reports", "reported", "reporting", "share", "shares",
    "shared", "sharing",
}

_WORD_RE = re.compile(r"[a-zA-Z]+")


def _tokenize(text: str) -> set[str]:
    words = _WORD_RE.findall((text or "").lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 2}


def lexical_match(
    message_text: str, scenarios: list[QuestionBankScenario]
) -> tuple[int | None, float]:
    """Dice-coefficient text similarity against each scenario's trigger.

    Uses the Sorensen-Dice coefficient (2*|A∩B| / (|A|+|B|)) rather than an
    overlap coefficient, which would let a trigger description with only one
    or two distinguishing tokens (e.g. "Client asks about marks") score a
    trivial 1.0 on any message that merely mentions that word once, drowning
    out a more specific scenario the message actually describes. Deterministic
    and dependency-free -- used whenever no LLM is configured, and directly
    exercised by the "paraphrased, not exact keyword match" test coverage.
    """
    message_tokens = _tokenize(message_text)
    if not message_tokens:
        return None, 0.0

    best_number: int | None = None
    best_score = 0.0
    for scenario in scenarios:
        if scenario.scenario_number is None:
            continue
        trigger_tokens = _tokenize(scenario.trigger_description)
        if not trigger_tokens:
            continue
        overlap = len(message_tokens & trigger_tokens)
        if overlap == 0:
            continue
        score = (2 * overlap) / (len(message_tokens) + len(trigger_tokens))
        if score > best_score:
            best_score = score
            best_number = scenario.scenario_number

    return best_number, best_score


# ─── LLM-based matcher ──────────────────────────────────────────────


def _build_intent_prompt(message_text: str, scenarios: list[QuestionBankScenario]) -> str:
    lines = [
        "You are classifying a support-mode client message against a fixed "
        "catalog of scenarios. Pick the single best-matching scenario number, "
        "or null if none genuinely match.",
        "",
        "Scenarios:",
    ]
    for scenario in scenarios:
        lines.append(f"{scenario.scenario_number}. {scenario.trigger_description}")
    lines.append("")
    lines.append(f'Client message: "{message_text}"')
    lines.append(
        "\nRespond with ONLY a JSON object, no other text: "
        '{"scenario_number": <int or null>, "confidence": <0.0-1.0>}'
    )
    return "\n".join(lines)


def _parse_match_json(raw: str) -> tuple[int | None, float] | None:
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None

    number = data.get("scenario_number")
    if number is not None:
        try:
            number = int(number)
        except (TypeError, ValueError):
            number = None

    confidence_raw = data.get("confidence", 0.0)
    try:
        confidence = float(confidence_raw)
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))

    return number, confidence


async def default_intent_match(
    message_text: str,
    scenarios: list[QuestionBankScenario],
    ai_config: AIConfig | None,
) -> tuple[int | None, float]:
    """Real LLM classification when configured, else the lexical fallback.

    Mirrors ``memory_service.default_llm_summarize``'s guard: no usable API
    key -> skip the network call entirely rather than raising or blocking
    the conversation.
    """
    if ai_config is None or not (ai_config.api_key or "").strip():
        return lexical_match(message_text, scenarios)

    from app.bot.provider import create_provider

    prompt = _build_intent_prompt(message_text, scenarios)
    messages = [
        {
            "role": "system",
            "content": "You classify client support messages against a fixed scenario catalog.",
        },
        {"role": "user", "content": prompt},
    ]
    collected: list[str] = []
    try:
        # Provider construction (e.g. an unsupported/misconfigured
        # `provider` string) is inside the same guard as the network call --
        # any failure here must degrade to the lexical fallback like every
        # other failure mode this function already handles, not crash the
        # whole support-mode turn.
        provider = create_provider(ai_config)
        async for chunk in provider.stream_chat(
            messages=messages, tools=None, temperature=0.0, max_tokens=100
        ):
            if chunk.get("type") == "content":
                token = chunk.get("content", "") or ""
                if not token.startswith("Error:"):
                    collected.append(token)
    except Exception as e:  # pragma: no cover - real network failure path
        logger.warning(f"Question bank LLM intent match failed: {e}")
        return lexical_match(message_text, scenarios)

    raw = "".join(collected).strip()
    parsed = _parse_match_json(raw)
    if parsed is None:
        logger.warning(f"Question bank LLM intent match returned unparsable output: {raw!r}")
        return lexical_match(message_text, scenarios)
    return parsed


# ─── Public entry point ─────────────────────────────────────────────


def _unanswered_result(reason: str, confidence: float = 0.0) -> QuestionBankMatchResult:
    return QuestionBankMatchResult(
        matched=False,
        bot_response=UNANSWERED_HOLDING_MESSAGE,
        action_type=None,
        confidence=confidence,
        reason=reason,
        escalate=True,
        scenario_id=None,
        scenario_number=None,
    )


async def match_scenario(
    *,
    product_id: str,
    message_text: str,
    ai_config: AIConfig | None = None,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    match_fn: MatchFn | None = None,
) -> QuestionBankMatchResult:
    """Match ``message_text`` against ``product_id``'s question bank.

    Returns a result that is either a matched scenario (verbatim configured
    ``bot_response`` + ``action_type``) or the unanswered-question escalation
    flow (§5) -- there is no third option; the bot never freelances a reply
    in support mode.
    """
    scenarios = await load_scenarios(product_id, active_only=True)
    if not scenarios:
        return _unanswered_result("no_scenarios_configured")

    matcher = match_fn or (
        lambda text, scns: default_intent_match(text, scns, ai_config)
    )
    scenario_number, confidence = await matcher(message_text, scenarios)

    if scenario_number is None:
        return _unanswered_result("no_match", confidence=confidence)

    scenario = next(
        (s for s in scenarios if s.scenario_number == scenario_number), None
    )
    if scenario is None:
        return _unanswered_result("matched_scenario_not_found", confidence=confidence)

    effective_threshold = (
        scenario.confidence_threshold_override
        if scenario.confidence_threshold_override is not None
        else confidence_threshold
    )
    if confidence < effective_threshold:
        return _unanswered_result("below_confidence_threshold", confidence=confidence)

    return QuestionBankMatchResult(
        matched=True,
        bot_response=scenario.bot_response,
        action_type=scenario.action_type,
        confidence=confidence,
        reason=f"matched_scenario:{scenario.scenario_number}",
        escalate=scenario.action_type == ACTION_ESCALATE_TO_TEAM_LEAD,
        scenario_id=scenario.id,
        scenario_number=scenario.scenario_number,
        order_id_required=scenario.order_id_required,
        category=scenario.category,
    )
