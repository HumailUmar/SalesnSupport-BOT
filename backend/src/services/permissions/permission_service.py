"""Permission management service."""

import logging
from uuid import UUID

from beanie.operators import Or

from src.models_mongo.permission import Permission
from src.models_mongo.role_permission import RolePermission
from src.models_mongo.tenant import TenantAccountJoin

logger = logging.getLogger(__name__)

class PermissionService:
    """Service for managing permissions and role-based access control."""

    async def check_permission(self, account_id: UUID, tenant_id: UUID, resource: str, action: str) -> bool:
        """Check if a user has permission to perform an action on a resource.

        Args:
            account_id: User account ID
            tenant_id: Tenant ID
            resource: Resource name (e.g., "agents", "team")
            action: Action name (e.g., "create", "read", "update", "delete")

        Returns:
            True if user has permission, False otherwise
        """
        permission_name = f"{resource}.{action}"
        logger.info(
            f"[PermissionService.check_permission] Checking {permission_name} for account_id={account_id}, tenant_id={tenant_id}"
        )

        membership = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == str(account_id)
        )

        if not membership:
            logger.warning("[PermissionService.check_permission] No membership found")
            return False

        logger.info(f"[PermissionService.check_permission] Membership found: role_id={membership.role_id}")

        # Check custom permissions first (user-specific overrides)
        if isinstance(membership.custom_permissions, dict) and permission_name in membership.custom_permissions:
            granted = bool(membership.custom_permissions[permission_name])
            logger.info(f"[PermissionService.check_permission] Custom permission found: {granted}")
            return granted

        # Check role-based permissions - includes NULL tenant_id for system roles
        if not membership.role_id:
            logger.warning("[PermissionService.check_permission] No role_id found, returning False")
            return False

        permission = await Permission.find_one(Permission.name == permission_name)
        if not permission:
            logger.warning(f"[PermissionService.check_permission] Unknown permission: {permission_name}")
            return False

        role_permission = await RolePermission.find_one(
            RolePermission.role_id == membership.role_id,
            RolePermission.permission_id == str(permission.id),
            Or(RolePermission.tenant_id == str(tenant_id), RolePermission.tenant_id == None),  # noqa: E711
        )

        has_perm = role_permission is not None
        logger.info(f"[PermissionService.check_permission] Role-based permission check result: {has_perm}")
        return has_perm

    async def get_user_permissions(self, account_id: UUID, tenant_id: UUID) -> list[str]:
        """Get all permissions for a user in a tenant.

        Args:
            account_id: User account ID
            tenant_id: Tenant ID

        Returns:
            List of permission names (e.g., ["agents.create", "agents.read"])
        """
        logger.info(f"[PermissionService] Getting permissions for account_id={account_id}, tenant_id={tenant_id}")

        membership = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == str(account_id)
        )

        if not membership:
            logger.warning(
                f"[PermissionService] No membership found for account_id={account_id}, tenant_id={tenant_id}"
            )
            return []

        logger.info(f"[PermissionService] Membership found: role_id={membership.role_id}, role={membership.role}")

        permissions: list[str] = []
        if membership.role_id:
            logger.info(f"[PermissionService] Querying permissions for role_id={membership.role_id}")
            role_permissions = await RolePermission.find(
                RolePermission.role_id == membership.role_id,
                Or(RolePermission.tenant_id == str(tenant_id), RolePermission.tenant_id == None),  # noqa: E711
            ).to_list()
            permission_ids = [rp.permission_id for rp in role_permissions]
            if permission_ids:
                perm_docs = await Permission.find(Permission.id.in_(permission_ids)).to_list()
                permissions = [p.name for p in perm_docs]
            logger.info(f"[PermissionService] Found {len(permissions)} permissions from role_permissions")
        else:
            logger.warning("[PermissionService] membership.role_id is None")

        # Apply custom permission overrides
        if isinstance(membership.custom_permissions, dict):
            logger.info(f"[PermissionService] Applying custom permissions: {membership.custom_permissions}")
            for perm, granted in membership.custom_permissions.items():
                if granted and perm not in permissions:
                    permissions.append(perm)
                elif not granted and perm in permissions:
                    permissions.remove(perm)

        logger.info(f"[PermissionService] Returning {len(permissions)} total permissions: {permissions}")
        return permissions

    async def grant_permission(self, account_id: UUID, tenant_id: UUID, permission_name: str) -> bool:
        """Grant a custom permission to a user.

        Args:
            account_id: User account ID
            tenant_id: Tenant ID
            permission_name: Permission name (e.g., "agents.create")

        Returns:
            True if permission was granted, False otherwise
        """
        membership = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == str(account_id)
        )

        if not membership:
            return False

        custom_perms = membership.custom_permissions if isinstance(membership.custom_permissions, dict) else {}
        custom_perms[permission_name] = True
        membership.custom_permissions = custom_perms
        await membership.save()

        return True

    async def revoke_permission(self, account_id: UUID, tenant_id: UUID, permission_name: str) -> bool:
        """Revoke a custom permission from a user.

        Args:
            account_id: User account ID
            tenant_id: Tenant ID
            permission_name: Permission name (e.g., "agents.create")

        Returns:
            True if permission was revoked, False otherwise
        """
        membership = await TenantAccountJoin.find_one(
            TenantAccountJoin.tenant_id == str(tenant_id), TenantAccountJoin.account_id == str(account_id)
        )

        if not membership:
            return False

        custom_perms = membership.custom_permissions if isinstance(membership.custom_permissions, dict) else {}
        custom_perms[permission_name] = False
        membership.custom_permissions = custom_perms
        await membership.save()

        return True

    async def get_role_permissions(self, tenant_id: UUID, role_id: UUID) -> list[str]:
        """Get all permissions for a role in a tenant.

        Args:
            tenant_id: Tenant ID
            role_id: Role ID

        Returns:
            List of permission names
        """
        role_permissions = await RolePermission.find(
            RolePermission.tenant_id == str(tenant_id), RolePermission.role_id == str(role_id)
        ).to_list()
        permission_ids = [rp.permission_id for rp in role_permissions]
        if not permission_ids:
            return []
        perm_docs = await Permission.find(Permission.id.in_(permission_ids)).to_list()
        return [p.name for p in perm_docs]

    async def create_permission(
        self, name: str, description: str | None = None, is_platform_permission: bool = False
    ) -> Permission:
        """Create a new permission.

        Args:
            name: Permission name (format: resource.action)
            description: Permission description
            is_platform_permission: Whether this is a platform-wide permission

        Returns:
            Created permission
        """
        permission = Permission(
            name=name,
            resource=name.split(".")[0],
            action=name.split(".")[1] if "." in name else "",
            description=description,
            is_system=is_platform_permission,
        )
        await permission.insert()
        return permission

    async def assign_permission_to_role(self, tenant_id: UUID, role_id: UUID, permission_id: UUID) -> RolePermission:
        """Assign a permission to a role in a tenant.

        Args:
            tenant_id: Tenant ID
            role_id: Role ID
            permission_id: Permission ID

        Returns:
            Created role permission mapping
        """
        role_permission = RolePermission(
            tenant_id=str(tenant_id), role_id=str(role_id), permission_id=str(permission_id)
        )
        await role_permission.insert()
        return role_permission

    async def remove_permission_from_role(self, tenant_id: UUID, role_id: UUID, permission_id: UUID) -> bool:
        """Remove a permission from a role in a tenant.

        Args:
            tenant_id: Tenant ID
            role_id: Role ID
            permission_id: Permission ID

        Returns:
            True if permission was removed, False otherwise
        """
        role_permission = await RolePermission.find_one(
            RolePermission.tenant_id == str(tenant_id),
            RolePermission.role_id == str(role_id),
            RolePermission.permission_id == str(permission_id),
        )

        if not role_permission:
            return False

        await role_permission.delete()
        return True

    async def get_all_permissions(self, is_platform_permission: bool | None = None) -> list[Permission]:
        """Get all permissions.

        Args:
            is_platform_permission: Filter by system permission flag (is_system field)

        Returns:
            List of permissions
        """
        if is_platform_permission is not None:
            return await Permission.find(Permission.is_system == is_platform_permission).to_list()
        return await Permission.find_all().to_list()
