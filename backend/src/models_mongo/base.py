"""Base Beanie Document class for the MongoDB migration.

Mirrors src/models/base.py's BaseModel (the SQLAlchemy equivalent), but without
SQLAlchemy-style mixins: Pydantic v2 + Beanie don't compose plain-annotation
mixins into a Document's field set the way SQLAlchemy's declarative mixins do,
so common optional fields (tenant_id, status, deleted_at/deleted_by) are
declared directly on each concrete Document subclass instead of inherited from
a mixin. See UNIFIED_DATABASE_SCHEMA.md's per-collection "Mixins" column for
which fields each collection needs.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from beanie import Document
from pydantic import Field

class MongoBaseDocument(Document):
    """
    Abstract base for all migrated collections.

    Provides:
    - `id` — UUID string primary key (mapped to Mongo's `_id`), matching the
      UUID values already used as primary keys in both source SQL schemas so
      no foreign-key remapping is needed for the ~127 tables that already use
      UUID PKs.
    - `created_at` / `updated_at` timestamps (UTC, timezone-aware).
    - `to_dict()` / `update_from_dict()` helpers matching the SQLAlchemy
      BaseModel's API so calling code changes shape as little as possible.
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        use_state_management = True

    async def save(self, *args: Any, **kwargs: Any) -> Any:
        """Save the document, auto-touching updated_at (mirrors SQLAlchemy's onupdate=now())."""
        self.updated_at = datetime.now(UTC)
        return await super().save(*args, **kwargs)

    def to_dict(self, exclude: set[str] | None = None) -> dict[str, Any]:
        """
        Convert document to a plain dict, JSON-safe (datetimes as ISO strings).

        Args:
            exclude: Field names to exclude from output.
        """
        data = self.model_dump(mode="json", by_alias=False)
        for key in exclude or set():
            data.pop(key, None)
        return data

    # SECURITY: fields that should never be mass-assigned from untrusted input.
    # Mirrors src/models/base.py's BaseModel._PROTECTED_FIELDS.
    _PROTECTED_FIELDS: set[str] = {
        "id",
        "created_at",
        "updated_at",
        "tenant_id",
        "password_hash",
        "password_encrypted",
        "api_key",
        "secret",
        "token",
        "status",
        "deleted_at",
        "is_admin",
        "is_platform_admin",
        "role",
        "permissions",
        "two_factor_secret",
        "reset_token",
        "verification_token",
    }

    def update_from_dict(self, data: dict[str, Any], exclude: set[str] | None = None) -> None:
        """
        Update document fields from a dict, refusing to mass-assign protected fields.

        Args:
            data: Field values to apply.
            exclude: Additional field names to protect, merged with the default set.
        """
        protected = self._PROTECTED_FIELDS.copy()
        if exclude:
            protected.update(exclude)
        for key, value in data.items():
            if key not in protected and hasattr(self, key):
                setattr(self, key, value)

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__}(id={self.id})>"
