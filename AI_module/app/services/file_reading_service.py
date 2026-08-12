"""TRD §4.5 "File & Image Reading" — turn an uploaded file into plain text.

Four requirements from that section live here:

* **Detect file uploads** — :func:`classify_upload` maps an extension/MIME to
  one of ``text`` / ``document`` / ``image`` / ``unsupported``.
* **Document reading** — txt/md/html/csv/docx/pdf, via
  ``knowledge.importer.DocumentImporter``'s per-extension readers (this
  module has never had its own parsing and still doesn't).
* **Image reading** — jpg/jpeg/png, through the product's own **vision**
  model. This is new: the previous version of this module returned ``""``
  for every image because no OCR path existed.
* **Unsupported types** — reported as such rather than as an empty read, so
  the caller can send §4.5's configurable message instead of guessing why
  nothing came back.

Why the return type changed. The old ``extract_text`` returned a bare
``str``, which collapsed three completely different outcomes into ``""``: an
unsupported type, a supported type that failed to parse, and a genuinely
empty file. The caller could only ever say "I couldn't read that", and §4.5's
unsupported-type message was unreachable. :class:`ExtractionResult` keeps them
apart. :func:`extract_text` is preserved as a thin wrapper so existing callers
(the WhatsApp attachment path) are untouched.
"""

from __future__ import annotations

import base64
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.mongo.documents.ai_config import AIConfig


# ── Kinds ───────────────────────────────────────────────────────────────
KIND_TEXT = "text"
KIND_DOCUMENT = "document"
KIND_IMAGE = "image"
KIND_UNSUPPORTED = "unsupported"

# Failure reasons -- distinct from "unsupported", which is a *type* verdict.
REASON_OK = "ok"
REASON_UNSUPPORTED = "unsupported_type"
REASON_EMPTY_FILE = "empty_file"
REASON_NO_TEXT_FOUND = "no_text_found"
REASON_PARSE_FAILED = "parse_failed"
REASON_NO_VISION = "no_vision_model"
REASON_VISION_FAILED = "vision_failed"

_TEXT_SUFFIXES = {".txt", ".md", ".csv", ".html", ".htm"}
_DOCUMENT_SUFFIXES = {".pdf", ".docx"}
# jpg/jpeg/png only -- the formats the client named. webp/gif are deliberately
# left unsupported rather than guessed at: an unsupported reply is honest, a
# failed vision call mid-funnel is not.
_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}

_EXTRACTABLE_SUFFIXES = _TEXT_SUFFIXES | _DOCUMENT_SUFFIXES

_MIME_SUFFIX = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "text/plain": ".txt",
    "text/csv": ".csv",
    "text/html": ".html",
    "text/markdown": ".md",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
}

# A PDF that yields less than this many characters is treated as a scan with
# no text layer and re-read with vision. Deliberately low: a real one-page
# brief comfortably clears it, and a cover-page-only PDF ("Assignment Brief",
# 16 chars) is exactly the case that must fall through to vision rather than
# be extracted as a useless fragment.
_PDF_TEXT_LAYER_MIN_CHARS = 40

# The image is sent inline as a data URI, so it never depends on the upload
# being publicly reachable -- the provider cannot fetch a signed localhost
# URL, and `uploads_require_signed_access` would break it anyway.
_VISION_MAX_TOKENS = 4096

_VISION_SYSTEM_PROMPT = (
    "You transcribe documents from images. You output only the text you can "
    "actually see, and you never invent, complete, summarise or translate "
    "anything. If the image contains no readable text, you output nothing."
)

_VISION_USER_PROMPT = (
    "Transcribe all the text in this image, preserving the reading order and "
    "the line/heading structure as closely as you can. Include headings, "
    "labels, bullet points, dates and numbers exactly as they appear. Do not "
    "add commentary, do not summarise, and do not fill in anything that is "
    "not visible. Output the transcription only."
)


