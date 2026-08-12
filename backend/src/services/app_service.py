"""
App service for managing AI applications.

This service handles CRUD operations and business logic for apps.
"""

from datetime import UTC, datetime

from src.core.errors import NotFoundError
from src.models_mongo.app import App, AppStatus


class AppService:
    """Service for managing apps."""

    async def get_paginate_apps(self, tenant_id: str, args: dict):
        """
        Get app list with pagination.

        Args:
            tenant_id: Tenant ID
            args: Request args with page, limit, etc.

        Returns:
            Paginated apps
        """
        import re

        query = App.find(App.tenant_id == str(tenant_id))

        if args.get("mode"):
            query = query.find(App.mode == args["mode"].upper())

        if args.get("name"):
            name = args["name"][:30]
            # SECURITY: escape regex metacharacters to prevent ReDoS / unintended matches
            escaped_name = re.escape(name)
            query = query.find({"name": {"$regex": escaped_name, "$options": "i"}})

        page = args.get("page", 1)
        limit = args.get("limit", 20)
        offset = (page - 1) * limit

        apps = await query.sort(-App.created_at).skip(offset).limit(limit).to_list()

        return apps

    async def create_app(
        self,
        tenant_id: str,
        name: str,
        mode: str = "chat",
        description: str | None = None,
        icon: str | None = None,
        icon_background: str | None = None,
    ) -> App:
        """
        Create a new app.

        Args:
            tenant_id: Tenant ID
            name: App name
            mode: App mode
            description: App description
            icon: App icon
            icon_background: Icon background color

        Returns:
            Created app
        """
        app = App(
            tenant_id=str(tenant_id),
            created_by="",
            name=name,
            mode=mode.upper(),
            description=description or "",
            icon=icon or "🤖",
            icon_background=icon_background or "#6366F1",
            status=AppStatus.ACTIVE,
        )

        await app.insert()

        return app

    async def get_app(self, app_id: str, tenant_id: str) -> App:
        """
        Get app by ID.

        Args:
            app_id: App ID
            tenant_id: Tenant ID for access control

        Returns:
            App instance

        Raises:
            NotFoundError: If app not found
            PermissionDeniedError: If tenant doesn't have access
        """
        app = await App.find_one(App.id == app_id, App.tenant_id == str(tenant_id))

        if not app:
            raise NotFoundError("App not found")

        return app

    async def update_app(self, app: App, args: dict) -> App:
        """
        Update an app.

        Args:
            app: App instance
            args: Update arguments

        Returns:
            Updated app
        """
        if "name" in args:
            app.name = args["name"]
        if "description" in args:
            app.description = args["description"]
        if "icon" in args:
            app.icon = args["icon"]
        if "icon_background" in args:
            app.icon_background = args["icon_background"]

        await app.save()

        return app

    async def delete_app(self, app: App):
        """
        Delete an app (soft delete).

        Args:
            app: App instance
        """
        # Soft delete: mark archived and stamp deleted_at (no AppStatus.DELETED value exists)
        app.status = AppStatus.ARCHIVED
        app.deleted_at = datetime.now(UTC)
        await app.save()
