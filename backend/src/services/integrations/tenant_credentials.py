"""Per-tenant integration credentials, with a global-env fallback.

The gap this closes: the Stripe secret key, the Meezan API key, the CRM base URL
and the AI_module base URL were all read from **global environment variables**.
Two tenants on one deployment therefore shared one CRM and one merchant account
— every tenant's payments landing in the same Stripe account. That is a hard
blocker for onboarding a second paying customer, and it is independent of
anything to do with domain genericity.

`IntegrationConfig` already modelled the right thing (per-tenant, per-provider,
encrypted, with platform defaults and tenant overrides) and already had a
service with a tenant→platform fallback. It simply was not wired into the
payment or CRM services. This module is that wiring.

**Resolution order** for every credential:

1. This tenant's own `IntegrationConfig` row.
2. The platform-wide `IntegrationConfig` row (`tenant_id = None`).
3. The global environment variable.

Step 3 is what makes this safe to deploy before anyone has configured anything:
a single-tenant deployment behaves exactly as it does today, and a tenant that
adds their own credentials transparently starts using them.
"""

import logging
from typing import Any, Optional
from uuid import UUID

from src.core.config import settings

logger = logging.getLogger(__name__)

INTEGRATION_TYPE_PAYMENT = "payment"
INTEGRATION_TYPE_CRM = "crm"
INTEGRATION_TYPE_AI = "ai"


async def _config_data(
    tenant_id: Optional[UUID | str], integration_type: str, provider: str
) -> dict[str, Any]:
    """Fetch decrypted config for a tenant/type/provider, or {} if none.

    Never raises: a credential lookup failing must not take down a payment or a
    CRM call that would otherwise have worked off the environment fallback.
    """
    try:
        from src.services.integrations.integration_config_service import (
            IntegrationConfigService,
        )

        resolved_tenant: Optional[UUID] = None
        if tenant_id is not None:
            resolved_tenant = tenant_id if isinstance(tenant_id, UUID) else UUID(str(tenant_id))

        data = await IntegrationConfigService().get_active_config_data(
            resolved_tenant, integration_type, provider
        )
        return data or {}
    except ValueError:
        # tenant_id wasn't a UUID — several callers pass an opaque product id.
        # Not an error worth logging loudly; just means "no tenant config".
        return {}
    except Exception as e:
        logger.warning(
            "Could not load %s/%s integration config: %s — falling back to environment",
            integration_type, provider, e,
        )
        return {}


async def get_stripe_credentials(tenant_id: Optional[UUID | str]) -> dict[str, Any]:
    """Stripe secret key and webhook secret for this tenant."""
    data = await _config_data(tenant_id, INTEGRATION_TYPE_PAYMENT, "stripe")
    return {
        "secret_key": data.get("secret_key") or getattr(settings, "stripe_secret_key", None),
        "webhook_secret": (
            data.get("webhook_secret") or getattr(settings, "stripe_webhook_secret", None)
        ),
        # True when the tenant has their own merchant account, which callers can
        # log — sending one tenant's payments to another's Stripe account is the
        # kind of failure that should be traceable after the fact.
        "tenant_scoped": bool(data.get("secret_key")),
    }


async def get_meezan_credentials(tenant_id: Optional[UUID | str]) -> dict[str, Any]:
    """Meezan API key, merchant id, webhook secret and base URL for this tenant."""
    data = await _config_data(tenant_id, INTEGRATION_TYPE_PAYMENT, "meezan")
    return {
        "api_key": data.get("api_key") or getattr(settings, "meezan_api_key", None),
        "merchant_id": data.get("merchant_id") or getattr(settings, "meezan_merchant_id", None),
        "webhook_secret": (
            data.get("webhook_secret") or getattr(settings, "meezan_webhook_secret", None)
        ),
        "api_base_url": (
            data.get("api_base_url")
            or getattr(settings, "meezan_api_url", "https://api.meezanbank.com/v1")
        ),
        "tenant_scoped": bool(data.get("api_key")),
    }


async def get_crm_credentials(tenant_id: Optional[UUID | str]) -> dict[str, Any]:
    """CRM base URL and API key for this tenant.

    Every tenant in a real multi-tenant SaaS has their own CRM; this is what
    makes that possible without a separate deployment per customer.
    """
    data = await _config_data(tenant_id, INTEGRATION_TYPE_CRM, "default")
    return {
        "base_url": (
            data.get("base_url")
            or getattr(settings, "crm_api_url", "http://localhost:8080/api")
        ),
        "api_key": data.get("api_key") or getattr(settings, "crm_api_key", None),
        "tenant_scoped": bool(data.get("base_url")),
    }


async def get_ai_module_credentials(tenant_id: Optional[UUID | str]) -> dict[str, Any]:
    """AI_module base URL and key for this tenant.

    Mentioned in the readiness report's multi-tenancy finding but omitted from
    its phase table — it is the same global-env problem as the other three.
    """
    data = await _config_data(tenant_id, INTEGRATION_TYPE_AI, "ai_module")
    return {
        # `ai_module_base_url` is the real setting name — it must match what
        # AIModuleAdminService reads, or the environment fallback silently
        # yields None and every call goes nowhere.
        "base_url": (
            data.get("base_url")
            or getattr(settings, "ai_module_base_url", "http://localhost:3001")
        ),
        "api_key": data.get("api_key") or getattr(settings, "ai_module_api_key", None),
        "tenant_scoped": bool(data.get("base_url")),
    }
