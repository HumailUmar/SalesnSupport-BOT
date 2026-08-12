"""Soft-fact capture on the LLM path.

The deterministic sales/support pipeline (``support_pipeline.py``) already
captures every *hard* fact it needs -- task, deadline, quote, negotiation
stage, payment method/plan, order id -- onto dedicated ``Conversation``
fields. But a client also volunteers *softer* facts in free-form chat that
no scripted branch has a field for: their name, where they're based, their
institution, a contact/channel/language preference, a special instruction,
or anything they explicitly ask the bot to remember ("keep in mind I need
Harvard referencing"). Before this module those were only ever visible in
the last-N raw messages; once they scrolled out of that window (and into the
rolling summary, which is free text, not structured), the LLM could re-ask
for them or forget them.

This module closes that gap symmetrically to ``conversation_state.py`` (which
*surfaces* facts): it *captures* soft facts into ``Conversation.client_facts``
so ``conversation_state`` can then surface them on every later turn.

Design, matching the codebase's established "LLM classifies, code decides"
pattern (``negotiation_service.classify_sales_reply_intent`` /
``question_bank_service.default_intent_match``):
  * A cheap regex **pre-filter** (``looks_like_stated_fact``) decides whether
    a message is even worth an extraction call -- pure cost control, not a
    business rule: a false negative simply means we skip extraction for that
    turn, exactly the behaviour before this module existed, so it can never
    cause a wrong capture. The actual extraction is entirely LLM-driven.
  * ``extract_client_facts`` asks the LLM for a small JSON object of only the
    facts the client *explicitly* stated in this message, degrading to ``{}``
    (captures nothing) on a missing/unusable AI config, a network failure, or
    unparsable output -- never guesses.
  * ``merge_client_facts`` adds new keys and overwrites an existing key only
    when the client restates/changes it; it never deletes a known fact
    (the "never overwrite blindly, only on explicit change" rule).

``capture_client_facts`` ties them together and mutates the conversation in
place (the caller's own ``conversation.save()`` persists it -- this module
never saves, calls no CRM, and makes no routing decision).
"""

from __future__ import annotations

import json
import re
from typing import Any

from loguru import logger

from app.mongo.documents.ai_config import AIConfig

# Cap how much of ``client_facts`` we keep/emit so a long conversation can't
# grow the stored map (or the prompt block built from it) without bound.
MAX_FACTS = 20
MAX_FACT_VALUE_LEN = 200

# Cheap pre-filter: a message is worth an extraction call only if it plausibly
# *states* a personal fact/preference/instruction. Broad on purpose (a missed
# match just skips extraction, same as before), but not so broad it fires on
# every "i'm confused"/"i am waiting" -- keyed to genuine self-description,
# preference, contact/channel, and remember-this shapes.
_STATED_FACT_RE = re.compile(
    r"\bmy\s+(?:name|number|phone|email|whatsapp|university|college|institution|"
    r"school|major|degree|programme|program|course|country|nationality|timezone|"
    r"time\s+zone|budget)\b|"
    r"\b(?:i'?m|i\s+am)\s+(?:called\s+|from\s+|based\s+|a\s+|an\s+|studying\s+|doing\s+|"
    r"currently\s+)|"
    r"\bcall\s+me\b|\bthis\s+is\s+[A-Z]|"
    r"\b(?:i\s+prefer|i'?d\s+prefer|i\s+would\s+prefer|prefer\s+to\s+be)\b|"
    r"\bplease\s+(?:use|send|contact|call|message|text|note|remember|make\s+sure)\b|"
    r"\b(?:can\s+you\s+|could\s+you\s+)?(?:note|remember)\s+(?:that|this|down)\b|"
    r"\b(?:keep\s+in\s+mind|for\s+future\s+reference|going\s+forward|from\s+now\s+on|"
    r"make\s+sure\s+to|don'?t\s+forget)\b|"
    r"\b(?:reference|referencing|citation|formatting|format)\s+(?:style|should|must|needs?)\b|"
    r"\breply\s+in\b|\brespond\s+in\b|\bspeak\s+in\b",
    re.IGNORECASE,
)


def looks_like_stated_fact(text: str) -> bool:
    """True if ``text`` plausibly states a soft fact worth an extraction call.
    Pure cost pre-filter -- see module docstring."""
    return bool(_STATED_FACT_RE.search(text or ""))


