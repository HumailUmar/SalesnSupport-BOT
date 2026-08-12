"""
Auth module - Re-exports from auth_middleware for backward compatibility.
"""

from .auth_middleware import (
    get_current_account,
    get_current_role,
    get_current_tenant_id,
    get_optional_account,
    require_role)

__all__ = [
    "get_current_account",
    "get_current_tenant_id",
    "get_current_role",
    "get_optional_account",
    "require_role",
]