@dataclass(frozen=True)
class ExtractionResult:
    """Outcome of reading one uploaded file.

    ``ok`` means real text came back. Everything else carries a ``reason``
    the caller can turn into an honest client-facing reply -- §4.5's
    configurable message for ``unsupported``, a "couldn't read it" for a
    genuine parse failure.
    """

    text: str
    kind: str
    reason: str

    @property
    def ok(self) -> bool:
        return bool(self.text.strip()) and self.reason == REASON_OK

    @property
    def unsupported(self) -> bool:
        return self.kind == KIND_UNSUPPORTED


def guess_suffix(filename: str, mime_type: str = "") -> str:
    """Lowercased extension for an upload, from the name or failing that the
    MIME type. A browser/WhatsApp upload is not guaranteed to carry either."""
    suffix = Path(filename or "").suffix.lower()
    if suffix:
        return suffix
    base = (mime_type or "").split(";")[0].strip().lower()
    return _MIME_SUFFIX.get(base, "")


# Backwards-compatible private alias -- this name predates the rewrite.
_guess_suffix = guess_suffix


def classify_upload(filename: str, mime_type: str = "") -> str:
    """§4.5 "Detect file uploads": which reading path this file belongs to."""
    suffix = guess_suffix(filename, mime_type)
    if suffix in _IMAGE_SUFFIXES:
        return KIND_IMAGE
    if suffix in _DOCUMENT_SUFFIXES:
        return KIND_DOCUMENT
    if suffix in _TEXT_SUFFIXES:
        return KIND_TEXT
    # An `image/*` MIME with an unknown extension is still not something we
    # claim to read -- jpg/jpeg/png is the supported set, and saying so is
    # better than sending an unreadable format to a vision model.
    return KIND_UNSUPPORTED


def supported_extensions() -> list[str]:
    """Everything §4.5 accepts, for the upload control's own filter."""
    return sorted(s.lstrip(".") for s in _EXTRACTABLE_SUFFIXES | _IMAGE_SUFFIXES)


async def _read_with_importer(data: bytes, suffix: str) -> str:
    """Run the knowledge importer's per-extension reader over ``data``.

    Writes to a temp file because those readers take a path (pdfplumber and
    python-docx both open by path). Raises on parse failure -- the caller
    decides what that means.
    """
    from app.knowledge.importer import DocumentImporter

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(data)
        tmp_path = Path(tmp.name)
    try:
        text = await DocumentImporter()._read_file(tmp_path)
        return (text or "").strip()
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def _data_uri(data: bytes, suffix: str) -> str:
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