def _build_extraction_prompt(message_text: str, existing_facts: dict[str, Any]) -> str:
    known = ", ".join(sorted(existing_facts)) if existing_facts else "(none yet)"
    return (
        "You extract durable personal facts a client states about themselves "
        "in a sales/support chat, so the assistant can remember them for later "
        "turns. From the client's message below, return ONLY facts the client "
        "EXPLICITLY states in THIS message that are worth remembering going "
        "forward -- for example: their name, city/country, university or "
        "institution, field of study, preferred contact channel, preferred "
        "reply language, referencing/formatting preference, or an explicit "
        "'please remember ...' instruction.\n\n"
        "Rules:\n"
        "- Only include a fact the client actually stated in this message. Do "
        "NOT infer, guess, or carry over anything not said here.\n"
        "- Do NOT include the task/assignment description, price, deadline, "
        "payment method, or order id -- those are tracked separately; ignore "
        "them here.\n"
        "- Use short, stable snake_case keys (e.g. name, country, university, "
        "preferred_channel, reply_language, referencing_style, note). Keep each "
        "value short.\n"
        "- If the client states nothing worth remembering, return an empty "
        "object.\n\n"
        f"Facts already on record (do not repeat unless the client is changing one): {known}\n\n"
        f'Client message: "{message_text}"\n\n'
        'Respond with ONLY a JSON object mapping keys to string values, e.g. '
        '{"name": "Ahmed", "country": "UAE"} or {} -- no other text.'
    )


async def extract_client_facts(
    message_text: str,
    existing_facts: dict[str, Any] | None,
    *,
    ai_config: AIConfig | None,
) -> dict[str, str]:
    """LLM-extract the soft facts explicitly stated in ``message_text``.

    Returns ``{}`` (captures nothing) with no usable AI config, on any network
    failure, or on unparsable output -- never guesses, mirroring
    ``negotiation_service.classify_sales_reply_intent``'s guard shape.
    """
    if ai_config is None or not (ai_config.api_key or "").strip():
        return {}

    from app.bot.provider import create_provider

    messages = [
        {"role": "system", "content": "You extract durable personal facts as a small JSON object."},
        {"role": "user", "content": _build_extraction_prompt(message_text, existing_facts or {})},
    ]
    collected: list[str] = []
    try:
        provider = create_provider(ai_config)
        async for chunk in provider.stream_chat(
            messages=messages, tools=None, temperature=0.0, max_tokens=200
        ):
            if chunk.get("type") == "content":
                token = chunk.get("content", "") or ""
                if not token.startswith("Error:"):
                    collected.append(token)
    except Exception as e:  # pragma: no cover - real network failure path
        logger.warning(f"Client-fact extraction failed: {e}")
        return {}

    raw = "".join(collected).strip()
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}

    cleaned: dict[str, str] = {}
    for key, value in data.items():
        norm_key = re.sub(r"[^a-z0-9_]+", "_", str(key).strip().lower()).strip("_")
        if not norm_key:
            continue
        if isinstance(value, (list, tuple)):
            value = ", ".join(str(v) for v in value)
        value_str = str(value).strip()
        if not value_str or value_str.lower() in ("none", "null", "n/a", "unknown", ""):
            continue
        cleaned[norm_key] = value_str[:MAX_FACT_VALUE_LEN]
    return cleaned


def merge_client_facts(
    existing: dict[str, Any] | None, extracted: dict[str, str]
) -> tuple[dict[str, str], bool]:
    """Merge ``extracted`` into ``existing``: add new keys, overwrite an
    existing key only when the value genuinely changed (client restated it),
    never delete. Returns ``(merged, changed)``. ``changed`` is False when the
    merge is a no-op so the caller can skip a redundant write."""
    merged: dict[str, str] = {str(k): str(v) for k, v in (existing or {}).items()}
    changed = False
    for key, value in extracted.items():
        if merged.get(key) != value:
            merged[key] = value
            changed = True
    if len(merged) > MAX_FACTS:
        # Keep the most-recently-touched keys (extracted ones win) -- bounded
        # so neither the stored map nor the prompt block grows without limit.
        keep = list(extracted)[:MAX_FACTS]
        for key in list(merged):
            if len(merged) <= MAX_FACTS:
                break
            if key not in keep:
                del merged[key]
    return merged, changed


async def capture_client_facts(
    conversation: Any,
    message_text: str,
    *,
    ai_config: AIConfig | None,
) -> bool:
    """Pre-filter → extract → merge → mutate ``conversation`` in place.

    Returns True when ``conversation.client_facts`` (or ``client_name``) was
    updated, so the caller knows a state change happened. Never saves -- the
    caller's own ``conversation.save()`` persists it. Never raises: any
    failure inside extraction is swallowed to ``{}`` so soft-fact capture can
    never break the actual reply.
    """
    if not looks_like_stated_fact(message_text):
        return False
    existing = getattr(conversation, "client_facts", None) or {}
    extracted = await extract_client_facts(message_text, existing, ai_config=ai_config)
    if not extracted:
        return False
    merged, changed = merge_client_facts(existing, extracted)
    if not changed:
        return False
    conversation.client_facts = merged

    # Bonus, low-risk logic fix: if the client just told us their name and the
    # canonical ``client_name`` field is still blank, fill it -- so downstream
    # payment-link / CRM-order calls (support_pipeline._generate_payment_link,
    # order_fulfillment_service) send the real name instead of ``None``. Only
    # ever fills a blank; never overwrites an existing canonical value.
    name = merged.get("name")
    if name and not (getattr(conversation, "client_name", None) or "").strip():
        conversation.client_name = name

    return True
