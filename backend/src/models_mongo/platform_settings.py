"""Global platform configuration (Stripe, branding, SMTP, storage, rate limits, maintenance mode); typically one record."""

from src.models_mongo.base import MongoBaseDocument

class PlatformSettings(MongoBaseDocument):
    """Global platform configuration; typically only one record exists (or one per tenant override)."""

    tenant_id: str | None = None
    stripe_secret_key: str | None = None
    stripe_publishable_key: str | None = None
    stripe_webhook_secret: str | None = None
    stripe_enabled: str = "false"
    payment_gateway: str = "stripe"
    platform_name: str | None = None
    platform_logo_url: str | None = None
    support_email: str | None = None
    primary_color: str | None = "#3498db"
    secondary_color: str | None = "#2c3e50"
    features_enabled: str | None = None
    smtp_host: str | None = None
    smtp_port: str | None = None
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from_email: str | None = None
    smtp_from_name: str | None = None
    storage_provider: str = "s3"
    storage_config: str | None = None
    analytics_enabled: str = "false"
    analytics_config: str | None = None
    rate_limit_config: str | None = None
    maintenance_mode: str = "false"
    maintenance_message: str | None = None
    app_base_url: str | None = None
    compute_ssh_known_hosts: str | None = None
    compute_default_timeout: str = "300"
    compute_default_max_output: str = "8000"
    compute_default_base_path: str = "/tmp/agent_workspace"
    custom_config: str | None = None

    class Settings:
        name = "platform_settings"

    @property
    def is_stripe_configured(self) -> bool:
        """Check if Stripe is properly configured."""
        return (
            self.stripe_enabled == "true"
            and self.stripe_secret_key is not None
            and self.stripe_publishable_key is not None
            and self.stripe_webhook_secret is not None
        )

    def to_dict(self, exclude: set[str] | None = None) -> dict:
        """Convert to dict, always excluding sensitive fields."""
        exclude = exclude or set()
        exclude.update(
            {
                "stripe_secret_key",
                "stripe_webhook_secret",
                "smtp_password",
                "storage_config",
            }
        )
        return super().to_dict(exclude=exclude)
