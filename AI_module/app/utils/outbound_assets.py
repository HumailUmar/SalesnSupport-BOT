"""Normalize/enrich outbound (bot reply) attachment metadata in message.extra_data."""

from __future__ import annotations

from typing import Any

_VALID_ASSET_TYPES = {"image", "video", "file", "link"}
_ASSET_LIST_KEYS = ("attachments", "outbound_assets")


def normalize_outbound_asset(
    raw: object,
    *,
    default_source: str = "",
) -> dict[str, Any] | None:
    """Coerce a loosely-shaped asset dict (e.g. admin-authored rule config) to a
    consistent shape, or None when it has nothing usable (no url)."""
    if not isinstance(raw, dict):
        return None

    url = str(raw.get("url") or "").strip()
    if not url:
        return None

    name = str(raw.get("name") or raw.get("title") or "").strip() or url
    title = str(raw.get("title") or "").strip() or None
    mime = str(raw.get("mime") or "").strip().lower() or None

    asset_type = str(raw.get("type") or "").strip().lower()
    if asset_type not in _VALID_ASSET_TYPES:
        if mime and mime.startswith("image/"):
            asset_type = "image"
        elif mime and mime.startswith("video/"):
            asset_type = "video"
        elif mime:
            asset_type = "file"
        else:
            asset_type = "link"

    size_raw = raw.get("size")
    try:
        size = int(size_raw) if size_raw is not None else None
    except (TypeError, ValueError):
        size = None

    source = str(raw.get("source") or default_source or "").strip() or None

    return {
        "type": asset_type,
        "url": url,
        "name": name,
        "title": title,
        "mime": mime,
        "size": size,
        "source": source,
    }


def enrich_message_extra_data(
    content: str,
    extra_data: dict | None,
) -> dict[str, Any] | None:
    """Validate/normalize any attachment or outbound-asset lists before they're
    persisted on Message.extra_data; drops entries without a usable url."""
    del content  # kept for call-site symmetry (content, extra_data); not needed here

    if not isinstance(extra_data, dict) or not extra_data:
        return extra_data or None

    enriched = dict(extra_data)
    for key in _ASSET_LIST_KEYS:
        raw_list = enriched.get(key)
        if not isinstance(raw_list, list):
            continue
        normalized: list[dict[str, Any]] = []
        for item in raw_list:
            asset = normalize_outbound_asset(item, default_source=key)
            if asset is not None:
                normalized.append(asset)
        enriched[key] = normalized

    return enriched
