"""
AI_module (Bot Engine) Bridge Service

Outbound HTTP calls this backend ("Engine Room") makes to the separate
AI_module service, per ARCHITECTURE.md §3.2 (Engine Room is the caller).
Mirrors CRMBridgeService's request pattern. Both calls here are notifications
about state this backend already committed (escalation released / payment
confirmed) — failures are logged, not raised, so a temporarily-unreachable
AI_module never blocks the caller's own already-successful action (releasing
an escalation, recording a payment).
"""

import asyncio
import logging
from typing import Optional

import httpx

from src.core.config import settings

logger = logging.getLogger(__name__)


class AIModuleBridgeService:
    """Service for notifying AI_module (Bot Engine) of Engine-Room-side events."""

    def __init__(self):
        self.base_url = getattr(settings, "ai_module_base_url", "http://localhost:3001")
        self.api_key = getattr(settings, "ai_module_api_key", None)
        self.timeout = float(getattr(settings, "ai_module_timeout", 10))

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def _post(self, path: str, payload: dict, max_attempts: int = 3) -> bool:
        """POST with retry-with-backoff on 5xx and connection/timeout errors.
        AI_module's endpoints here are confirmed idempotent (a repeat call for
        an already-confirmed payment returns the existing order rather than
        double-creating), so retrying a transient failure — e.g. AI_module's
        own order creation timing out while this backend was temporarily
        unreachable — is safe. 4xx responses are NOT retried: a bad request or
        auth failure won't fix itself on a second attempt."""
        url = f"{self.base_url.rstrip('/')}{path}"
        backoff = 1.0
        for attempt in range(1, max_attempts + 1):
            is_last_attempt = attempt == max_attempts
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(url, headers=self._headers(), json=payload)
                    if response.status_code >= 500 and not is_last_attempt:
                        logger.warning(
                            f"AI_module bridge call got {response.status_code}, retrying "
                            f"in {backoff}s (attempt {attempt}/{max_attempts}): POST {path}"
                        )
                        await asyncio.sleep(backoff)
                        backoff *= 2
                        continue
                    response.raise_for_status()
                return True
            except httpx.HTTPStatusError as e:
                # 4xx (or a final-attempt 5xx) -- not retryable, or retries exhausted.
                logger.error(f"AI_module bridge call failed: POST {path}, error={e}", exc_info=True)
                return False
            except httpx.HTTPError as e:
                if not is_last_attempt:
                    logger.warning(
                        f"AI_module bridge call error, retrying in {backoff}s "
                        f"(attempt {attempt}/{max_attempts}): POST {path}, error={e}"
                    )
                    await asyncio.sleep(backoff)
                    backoff *= 2
                    continue
                logger.error(f"AI_module bridge call failed: POST {path}, error={e}", exc_info=True)
                return False
        return False

    async def force_support(self, conversation_id: str) -> bool:
        """Tell Bot Engine to resume replying to a conversation whose escalation
        was just released (human handover resolved, or the auto-release timer
        fired). Maps to `POST /api/bot/mode/force-support`."""
        return await self._post(
            "/api/bot/mode/force-support",
            {"conversation_id": conversation_id},
        )

    async def payment_confirmed(
        self,
        conversation_id: Optional[str] = None,
        order_id: Optional[str] = None,
        status: str = "paid",
        instalment_number: Optional[int] = None,
        payment_id: Optional[str] = None,
        amount: Optional[float] = None,
    ) -> bool:
        """Tell Bot Engine a Stripe/Meezan payment was confirmed, so it can
        message the client and create its own order/CRM-client record.
        Maps to `POST /api/bot/payment/confirmed`.

        `instalment_number`/`payment_id`/`amount` are omitted when `None`
        (e.g. a full, non-instalment payment) rather than sent as literal
        `null` — Bot Engine defaults the client-facing message to
        "Instalment 1 of N" when `instalment_number` is absent, so it must be
        sent for every instalment past the first."""
        payload: dict = {"status": status}
        if conversation_id:
            payload["conversation_id"] = conversation_id
        if order_id:
            payload["order_id"] = order_id
        if instalment_number is not None:
            payload["instalment_number"] = instalment_number
        if payment_id:
            payload["payment_id"] = payment_id
        if amount is not None:
            payload["amount"] = amount
        return await self._post("/api/bot/payment/confirmed", payload)

    async def send_message(
        self,
        *,
        conversation_id: Optional[str] = None,
        phone_number: Optional[str] = None,
        template_name: str,
        variables: Optional[dict] = None,
    ) -> bool:
        """Push a proactive/follow-up message through Bot Engine's own
        channel (WhatsApp/widget/etc). Maps to `POST /api/bot/message/send`
        (ARCHITECTURE.md §3.2). Bot Engine's own fallback renderer
        (`_render_template_text`) returns `template_name` verbatim when
        `variables` is empty -- automation's fully-rendered follow-up text
        (`AutomationService._send_message`, this method's one caller) is
        passed as `template_name` for exactly that reason, since this
        platform's automation sequences are freeform message templates, not
        pre-registered Meta WhatsApp template names (registering real
        templates is a separate infra step, not code -- see AI_module's own
        ARCHITECTURE.md). Bot Engine always persists the message into the
        conversation's own history regardless of whether a real outbound
        channel is configured, so a follow-up is visible in the Admin Panel
        even with no WhatsApp number connected yet.
        """
        if not conversation_id and not phone_number:
            logger.warning("send_message called with neither conversation_id nor phone_number")
            return False
        payload: dict = {"template_name": template_name, "variables": variables or {}}
        if conversation_id:
            payload["conversation_id"] = conversation_id
        if phone_number:
            payload["phone_number"] = phone_number
        return await self._post("/api/bot/message/send", payload)
