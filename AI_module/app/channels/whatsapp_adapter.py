"""WhatsApp Cloud API — webhook verification, message parsing, reply sending."""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.channels.base_adapter import BaseChannelAdapter, ChannelMessage
from app.core.config import settings

# Message types that carry a downloadable media object (Phase 7 — voice notes
# and shared files/images). WhatsApp's payload nests the media object under a
# key matching the message `type` (`msg["audio"]`, `msg["image"]`, ...).
MEDIA_MESSAGE_TYPES = {"audio", "image", "document", "video"}


def extract_media_ref(msg: ChannelMessage) -> dict[str, str] | None:
    """Pull the media object (id/mime_type/filename/caption) off the raw payload.

    Only meaningful for ``msg.msg_type in MEDIA_MESSAGE_TYPES``; returns
    ``None`` otherwise or if the payload doesn't actually carry a media id
    (malformed/partial webhook delivery).
    """
    if msg.msg_type not in MEDIA_MESSAGE_TYPES or not msg.raw:
        return None
    for entry in msg.raw.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for candidate in value.get("messages", []) or []:
                if candidate.get("type") != msg.msg_type:
                    continue
                media = candidate.get(msg.msg_type) or {}
                if not media.get("id"):
                    return None
                return {
                    "id": media["id"],
                    "mime_type": media.get("mime_type", ""),
                    "filename": media.get("filename", ""),
                    "caption": media.get("caption", ""),
                }
    return None


def _resolve_phone_number_id(channel_config: dict[str, Any]) -> str:
    """Channel's own DB config wins; falls back to WHATSAPP_PHONE_NUMBER_ID."""
    return (channel_config.get("phone_number_id") or "").strip() or settings.whatsapp_phone_number_id


def _resolve_access_token(channel_config: dict[str, Any]) -> str:
    """Channel's own DB config wins; falls back to WHATSAPP_TOKEN."""
    return (channel_config.get("access_token") or "").strip() or settings.whatsapp_token


class WhatsAppAdapter(BaseChannelAdapter):
    """Adapter for WhatsApp Cloud API (Meta) webhooks."""

    async def verify_webhook(self, query_params: dict[str, str]) -> str | None:
        mode = query_params.get("hub.mode", "")
        token = query_params.get("hub.verify_token", "")
        challenge = query_params.get("hub.challenge", "")

        if mode == "subscribe":
            return challenge
        return None

    async def parse_message(self, body: bytes, query_params: dict[str, str]) -> ChannelMessage:
        payload = json.loads(body)

        entries = payload.get("entry", [])
        for entry in entries:
            changes = entry.get("changes", [])
            for change in changes:
                value = change.get("value", {})

                if "messages" in value:
                    msgs = value["messages"]
                    if msgs:
                        msg = msgs[0]
                        sender_id = msg.get("from", "")
                        msg_type = msg.get("type", "text")
                        message_id = msg.get("id") or None
                        content = ""
                        if msg_type == "text":
                            content = msg.get("text", {}).get("body", "")
                        elif msg_type == "interactive":
                            interactive = msg.get("interactive", {})
                            content = interactive.get("button_reply", {}).get("id", "")
                            if not content:
                                content = interactive.get("list_reply", {}).get("id", "")

                        return ChannelMessage(
                            sender_id=sender_id,
                            content=content,
                            msg_type=msg_type,
                            message_id=message_id,
                            raw=payload,
                        )

                if "statuses" in value:
                    return ChannelMessage(
                        sender_id="",
                        content="",
                        msg_type="status",
                        raw=payload,
                    )

        raise ValueError(f"Unsupported WhatsApp payload: {payload}")

    async def send_reply(self, channel_config: dict[str, Any], sender_id: str, text: str) -> None:
        phone_number_id = _resolve_phone_number_id(channel_config)
        access_token = _resolve_access_token(channel_config)

        if not phone_number_id or not access_token:
            raise ValueError("WhatsApp phone_number_id and access_token are required")

        url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"
        headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, json={
                "messaging_product": "whatsapp",
                "to": sender_id,
                "type": "text",
                "text": {"body": text[:4096]},
            }, headers=headers)
            resp.raise_for_status()

    async def send_template_message(
        self,
        channel_config: dict[str, Any],
        sender_id: str,
        template_name: str,
        variables: dict[str, Any],
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        """Send a Meta-approved WhatsApp template message (Onboarding Guide
        §19.8): proactive/automated outbound sends must use these, not
        free-form text, outside the 24h customer-service window. Real
        template registration/approval happens in Meta Business Manager --
        infra, not code -- this only builds and sends the payload shape.

        `variables` values are passed as template body parameters in
        insertion order (Meta's template components format doesn't carry
        named placeholders, only positional ``{{1}}``/``{{2}}``/... slots).
        """
        phone_number_id = _resolve_phone_number_id(channel_config)
        access_token = _resolve_access_token(channel_config)
        if not phone_number_id or not access_token:
            raise ValueError("WhatsApp phone_number_id and access_token are required")

        components = []
        if variables:
            components.append(
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": str(value)} for value in variables.values()
                    ],
                }
            )

        url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"
        headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
        payload = {
            "messaging_product": "whatsapp",
            "to": sender_id,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": "en"},
                "components": components,
            },
        }
        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=15.0)
        try:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
        finally:
            if owns_client:
                await client.aclose()

    async def validate_config(self, channel_config: dict[str, Any]) -> bool:
        phone = _resolve_phone_number_id(channel_config)
        token = _resolve_access_token(channel_config)
        return bool(phone and token)

    async def download_media(
        self,
        channel_config: dict[str, Any],
        media_id: str,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> tuple[bytes, str]:
        """Two-step WhatsApp Cloud API media download (Phase 7 — voice notes,
        shared files/images): resolve the CDN URL for `media_id`, then fetch
        the bytes from it. Both requests carry the same bearer token.

        `http_client` lets tests inject a fake transport (same injectable
        pattern as `crm_client.CrmClient`) instead of hitting the real Graph
        API / a real CDN URL.
        """
        access_token = _resolve_access_token(channel_config)
        if not access_token:
            raise ValueError("WhatsApp access_token is required to download media")
        headers = {"Authorization": f"Bearer {access_token}"}

        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=30.0)
        try:
            meta_resp = await client.get(
                f"https://graph.facebook.com/v21.0/{media_id}", headers=headers
            )
            meta_resp.raise_for_status()
            meta = meta_resp.json()
            media_url = meta.get("url")
            if not media_url:
                raise ValueError(f"WhatsApp media {media_id} has no download URL")

            data_resp = await client.get(media_url, headers=headers)
            data_resp.raise_for_status()
            return data_resp.content, meta.get("mime_type", "")
        finally:
            if owns_client:
                await client.aclose()
