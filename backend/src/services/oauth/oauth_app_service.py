"""Service for managing OAuth apps with platform-level fallback support.

This service handles retrieval of OAuth apps with automatic fallback to platform apps
when a tenant doesn't have their own OAuth app for a provider.

Platform OAuth apps (is_platform_app=True, tenant_id=None) are Synkora-provided
integrations that any tenant can use without setting up their own OAuth credentials.
"""

from uuid import UUID


from src.models_mongo.oauth_app import OAuthApp
from src.models_mongo.tenant import Tenant


class OAuthAppService:
    """Service for OAuth app management with platform app fallback."""

    async def get_oauth_app(
        self,
        tenant_id: UUID,
        provider: str,
        *,
        app_id: int | None = None,
        auth_method: str | None = None,
        include_platform_apps: bool = True,
    ) -> OAuthApp | None:
        """
        Get an OAuth app for a tenant with automatic fallback to platform apps.

        Priority order:
        1. Tenant's own app (if app_id specified, use that)
        2. Tenant's default app for the provider
        3. Platform app (if enabled for tenant and include_platform_apps=True)

        Args:
            tenant_id: The tenant's UUID
            provider: OAuth provider name (github, slack, gitlab, zoom, gmail)
            app_id: Optional specific app ID to retrieve
            auth_method: Optional filter by auth method (oauth, api_token)
            include_platform_apps: Whether to fallback to platform apps (default True)

        Returns:
            OAuthApp or None if not found
        """
        provider = provider.lower()

        # If specific app_id provided, get that app
        if app_id is not None:
            app = await OAuthApp.get(str(app_id))
            if app:
                # Verify tenant ownership or platform app
                if app.tenant_id == str(tenant_id) or app.is_platform_app:
                    # Check if platform app is enabled for this tenant
                    if app.is_platform_app and not await self._is_platform_app_enabled(tenant_id, provider):
                        return None
                    return app
            return None

        # Try tenant's own apps first
        conditions = [
            OAuthApp.tenant_id == str(tenant_id),
            OAuthApp.provider == provider,
            OAuthApp.is_active == True,  # noqa: E712
        ]

        if auth_method:
            conditions.append(OAuthApp.auth_method == auth_method)

        # Prefer default app
        tenant_app = await OAuthApp.find_one(*conditions, OAuthApp.is_default == True)  # noqa: E712
        if not tenant_app:
            tenant_app = await OAuthApp.find_one(*conditions)

        if tenant_app:
            return tenant_app

        # Fallback to platform app if enabled
        if include_platform_apps and await self._is_platform_app_enabled(tenant_id, provider):
            return await self.get_platform_app(provider, auth_method=auth_method)

        return None

    async def get_platform_app(
        self,
        provider: str,
        *,
        auth_method: str | None = None,
    ) -> OAuthApp | None:
        """
        Get a platform-level OAuth app.

        Args:
            provider: OAuth provider name
            auth_method: Optional filter by auth method

        Returns:
            Platform OAuthApp or None
        """
        provider = provider.lower()

        conditions = [
            OAuthApp.is_platform_app == True,  # noqa: E712
            OAuthApp.tenant_id == None,  # noqa: E711
            OAuthApp.provider == provider,
            OAuthApp.is_active == True,  # noqa: E712
        ]

        if auth_method:
            conditions.append(OAuthApp.auth_method == auth_method)

        return await OAuthApp.find_one(*conditions)

    async def list_available_apps(
        self,
        tenant_id: UUID,
        provider: str | None = None,
    ) -> list[dict]:
        """
        List all OAuth apps available to a tenant (tenant's own + enabled platform apps).

        Args:
            tenant_id: The tenant's UUID
            provider: Optional filter by provider

        Returns:
            List of OAuth app dicts with 'source' field indicating 'tenant' or 'platform'
        """
        apps = []

        # Get tenant's own apps
        tenant_conditions = [
            OAuthApp.tenant_id == str(tenant_id),
            OAuthApp.is_active == True,  # noqa: E712
        ]
        if provider:
            tenant_conditions.append(OAuthApp.provider == provider.lower())

        for app in await OAuthApp.find(*tenant_conditions).to_list():
            app_dict = app.to_dict()
            app_dict["source"] = "tenant"
            apps.append(app_dict)

        # Get enabled platform apps
        platform_conditions = [
            OAuthApp.is_platform_app == True,  # noqa: E712
            OAuthApp.tenant_id == None,  # noqa: E711
            OAuthApp.is_active == True,  # noqa: E712
        ]
        if provider:
            platform_conditions.append(OAuthApp.provider == provider.lower())

        # Get disabled providers for this tenant
        disabled_providers = await self._get_disabled_providers(tenant_id)

        for app in await OAuthApp.find(*platform_conditions).to_list():
            if app.provider not in disabled_providers:
                app_dict = app.to_dict()
                app_dict["source"] = "platform"
                apps.append(app_dict)

        return apps

    async def list_platform_apps(self, provider: str | None = None) -> list[OAuthApp]:
        """
        List all platform OAuth apps.

        Args:
            provider: Optional filter by provider

        Returns:
            List of platform OAuthApp instances
        """
        conditions = [
            OAuthApp.is_platform_app == True,  # noqa: E712
            OAuthApp.tenant_id == None,  # noqa: E711
            OAuthApp.is_active == True,  # noqa: E712
        ]

        if provider:
            conditions.append(OAuthApp.provider == provider.lower())

        return await OAuthApp.find(*conditions).to_list()

    async def toggle_platform_app(
        self,
        tenant_id: UUID,
        provider: str,
        enabled: bool,
    ) -> bool:
        """
        Enable or disable a platform OAuth app for a specific tenant.

        Args:
            tenant_id: The tenant's UUID
            provider: OAuth provider name
            enabled: True to enable, False to disable

        Returns:
            True if operation succeeded
        """
        provider = provider.lower()
        tenant = await Tenant.get(str(tenant_id))

        if not tenant:
            return False

        disabled_providers = tenant.disabled_platform_oauth_providers or []

        if enabled:
            # Remove from disabled list
            if provider in disabled_providers:
                disabled_providers.remove(provider)
        else:
            # Add to disabled list
            if provider not in disabled_providers:
                disabled_providers.append(provider)

        tenant.disabled_platform_oauth_providers = disabled_providers
        await tenant.save()

        return True

    async def get_platform_app_status(self, tenant_id: UUID) -> dict[str, bool]:
        """
        Get the enabled/disabled status of all platform apps for a tenant.

        Args:
            tenant_id: The tenant's UUID

        Returns:
            Dict mapping provider name to enabled status
        """
        platform_apps = await self.list_platform_apps()
        disabled_providers = await self._get_disabled_providers(tenant_id)

        return {app.provider: app.provider not in disabled_providers for app in platform_apps}

    async def _is_platform_app_enabled(self, tenant_id: UUID, provider: str) -> bool:
        """Check if a platform app is enabled for a tenant."""
        disabled_providers = await self._get_disabled_providers(tenant_id)
        return provider.lower() not in disabled_providers

    async def _get_disabled_providers(self, tenant_id: UUID) -> list[str]:
        """Get list of disabled platform providers for a tenant."""
        tenant = await Tenant.get(str(tenant_id))
        if not tenant or not tenant.disabled_platform_oauth_providers:
            return []
        return [p.lower() for p in tenant.disabled_platform_oauth_providers]

    async def create_platform_app(
        self,
        provider: str,
        app_name: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        scopes: list[str] | None = None,
        description: str | None = None,
        config: dict | None = None,
    ) -> OAuthApp:
        """
        Create a platform-level OAuth app (admin only).

        Args:
            provider: OAuth provider name
            app_name: Display name for the app
            client_id: OAuth client ID
            client_secret: OAuth client secret (will be encrypted by caller)
            redirect_uri: OAuth redirect URI
            scopes: List of OAuth scopes
            description: Optional description
            config: Optional provider-specific config

        Returns:
            Created OAuthApp instance
        """
        from ...config.security import encrypt_value

        app = OAuthApp(
            tenant_id=None,
            provider=provider.lower(),
            app_name=app_name,
            is_platform_app=True,
            auth_method="oauth",
            client_id=client_id,
            client_secret=encrypt_value(client_secret),
            redirect_uri=redirect_uri,
            scopes=scopes or [],
            description=description,
            config=config,
            is_active=True,
            is_default=True,
        )

        await app.insert()

        return app

    async def update_platform_app(
        self,
        app_id: int,
        **kwargs,
    ) -> OAuthApp | None:
        """
        Update a platform OAuth app.

        Args:
            app_id: The app ID
            **kwargs: Fields to update

        Returns:
            Updated OAuthApp or None
        """
        from ...config.security import encrypt_value

        app = await OAuthApp.find_one(
            OAuthApp.id == str(app_id),
            OAuthApp.is_platform_app == True,  # noqa: E712
        )

        if not app:
            return None

        for key, value in kwargs.items():
            if key == "client_secret" and value:
                value = encrypt_value(value)
            if hasattr(app, key):
                setattr(app, key, value)

        await app.save()

        return app

    async def delete_platform_app(self, app_id: int) -> bool:
        """
        Delete a platform OAuth app.

        Args:
            app_id: The app ID

        Returns:
            True if deleted, False if not found
        """
        app = await OAuthApp.find_one(
            OAuthApp.id == str(app_id),
            OAuthApp.is_platform_app == True,  # noqa: E712
        )

        if not app:
            return False

        await app.delete()

        return True
