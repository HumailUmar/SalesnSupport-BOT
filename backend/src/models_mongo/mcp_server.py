"""Model Context Protocol server configuration extending agent capabilities. Sensitive fields Fernet-encrypted at rest."""

import json as _json
from typing import Any

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class MCPServer(MongoBaseDocument):
    """
    MCP server configuration.

    Sensitive fields (auth_config, env_vars, headers) are encrypted at rest using
    Fernet symmetric encryption via encrypt_value/decrypt_value. The backing fields
    store "enc:<fernet_token>" strings; property getters/setters handle transparent
    encryption and decryption. Unencrypted legacy values (plain JSON text) are read
    correctly for backwards compatibility and re-encrypted on next write.

    Note: stored fields use an `_enc` suffix rather than a leading underscore —
    Pydantic v2 treats leading-underscore attributes as private (excluded from
    serialization/persistence), so Beanie would never save them.
    """

    tenant_id: str
    status: str = "ACTIVE"
    name: Indexed(str)  # type: ignore[valid-type]
    url: str | None = None
    description: str | None = None
    transport_type: str = "http"
    command: str | None = None
    args: list[Any] | None = None
    env_vars_enc: str | None = None
    server_type: str = "http"
    auth_type: str = "none"
    auth_config_enc: str | None = None
    headers_enc: str | None = None
    capabilities: dict[str, Any] | None = None
    server_metadata: dict[str, Any] | None = None

    class Settings:
        name = "mcp_servers"

    @property
    def auth_config(self) -> dict | None:
        """Return decrypted auth config. Backwards-compatible with unencrypted values."""
        raw = self.auth_config_enc
        if not raw:
            return None
        if raw.startswith("enc:"):
            from src.services.agents.security import decrypt_value  # noqa: PLC0415

            return _json.loads(decrypt_value(raw[4:]))
        return _json.loads(raw)

    @auth_config.setter
    def auth_config(self, value: dict | None) -> None:
        if value is None:
            self.auth_config_enc = None
            return
        from src.services.agents.security import encrypt_value  # noqa: PLC0415

        self.auth_config_enc = f"enc:{encrypt_value(_json.dumps(value))}"

    @property
    def env_vars(self) -> dict | None:
        """Return decrypted env vars. Backwards-compatible with unencrypted values."""
        raw = self.env_vars_enc
        if not raw:
            return None
        if raw.startswith("enc:"):
            from src.services.agents.security import decrypt_value  # noqa: PLC0415

            return _json.loads(decrypt_value(raw[4:]))
        return _json.loads(raw)

    @env_vars.setter
    def env_vars(self, value: dict | None) -> None:
        if value is None:
            self.env_vars_enc = None
            return
        from src.services.agents.security import encrypt_value  # noqa: PLC0415

        self.env_vars_enc = f"enc:{encrypt_value(_json.dumps(value))}"

    @property
    def headers(self) -> dict | None:
        """Return decrypted headers. Backwards-compatible with unencrypted values."""
        raw = self.headers_enc
        if not raw:
            return None
        if raw.startswith("enc:"):
            from src.services.agents.security import decrypt_value  # noqa: PLC0415

            return _json.loads(decrypt_value(raw[4:]))
        return _json.loads(raw)

    @headers.setter
    def headers(self, value: dict | None) -> None:
        if value is None:
            self.headers_enc = None
            return
        from src.services.agents.security import encrypt_value  # noqa: PLC0415

        self.headers_enc = f"enc:{encrypt_value(_json.dumps(value))}"

    def to_dict(self, exclude: set[str] | None = None) -> dict:
        """Convert to dictionary, excluding sensitive auth data by default."""
        exclude = exclude or set()
        for field in ("auth_config", "env_vars", "headers"):
            exclude.add(field)
        return super().to_dict(exclude=exclude)

    def to_dict_with_auth(self) -> dict:
        """Convert to dictionary including decrypted authentication config. Use with caution."""
        data = super().to_dict(exclude=set())
        data["auth_config"] = self.auth_config
        data["env_vars"] = self.env_vars
        data["headers"] = self.headers
        return data
