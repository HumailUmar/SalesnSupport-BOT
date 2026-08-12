"""Multimodal (image) content-block building for vision-capable models.

``app/utils/chat_upload.py::attachment_prompt_text`` -- the only place an
attachment currently reaches the LLM -- folds every attachment into plain
text ("[图片] photo.jpg (https://...)"), by its own docstring, "without
vision input": even a vision-capable model (GPT-4o, Claude, Gemini) never
actually sees the image, only a filename/URL description. This module is
the real image path, used from ``bot/engine.py`` only when
``app.services.model_capabilities.model_capabilities(provider, model)
.supports_vision`` is true and the message has an image attachment; every
other case (non-vision model, no image, video/file attachments) keeps
today's exact ``attachment_prompt_text`` behavior untouched.

Providers use different content-block shapes for the same intent:
- OpenAI-compatible (``openai``/``deepseek``/``groq``/``ollama``, all sharing
  ``app.bot.provider.OpenAIProvider``'s base): ``{"type": "image_url",
  "image_url": {"url": ...}}``.
- Anthropic: ``{"type": "image", "source": {"type": "url", "url": ...}}``.

``app/bot/provider.py``'s ``OpenAIProvider``/``AnthropicProvider.stream_chat``
both pass ``message["content"]`` straight through to their SDK untouched
(confirmed by reading both), so returning a list-of-blocks here needs no
provider.py changes -- the SDKs accept list content natively.

Not independently verified against a live Gemini/Groq/Ollama vision call (no
API key available while building this) -- Gemini/Groq/Ollama get the same
OpenAI-compatible block shape as openai/deepseek since ``app.bot.provider``
routes them through OpenAI-compatible or their own SDKs, but only OpenAI's
own wire format is documented with confidence here.
"""

from __future__ import annotations

from typing import Any


def extract_image_urls(extra_data: dict | None) -> list[str]:
    """Image attachment URLs from a message's ``extra_data.attachments``."""
    if not isinstance(extra_data, dict):
        return []
    attachments = extra_data.get("attachments")
    if not isinstance(attachments, list):
        return []
    urls: list[str] = []
    for item in attachments:
        if not isinstance(item, dict):
            continue
        mime = str(item.get("mime") or "").strip().lower()
        url = str(item.get("url") or "").strip()
        if mime.startswith("image/") and url:
            urls.append(url)
    return urls


def build_multimodal_content(
    provider: str, text: str, image_urls: list[str]
) -> str | list[dict[str, Any]]:
    """Build the ``content`` value for a user message with image attachments.

    Returns plain ``text`` unchanged when there are no images (matching
    ``attachment_prompt_text``'s existing string-content behavior exactly).
    """
    if not image_urls:
        return text

    p = (provider or "").lower()
    blocks: list[dict[str, Any]] = []
    if text:
        blocks.append({"type": "text", "text": text})

    if p == "anthropic":
        for url in image_urls:
            blocks.append({"type": "image", "source": {"type": "url", "url": url}})
    else:
        # OpenAI-compatible shape used for openai/deepseek/groq/ollama and as
        # the safe default for any other/unknown provider string.
        for url in image_urls:
            blocks.append({"type": "image_url", "image_url": {"url": url}})

    return blocks
