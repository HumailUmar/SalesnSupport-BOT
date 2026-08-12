"""AI_module (Bot Engine) admin bridge — the calls the Admin Panel needs to
manage bots, LLM configs, Question Bank scenarios, and conversation history,
all of which live on AI_module per ARCHITECTURE.md §3.4/§8, not this backend.

Authenticates to AI_module as a service account (`POST /api/auth/login`,
`AI_MODULE_ADMIN_USERNAME`/`AI_MODULE_ADMIN_PASSWORD`) and caches the JWT —
mirrors the pattern AI_module's own `crm_client.py` uses for its calls into
this backend. This keeps AI_module's JWT entirely server-side: the Admin
Panel frontend authenticates only against this backend, the same as every
other page, and never handles an AI_module token or login flow itself.
"""

import logging
from typing import Any, Optional

import httpx

from src.core.config import settings

logger = logging.getLogger(__name__)


class AIModuleAdminError(Exception):
    """Raised when an AI_module admin call fails after retry-on-401."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class _ServiceSession:
    """Module-level cached JWT so every request doesn't re-login."""

    token: Optional[str] = None


_session = _ServiceSession()


class AIModuleAdminService:
    def __init__(self):
        self.base_url = getattr(settings, "ai_module_base_url", "http://localhost:3001").rstrip("/")
        self.username = getattr(settings, "ai_module_admin_username", "admin")
        self.password = getattr(settings, "ai_module_admin_password", "admin123")
        self.timeout = float(getattr(settings, "ai_module_timeout", 10))

    async def _login(self, client: httpx.AsyncClient) -> str:
        response = await client.post(
            f"{self.base_url}/api/auth/login",
            json={"username": self.username, "password": self.password},
        )
        response.raise_for_status()
        token = response.json()["access_token"]
        _session.token = token
        return token

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: Optional[dict] = None,
        params: Optional[dict] = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            if not _session.token:
                await self._login(client)

            async def _do():
                return await client.request(
                    method,
                    url,
                    json=json,
                    params=params,
                    headers={"Authorization": f"Bearer {_session.token}"},
                )

            try:
                response = await _do()
                if response.status_code == 401:
                    # Token expired/invalid — re-login once and retry.
                    await self._login(client)
                    response = await _do()
                response.raise_for_status()
            except httpx.HTTPStatusError as e:
                logger.error(f"AI_module admin call failed: {method} {path}, error={e}")
                raise AIModuleAdminError(
                    e.response.json().get("detail", str(e)) if e.response.content else str(e),
                    status_code=e.response.status_code,
                ) from e
            except httpx.HTTPError as e:
                logger.error(f"AI_module admin call unreachable: {method} {path}, error={e}")
                raise AIModuleAdminError(f"AI_module unreachable: {e}") from e

            if response.status_code == 204 or not response.content:
                return None
            return response.json()

    # ── Bots / products (CustomerConfig) ──────────────────────────────

    async def list_bots(self) -> list[dict]:
        return await self._request("GET", "/api/agents/customer-configs")

    async def get_bot(self, bot_id: str) -> dict:
        return await self._request("GET", f"/api/agents/customer-configs/{bot_id}")

    async def create_bot(self, payload: dict) -> dict:
        return await self._request("POST", "/api/agents/customer-configs", json=payload)

    async def update_bot(self, bot_id: str, payload: dict) -> dict:
        return await self._request("PUT", f"/api/agents/customer-configs/{bot_id}", json=payload)

    async def delete_bot(self, bot_id: str) -> None:
        await self._request("DELETE", f"/api/agents/customer-configs/{bot_id}")

    # ── LLM configs ────────────────────────────────────────────────────

    async def list_llm_configs(self) -> list[dict]:
        return await self._request("GET", "/api/agents/ai-configs")

    async def get_llm_config(self, config_id: str) -> dict:
        return await self._request("GET", f"/api/agents/ai-configs/{config_id}")

    async def create_llm_config(self, payload: dict) -> dict:
        return await self._request("POST", "/api/agents/ai-configs", json=payload)

    async def update_llm_config(self, config_id: str, payload: dict) -> dict:
        return await self._request("PUT", f"/api/agents/ai-configs/{config_id}", json=payload)

    async def delete_llm_config(self, config_id: str) -> None:
        await self._request("DELETE", f"/api/agents/ai-configs/{config_id}")

    async def test_llm_connection(self, payload: dict) -> dict:
        return await self._request("POST", "/api/agents/ai-configs/test", json=payload)

    async def fetch_llm_models(self, payload: dict) -> dict:
        return await self._request("POST", "/api/agents/ai-configs/models", json=payload)

    # ── Question Bank scenarios (per bot) ─────────────────────────────

    async def list_question_bank(self, bot_id: str, active_only: bool = False) -> list[dict]:
        return await self._request(
            "GET",
            f"/api/agents/customer-configs/{bot_id}/question-bank",
            params={"active_only": active_only} if active_only else None,
        )

    async def get_question_bank_scenario(self, bot_id: str, scenario_id: str) -> dict:
        return await self._request(
            "GET", f"/api/agents/customer-configs/{bot_id}/question-bank/{scenario_id}"
        )

    async def create_question_bank_scenario(self, bot_id: str, payload: dict) -> dict:
        return await self._request(
            "POST", f"/api/agents/customer-configs/{bot_id}/question-bank", json=payload
        )

    async def update_question_bank_scenario(self, bot_id: str, scenario_id: str, payload: dict) -> dict:
        return await self._request(
            "PATCH",
            f"/api/agents/customer-configs/{bot_id}/question-bank/{scenario_id}",
            json=payload,
        )

    async def delete_question_bank_scenario(self, bot_id: str, scenario_id: str) -> None:
        await self._request(
            "DELETE", f"/api/agents/customer-configs/{bot_id}/question-bank/{scenario_id}"
        )

    async def reseed_question_bank(self, bot_id: str) -> dict:
        return await self._request(
            "POST", f"/api/agents/customer-configs/{bot_id}/question-bank/reseed-defaults"
        )

    # ── Conversations (AI_module's own history/summary/memory) ───────

    async def list_conversations(
        self,
        skip: int = 0,
        limit: int = 50,
        status_filter: Optional[str] = None,
        search: Optional[str] = None,
        customer_id: Optional[str] = None,
    ) -> dict:
        """AI_module's conversation list — **tenant-wide and bot-agnostic**.

        Not used by the Admin Panel's own conversation page: this endpoint has
        no bot dimension, so serving it directly showed every bot's history in
        every bot's workspace. That page reads the shared `conversations`
        collection filtered by `BotScopeService.customer_config_ids` instead
        (see `ai_module_admin_controller.list_conversations`). Anything calling
        this must do its own bot scoping.
        """
        params = {"skip": skip, "limit": limit}
        if status_filter:
            params["status_filter"] = status_filter
        if search:
            params["search"] = search
        if customer_id:
            params["customer_id"] = customer_id
        return await self._request("GET", "/api/chat/conversations", params=params)

    async def get_conversation_stats(self) -> dict:
        return await self._request("GET", "/api/chat/conversations/stats")

    async def get_conversation(self, conversation_id: str) -> dict:
        return await self._request("GET", f"/api/chat/conversations/{conversation_id}")

    async def get_conversation_summary(self, conversation_id: str) -> dict:
        return await self._request("GET", f"/api/chat/conversations/{conversation_id}/summary")

    async def get_conversation_memory(self, conversation_id: str) -> dict:
        return await self._request("GET", f"/api/chat/conversations/{conversation_id}/memory")

    async def close_conversation(self, conversation_id: str) -> dict:
        return await self._request("POST", f"/api/chat/conversations/{conversation_id}/close")
