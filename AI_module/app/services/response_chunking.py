"""Split a long reply into several smaller sequential messages instead of
one long block (TRD §4.1.2 "Chunked responses" / §4.3.2 ``chunk_size``,
default 1000 characters).

Pure function -- no I/O. The WhatsApp channel service is the only current
caller (``whatsapp_channel_service.py::_generate_and_send_reply``): widget
and direct-API consumers already receive the reply progressively as it
streams token-by-token, so they don't need discrete chunking the way a
single WhatsApp message send does.
"""

from __future__ import annotations

_PARAGRAPH_SEP = "\n\n"


def chunk_reply(text: str, chunk_size: int) -> list[str]:
    """Split ``text`` into chunks of at most ``chunk_size`` characters.

    Prefers splitting on paragraph boundaries, then sentence-ish boundaries
    (". ", "! ", "? ", "\\n"), then falls back to a hard character cut only
    if a single unit is itself longer than ``chunk_size``. Returns ``[text]``
    unchanged when it already fits (or ``chunk_size`` is non-positive, i.e.
    chunking disabled).
    """
    text = (text or "").strip()
    if not text:
        return []
    if chunk_size <= 0 or len(text) <= chunk_size:
        return [text]

    paragraphs = text.split(_PARAGRAPH_SEP)
    chunks: list[str] = []
    current = ""

    def _flush() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    for paragraph in paragraphs:
        candidate = f"{current}{_PARAGRAPH_SEP}{paragraph}" if current else paragraph
        if len(candidate) <= chunk_size:
            current = candidate
            continue
        _flush()
        if len(paragraph) <= chunk_size:
            current = paragraph
            continue
        # Paragraph itself is too long -- fall back to sentence-ish splits.
        for piece in _split_long_unit(paragraph, chunk_size):
            chunks.append(piece)
    _flush()
    return chunks


def _split_long_unit(text: str, chunk_size: int) -> list[str]:
    import re

    sentences = re.split(r"(?<=[.!?])\s+", text)
    pieces: list[str] = []
    current = ""
    for sentence in sentences:
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= chunk_size:
            current = candidate
            continue
        if current:
            pieces.append(current)
            current = ""
        if len(sentence) <= chunk_size:
            current = sentence
        else:
            # A single sentence longer than chunk_size -- word-wrap so a
            # cut never lands mid-word; only a single word longer than
            # chunk_size itself gets a hard character cut (unavoidable).
            pieces.extend(_word_wrap(sentence, chunk_size))
    if current:
        pieces.append(current)
    return pieces


def _word_wrap(text: str, chunk_size: int) -> list[str]:
    words = text.split(" ")
    pieces: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip() if current else word
        if len(candidate) <= chunk_size:
            current = candidate
            continue
        if current:
            pieces.append(current)
            current = ""
        if len(word) <= chunk_size:
            current = word
        else:
            for i in range(0, len(word), chunk_size):
                pieces.append(word[i : i + chunk_size])
    if current:
        pieces.append(current)
    return pieces
