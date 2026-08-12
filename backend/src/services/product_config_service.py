"""
Product Configuration Service

Manages per-product configuration settings.
All Engine Room features read config from here instead of hardcoding values.
"""

import logging
from typing import Optional, Dict, Any
from decimal import Decimal


from src.models_mongo.product_config import ProductConfig

logger = logging.getLogger(__name__)


class ProductConfigService:
    """Service for managing product-level configuration."""

    # Any caller resolving "this tenant's own config" without a specific
    # product_id in hand (automation, negotiation stage templates, etc.)
    # should use this constant so they all read/write the same row the
    # Admin Panel's Settings page edits.
    DEFAULT_PRODUCT_ID = "default"

    # What DEFAULT_PRODUCT_ID used to be, back when this platform served one
    # academic-writing tenant. Live rows are still keyed to it, so `get_config`
    # transparently falls back to it rather than orphaning them. Nothing is
    # renamed in the database -- the old key keeps working indefinitely, and a
    # tenant that never had one is unaffected.
    LEGACY_DEFAULT_PRODUCT_ID = "academic-support"

    def __init__(self):
        self._cache: Dict[str, ProductConfig] = {}  # Simple in-memory cache

    async def get_config(
        self,
        tenant_id: str,
        product_id: str
    ) -> Optional[ProductConfig]:
        """
        Get product configuration.

        Returns default config if not found.
        """
        cache_key = f"{tenant_id}:{product_id}"

        # Check cache
        if cache_key in self._cache:
            return self._cache[cache_key]

        try:
            config = await ProductConfig.find_one(
                ProductConfig.tenant_id == tenant_id,
                ProductConfig.product_id == product_id,
            )

            if config:
                self._cache[cache_key] = config
                return config

            # Pre-rename rows are keyed to "academic-support" (see
            # LEGACY_DEFAULT_PRODUCT_ID). Only consulted for the default key --
            # a real bot_id that has no row genuinely has no row.
            if product_id == self.DEFAULT_PRODUCT_ID:
                legacy = await ProductConfig.find_one(
                    ProductConfig.tenant_id == tenant_id,
                    ProductConfig.product_id == self.LEGACY_DEFAULT_PRODUCT_ID,
                )
                if legacy:
                    logger.info(
                        "Serving %s:%s from its pre-rename row (%s)",
                        tenant_id, product_id, self.LEGACY_DEFAULT_PRODUCT_ID,
                    )
                    self._cache[cache_key] = legacy
                    return legacy

            # Return default config if not found
            logger.warning(f"No config found for {tenant_id}:{product_id}, using defaults")
            return self._get_default_config(tenant_id, product_id)

        except Exception as e:
            logger.error(f"Error fetching product config: {e}")
            return self._get_default_config(tenant_id, product_id)

    def _get_default_config(self, tenant_id: str, product_id: str) -> ProductConfig:
        """Return default configuration."""
        config = ProductConfig(
            tenant_id=tenant_id,
            product_id=product_id,
            product_name=product_id.replace("_", " ").title()
        )
        return config

    async def create_config(
        self,
        tenant_id: str,
        product_id: str,
        **kwargs
    ) -> ProductConfig:
        """Create new product configuration."""
        try:
            config = ProductConfig(
                tenant_id=tenant_id,
                product_id=product_id,
                **kwargs
            )

            await config.insert()

            # Update cache
            cache_key = f"{tenant_id}:{product_id}"
            self._cache[cache_key] = config

            logger.info(f"Created config for {tenant_id}:{product_id}")
            return config

        except Exception as e:
            logger.error(f"Error creating product config: {e}")
            raise

    async def list_configs(self, tenant_id: str) -> list[ProductConfig]:
        """List every saved product configuration for a tenant."""
        try:
            return await ProductConfig.find(
                ProductConfig.tenant_id == tenant_id,
            ).to_list()
        except Exception as e:
            logger.error(f"Error listing product configs for tenant {tenant_id}: {e}")
            return []

    async def delete_config(self, tenant_id: str, product_id: str) -> bool:
        """Delete a saved product configuration, reverting that product to defaults."""
        try:
            config = await ProductConfig.find_one(
                ProductConfig.tenant_id == tenant_id,
                ProductConfig.product_id == product_id,
            )
            if not config:
                return False

            await config.delete()

            cache_key = f"{tenant_id}:{product_id}"
            self._cache.pop(cache_key, None)

            logger.info(f"Deleted config for {tenant_id}:{product_id}")
            return True
        except Exception as e:
            logger.error(f"Error deleting product config: {e}")
            return False

    async def update_config(
        self,
        tenant_id: str,
        product_id: str,
        updates: Dict[str, Any]
    ) -> bool:
        """Update product configuration."""
        try:
            config = await ProductConfig.find_one(
                ProductConfig.tenant_id == tenant_id,
                ProductConfig.product_id == product_id,
            )

            if not config:
                logger.error(f"Config not found for {tenant_id}:{product_id}")
                return False

            # Update fields
            for key, value in updates.items():
                if hasattr(config, key):
                    setattr(config, key, value)

            await config.save()

            # Invalidate cache
            cache_key = f"{tenant_id}:{product_id}"
            if cache_key in self._cache:
                del self._cache[cache_key]

            logger.info(f"Updated config for {tenant_id}:{product_id}")
            return True

        except Exception as e:
            logger.error(f"Error updating product config: {e}")
            return False
    
    # Convenience methods for specific config values
    
    async def get_vat_rate(self, tenant_id: str, product_id: str) -> Decimal:
        """Get VAT rate for product."""
        config = await self.get_config(tenant_id, product_id)
        return config.vat_rate if config.vat_rate else Decimal("0.05")
    
    async def get_transaction_fee_rate(self, tenant_id: str, product_id: str) -> Decimal:
        """Get transaction fee rate for product."""
        config = await self.get_config(tenant_id, product_id)
        return config.transaction_fee_rate if config.transaction_fee_rate else Decimal("0.04")
    
    async def get_negotiation_max_stages(self, tenant_id: str, product_id: str) -> int:
        """Get max negotiation stages."""
        config = await self.get_config(tenant_id, product_id)
        return config.negotiation_max_stages or 13
    
    async def get_discount_validity_hours(self, tenant_id: str, product_id: str) -> int:
        """Get discount validity period."""
        config = await self.get_config(tenant_id, product_id)
        return config.negotiation_discount_validity_hours or 24
    
    async def get_payment_provider_order(self, tenant_id: str, product_id: str) -> list:
        """Get payment provider preference order."""
        config = await self.get_config(tenant_id, product_id)
        return config.payment_provider_order or ["meezan", "stripe"]
    
    async def is_stripe_enabled(self, tenant_id: str, product_id: str) -> bool:
        """Check if Stripe is enabled for product."""
        config = await self.get_config(tenant_id, product_id)
        return config.stripe_enabled if config.stripe_enabled is not None else True
    
    async def is_meezan_enabled(self, tenant_id: str, product_id: str) -> bool:
        """Check if Meezan is enabled for product."""
        config = await self.get_config(tenant_id, product_id)
        return config.meezan_enabled if config.meezan_enabled is not None else True
    
    async def get_failure_threshold(self, tenant_id: str, product_id: str) -> Decimal:
        """Grade failure threshold — an academic-writing concept, so it lives in
        `custom_settings` rather than as a fixed field every tenant carries."""
        config = await self.get_config(tenant_id, product_id)
        return config.custom_decimal("failure_percentage", Decimal("40.00"))

    async def get_low_marks_threshold(self, tenant_id: str, product_id: str) -> Decimal:
        """Low-marks threshold — see `get_failure_threshold` on why this is a
        custom setting."""
        config = await self.get_config(tenant_id, product_id)
        return config.custom_decimal("low_marks_percentage", Decimal("50.00"))
    
    async def get_escalation_contacts(self, tenant_id: str, product_id: str) -> Dict[str, str]:
        """Get escalation contact emails."""
        config = await self.get_config(tenant_id, product_id)
        return {
            "sales": config.escalation_sales_contact,
            "support": config.escalation_support_contact
        }
    
    async def get_auto_release_minutes(self, tenant_id: str, product_id: str) -> int:
        """Get escalation auto-release timer."""
        config = await self.get_config(tenant_id, product_id)
        return config.auto_release_minutes or 15
    
    def clear_cache(self):
        """Clear configuration cache."""
        self._cache.clear()
        logger.info("Product config cache cleared")