async def read_image_text(
    data: bytes,
    *,
    suffix: str = ".jpg",
    ai_config: "AIConfig | None" = None,
) -> ExtractionResult:
    """§4.5 "Image reading" — transcribe an image with the product's vision model.

    Uses the AIConfig the product already runs on rather than introducing a
    second model or API key: the check is
    ``model_capabilities(provider, model).supports_vision``, the same one
    ``bot/engine.py`` uses to decide whether to send image blocks at all. A
    non-vision model returns ``REASON_NO_VISION`` -- the funnel then simply
    asks its questions normally, which is the honest degrade.

    The image goes inline as a base64 data URI, never as a URL: the upload
    lives on local disk behind a signed URL the provider cannot reach.
    """
    if not data:
        return ExtractionResult("", KIND_IMAGE, REASON_EMPTY_FILE)
    if ai_config is None or not (getattr(ai_config, "api_key", "") or "").strip():
        return ExtractionResult("", KIND_IMAGE, REASON_NO_VISION)

    from app.bot.provider import create_provider
    from app.bot.vision_content import build_multimodal_content
    from app.services.model_capabilities import model_capabilities

    if not model_capabilities(ai_config.provider, ai_config.model).supports_vision:
        logger.info(
            "file_reading_no_vision provider={} model={}",
            ai_config.provider, ai_config.model,
        )
        return ExtractionResult("", KIND_IMAGE, REASON_NO_VISION)

    content = build_multimodal_content(
        ai_config.provider, _VISION_USER_PROMPT, [_data_uri(data, suffix)]
    )
    collected: list[str] = []
    try:
        provider = create_provider(ai_config)
        async for chunk in provider.stream_chat(
            messages=[
                {"role": "system", "content": _VISION_SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            tools=None,
            temperature=0.0,
            max_tokens=_VISION_MAX_TOKENS,
        ):
            if chunk.get("type") == "content":
                token = chunk.get("content", "") or ""
                # `stream_chat` reports provider failures as a content chunk
                # beginning "Error:" rather than raising -- transcribing that
                # string as if it were the document is the one thing this
                # must not do.
                if token.startswith("Error:"):
                    logger.warning("file_reading_vision_error {}", token[:200])
                    return ExtractionResult("", KIND_IMAGE, REASON_VISION_FAILED)
                collected.append(token)
    except Exception as exc:  # pragma: no cover - real network failure path
        logger.warning("Image text extraction failed: {}", exc)
        return ExtractionResult("", KIND_IMAGE, REASON_VISION_FAILED)

    text = "".join(collected).strip()
    if not text:
        return ExtractionResult("", KIND_IMAGE, REASON_NO_TEXT_FOUND)
    return ExtractionResult(text, KIND_IMAGE, REASON_OK)


async def read_upload(
    data: bytes,
    *,
    filename: str = "",
    mime_type: str = "",
    ai_config: "AIConfig | None" = None,
) -> ExtractionResult:
    """Read any upload §4.5 supports; report precisely why when it can't.

    A **PDF with no text layer** (a scan, or a photo saved as a PDF) is
    re-read through the vision path rather than reported as empty -- that is
    the commonest way a client's assignment brief arrives, and extracting
    nothing from it would send them back to answering every question by hand.
    """
    if not data:
        return ExtractionResult("", KIND_UNSUPPORTED, REASON_EMPTY_FILE)

    kind = classify_upload(filename, mime_type)
    if kind == KIND_UNSUPPORTED:
        logger.info(
            "file_reading_unsupported filename={!r} mime={!r}", filename, mime_type
        )
        return ExtractionResult("", KIND_UNSUPPORTED, REASON_UNSUPPORTED)

    suffix = guess_suffix(filename, mime_type)

    if kind == KIND_IMAGE:
        return await read_image_text(data, suffix=suffix, ai_config=ai_config)

    try:
        text = await _read_with_importer(data, suffix)
    except Exception as exc:
        logger.warning(
            "File text extraction failed for {}: {}", filename or "(unnamed)", exc
        )
        return ExtractionResult("", kind, REASON_PARSE_FAILED)

    if suffix == ".pdf" and len(text) < _PDF_TEXT_LAYER_MIN_CHARS:
        # No usable text layer -> treat the page as an image.
        logger.info(
            "file_reading_pdf_no_text_layer filename={!r} chars={} -- trying vision",
            filename, len(text),
        )
        vision = await read_image_text(data, suffix=".png", ai_config=ai_config)
        if vision.ok:
            return ExtractionResult(vision.text, KIND_DOCUMENT, REASON_OK)
        # Keep whatever little the text layer had rather than losing it.
        if text:
            return ExtractionResult(text, kind, REASON_OK)
        return ExtractionResult("", kind, vision.reason)

    if not text:
        return ExtractionResult("", kind, REASON_NO_TEXT_FOUND)
    return ExtractionResult(text, kind, REASON_OK)


async def extract_text(data: bytes, *, filename: str = "", mime_type: str = "") -> str:
    """Best-effort text extraction. Returns "" when nothing could be read.

    Kept for the callers that predate :func:`read_upload` (the WhatsApp
    attachment path), whose behaviour is unchanged: no ai_config is passed,
    so images still return "" there exactly as before.
    """
    result = await read_upload(data, filename=filename, mime_type=mime_type)
    return result.text
