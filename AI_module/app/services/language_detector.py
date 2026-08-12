"""Client-language detection + English backend translation (Phase 3).

The UAE market is mixed Arabic/English (Support Bot Script §9). The bot must
reply in the client's dominant language while every DB record stays in English
(Support Bot Script §9 "Backend rule"). This module provides:

* :func:`detect_language` — pure heuristic on the Unicode block distribution,
  returns ``"ar"``, ``"en"``, or ``"mixed"``. No network call.
* :func:`translate_to_english` — LLM-backed translation used by the engine to
  produce the English record that is persisted in ``messages.content``. When
  the source is already English the text is returned unchanged.

Only Arabic + English are in scope here; the returned tag matches the values
used by ``CustomerConfig.language_default`` (ISO-639-1 two-letter).
"""

from __future__ import annotations

from typing import Awaitable, Callable

from loguru import logger

from app.mongo.documents.ai_config import AIConfig


LanguageTag = str  # "ar" | "en" | "mixed"


def _is_arabic_char(ch: str) -> bool:
    """True for chars in the Arabic + Arabic Supplement Unicode blocks."""
    code = ord(ch)
    # U+0600–U+06FF Arabic, U+0750–U+077F Arabic Supplement,
    # U+08A0–U+08FF Arabic Extended-A, U+FB50–U+FDFF Arabic Presentation Forms-A,
    # U+FE70–U+FEFF Arabic Presentation Forms-B
    return (
        0x0600 <= code <= 0x06FF
        or 0x0750 <= code <= 0x077F
        or 0x08A0 <= code <= 0x08FF
        or 0xFB50 <= code <= 0xFDFF
        or 0xFE70 <= code <= 0xFEFF
    )


def _is_latin_letter(ch: str) -> bool:
    code = ord(ch)
    return (0x41 <= code <= 0x5A) or (0x61 <= code <= 0x7A)


def _count_scripts(text: str) -> tuple[int, int]:
    arabic = 0
    latin = 0
    for ch in text or "":
        if _is_arabic_char(ch):
            arabic += 1
        elif _is_latin_letter(ch):
            latin += 1
    return arabic, latin


def detect_language(text: str) -> LanguageTag:
    """Return the dominant script of ``text`` as ``"ar"``, ``"en"``, or ``"mixed"``.

    Pure heuristic: counts Arabic-block characters against Latin letters.
    Non-letter characters (digits, punctuation, whitespace, emoji) are ignored.
    A blank / letter-less input falls back to ``"en"`` — matches the platform
    default in ``CustomerConfig.language_default``.
    """
    arabic, latin = _count_scripts(text or "")
    if arabic == 0 and latin == 0:
        return "en"
    if arabic == 0:
        return "en"
    if latin == 0:
        return "ar"
    dominant = "ar" if arabic > latin else "en"
    # Only tag as "mixed" when both scripts are meaningfully present; a stray
    # single letter of the other script shouldn't override the dominant one.
    ratio = min(arabic, latin) / max(arabic, latin)
    if ratio >= 0.3:
        return "mixed"
    return dominant


def dominant_reply_language(
    text: str, default_language: str = "en"
) -> LanguageTag:
    """Pick the reply language given the client message.

    DSS Sales Bot Script S9 / BRD Function 11: "If client mixes Arabic and
    English (common in UAE) — bot matches the **dominant** language used."

    So a mixed message resolves to whichever script the client actually used
    more of. This previously collapsed every mixed message to the product's
    configured default, which in the UAE — where mixing is the norm, not the
    exception — meant a client writing mostly Arabic with a few English words
    got English back on a product configured for English, exactly the case
    the rule exists to cover.

    ``default_language`` is still the tiebreak, for a genuinely 50/50 message
    and for text with no letters at all (a bare "?" or a number), where there
    is nothing to be dominant.
    """
    arabic, latin = _count_scripts(text or "")
    if arabic == 0 and latin == 0:
        # No letters at all ("?", "500", an emoji). `detect_language` reports
        # "en" for these by its own documented contract, which is wrong here:
        # a bare "؟" from an Arabic-speaking client on an Arabic-default
        # product should not flip the conversation into English. Defer to the
        # product default and leave `detect_language` alone -- other callers
        # depend on its current behaviour.
        return default_language or "en"
    detected = detect_language(text)
    if detected != "mixed":
        return detected
    if arabic > latin:
        return "ar"
    if latin > arabic:
        return "en"
    return default_language or "en"


TranslateFn = Callable[[str, str], Awaitable[str]]


def _build_translation_prompt(text: str, source_language: str) -> str:
    src = "Arabic" if source_language == "ar" else source_language.upper()
    return (
        f"Translate the following {src} text into natural, professional English. "
        "Keep the same meaning and tone. Preserve any order IDs, dates, prices, "
        "and URLs exactly as written. Return only the translation, no preamble.\n\n"
        f"---\n{text}\n---"
    )


