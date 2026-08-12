"""
Phone configuration service.

Handles reading/writing agent.phone_config, saving/retrieving encrypted
provider credentials, and registering webhooks with Vapi.
"""

import json
import logging
from uuid import UUID

import httpx

from src.models_mongo.agent import Agent
from src.models_mongo.phone_number import PhoneNumber
from src.models_mongo.phone_provider_credential import PhoneProviderCredential
from src.services.agents.security import decrypt_value, encrypt_value

logger = logging.getLogger(__name__)


class PhoneConfigService:
    """Manages phone-call configuration for agents."""

    # ------------------------------------------------------------------
    # Agent phone_config
    # ------------------------------------------------------------------

    @staticmethod
    async def get_phone_config(agent_id: UUID, tenant_id: UUID) -> dict | None:
        """Return agent.phone_config or None if not set."""
        agent = await Agent.find_one(Agent.id == str(agent_id), Agent.tenant_id == str(tenant_id))
        if not agent:
            return None
        return agent.phone_config

    @staticmethod
    async def save_phone_config(agent_id: UUID, tenant_id: UUID, config: dict) -> None:
        """Persist phone_config on the agent row."""
        agent = await Agent.find_one(Agent.id == str(agent_id), Agent.tenant_id == str(tenant_id))
        if not agent:
            raise ValueError(f"Agent {agent_id} not found")
        agent.phone_config = config
        await agent.save()

    # ------------------------------------------------------------------
    # Provider credentials
    # ------------------------------------------------------------------

    @staticmethod
    async def save_vapi_credential(tenant_id: UUID, api_key: str) -> None:
        """Upsert the Vapi API key (encrypted) for a tenant."""
        cred = await PhoneProviderCredential.find_one(
            PhoneProviderCredential.tenant_id == str(tenant_id),
            PhoneProviderCredential.provider == "vapi",
        )
        encrypted = encrypt_value(json.dumps({"api_key": api_key}))
        if cred:
            cred.credentials_encrypted = encrypted
            cred.is_active = True
            await cred.save()
        else:
            cred = PhoneProviderCredential(
                tenant_id=str(tenant_id),
                provider="vapi",
                credentials_encrypted=encrypted,
                is_active=True,
            )
            await cred.insert()

    @staticmethod
    async def get_vapi_api_key(tenant_id: UUID) -> str | None:
        """Return the decrypted Vapi API key for a tenant, or None."""
        cred = await PhoneProviderCredential.find_one(
            PhoneProviderCredential.tenant_id == str(tenant_id),
            PhoneProviderCredential.provider == "vapi",
            PhoneProviderCredential.is_active == True,  # noqa: E712
        )
        if not cred:
            return None
        try:
            data = json.loads(decrypt_value(cred.credentials_encrypted))
            return data.get("api_key")
        except Exception:
            logger.exception("Failed to decrypt Vapi credential")
            return None

    @staticmethod
    async def has_credential(tenant_id: UUID, provider: str) -> bool:
        """Return True if an active credential exists for the provider."""
        cred = await PhoneProviderCredential.find_one(
            PhoneProviderCredential.tenant_id == str(tenant_id),
            PhoneProviderCredential.provider == provider,
            PhoneProviderCredential.is_active == True,  # noqa: E712
        )
        return cred is not None

    # ------------------------------------------------------------------
    # Phone numbers
    # ------------------------------------------------------------------

    @staticmethod
    async def list_phone_numbers(tenant_id: UUID) -> list[PhoneNumber]:
        return await PhoneNumber.find(
            PhoneNumber.tenant_id == str(tenant_id),
            PhoneNumber.is_active == True,  # noqa: E712
        ).to_list()

    @staticmethod
    async def add_phone_number(
        tenant_id: UUID,
        agent_id: UUID,
        phone_number: str,
        provider: str,
    ) -> PhoneNumber:
        """Register a BYOP phone number for an agent."""
        pn = PhoneNumber(
            tenant_id=str(tenant_id),
            agent_id=str(agent_id),
            provider=provider,
            phone_number=phone_number,
            is_provisioned=False,
            is_active=True,
        )
        await pn.insert()
        return pn

    @staticmethod
    async def remove_phone_number(number_id: UUID, tenant_id: UUID) -> bool:
        """Soft-delete a phone number by setting is_active=False."""
        pn = await PhoneNumber.find_one(
            PhoneNumber.id == str(number_id),
            PhoneNumber.tenant_id == str(tenant_id),
        )
        if not pn:
            return False
        pn.is_active = False
        await pn.save()
        return True

    # ------------------------------------------------------------------
    # Vapi webhook registration
    # ------------------------------------------------------------------

    @staticmethod
    async def register_webhook_with_vapi(
        agent_slug: str,
        api_key: str,
        base_url: str,
    ) -> str | None:
        """
        Create (or update) a Vapi assistant configured with our webhook URL.

        Returns the Vapi assistant ID, or None on failure.
        """
        webhook_url = f"{base_url}/api/v1/phone/webhook/vapi"
        payload = {
            "name": f"synkora-{agent_slug}",
            "model": {
                "provider": "custom-llm",
                "url": webhook_url,
                "urlRequestMetadataEnabled": True,
            },
            "transcriber": {"provider": "deepgram", "model": "nova-2", "language": "en"},
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    "https://api.vapi.ai/assistant",
                    json=payload,
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                if resp.status_code in (200, 201):
                    data = resp.json()
                    assistant_id = data.get("id")
                    logger.info(f"Registered Vapi assistant {assistant_id} for agent {agent_slug}")
                    return assistant_id
                else:
                    logger.warning(f"Vapi assistant registration failed: {resp.status_code} {resp.text}")
                    return None
        except Exception:
            logger.exception(f"Error registering Vapi webhook for agent {agent_slug}")
            return None