async def default_llm_translate(
    text: str, source_language: str, ai_config: AIConfig | None
) -> str:
    """Translate ``text`` into English via the shared ``bot.provider`` stack.

    Returns ``text`` unchanged when the source is already English or when no
    usable ``ai_config`` was supplied. Failures are logged and swallowed —
    callers get the original text back so the DB record still lands.
    """
    if source_language == "en":
        return text
    if ai_config is None or not (ai_config.api_key or "").strip():
        return text

    from app.bot.provider import create_provider

    provider = create_provider(ai_config)
    messages = [
        {"role": "system", "content": "You are a precise translator."},
        {"role": "user", "content": _build_translation_prompt(text, source_language)},
    ]
    collected: list[str] = []
    try:
        async for chunk in provider.stream_chat(
            messages=messages,
            tools=None,
            temperature=0.0,
            max_tokens=min(ai_config.max_tokens or 1200, 1200),
        ):
            if chunk.get("type") == "content":
                token = chunk.get("content", "") or ""
                if not token.startswith("Error:"):
                    collected.append(token)
    except Exception as e:  # pragma: no cover - real network failure path
        logger.warning(f"Backend translation LLM call failed: {e}")
        return text
    return ("".join(collected).strip()) or text


async def translate_to_english(
    text: str,
    source_language: str,
    *,
    ai_config: AIConfig | None,
    translate_fn: TranslateFn | None = None,
) -> str:
    """Translate ``text`` into English, honouring the injected ``translate_fn``.

    Tests inject ``translate_fn`` to avoid a live LLM round-trip. Production
    callers pass only ``ai_config`` and get :func:`default_llm_translate`.
    """
    if not text or not text.strip():
        return text
    if source_language == "en":
        return text
    if translate_fn is not None:
        try:
            translated = await translate_fn(text, source_language)
        except Exception as e:
            logger.warning(f"Injected translator failed: {e}")
            return text
        return (translated or "").strip() or text
    return await default_llm_translate(text, source_language, ai_config)


def _build_outbound_translation_prompt(text: str, target_language: str) -> str:
    dst = "Arabic (Modern Standard Arabic)" if target_language == "ar" else target_language.upper()
    return (
        f"Translate the following English message into natural, professional {dst}. "
        "This is a message from a sales agent to a client, so keep the tone warm "
        "and businesslike.\n"
        "CRITICAL: reproduce every URL, payment link, price, currency code, "
        "number, date and order ID EXACTLY as written, character for character. "
        "Do not localise numerals, do not convert currencies, do not reformat "
        "dates. Return only the translation, with no preamble.\n\n"
        f"---\n{text}\n---"
    )


async def translate_from_english(
    text: str,
    target_language: str,
    *,
    ai_config: AIConfig | None,
    translate_fn: TranslateFn | None = None,
) -> str:
    """Translate an English bot reply into the client's language.

    S9: "Responds in the same language — Arabic client gets Arabic replies."
    The LLM-composed path satisfies this through
    :func:`reply_language_instruction`, but every SCRIPTED reply in
    ``support_pipeline`` is written in English, so an Arabic-speaking client
    got English for the deadline gate, the quote, the payment link and the
    escalation notice — i.e. for most of the sales funnel.

    Degrades to the English original on any failure: a client seeing an
    English price is recoverable, a client seeing nothing is not.
    ``translate_fn`` is injected by tests to avoid a live LLM round-trip,
    mirroring :func:`translate_to_english`.
    """
    if not text or not text.strip():
        return text
    if not target_language or target_language == "en":
        return text
    if translate_fn is not None:
        try:
            translated = await translate_fn(text, target_language)
        except Exception as e:
            logger.warning(f"Injected outbound translator failed: {e}")
            return text
        return (translated or "").strip() or text
    if ai_config is None or not (ai_config.api_key or "").strip():
        return text

    from app.bot.provider import create_provider

    provider = create_provider(ai_config)
    messages = [
        {"role": "system", "content": "You are a precise translator."},
        {"role": "user", "content": _build_outbound_translation_prompt(text, target_language)},
    ]
    collected: list[str] = []
    try:
        async for chunk in provider.stream_chat(
            messages=messages,
            tools=None,
            temperature=0.0,
            max_tokens=min(ai_config.max_tokens or 1200, 1200),
        ):
            if chunk.get("type") == "content":
                token = chunk.get("content", "") or ""
                if not token.startswith("Error:"):
                    collected.append(token)
    except Exception as e:  # pragma: no cover - real network failure path
        logger.warning(f"Outbound translation LLM call failed: {e}")
        return text
    return ("".join(collected).strip()) or text


def reply_language_instruction(language: str) -> str:
    """System-prompt fragment forcing the model to reply in ``language``.

    Empty string for English (no fragment needed — that's the model default).
    """
    if language == "ar":
        return (
            "\n\nIMPORTANT: The client is writing in Arabic. Reply in natural, "
            "professional Modern Standard Arabic. Do not mix in English words "
            "unless they are proper nouns, prices, URLs, or order IDs."
        )
    if language == "en":
        return ""
    return f"\n\nIMPORTANT: Reply in {language}."
