"""Database connection model for universal data analysis tools."""

import json as _json
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import Field

from src.models_mongo.base import MongoBaseDocument

# Keys whose values must be encrypted at rest and never returned to clients.
_SENSITIVE_CONN_PARAM_KEYS: frozenset[str] = frozenset(
    {"service_account_json", "private_key", "private_key_id", "s3_secret_access_key"}
)

class DatabaseConnectionType(str, Enum):
    """Supported database types (extensible)."""

    POSTGRESQL = "POSTGRESQL"
    ELASTICSEARCH = "ELASTICSEARCH"
    MYSQL = "MYSQL"
    MONGODB = "MONGODB"
    SQLITE = "SQLITE"
    BIGQUERY = "BIGQUERY"
    SUPABASE = "SUPABASE"
    SNOWFLAKE = "SNOWFLAKE"
    SQLSERVER = "SQLSERVER"
    CLICKHOUSE = "CLICKHOUSE"
    DUCKDB = "DUCKDB"
    DATADOG = "DATADOG"
    DATABRICKS = "DATABRICKS"
    DOCKER = "DOCKER"

class DatabaseConnection(MongoBaseDocument):
    """Universal database connections that ANY agent can use."""

    tenant_id: str
    name: str
    description: str | None = None
    database_type: str
    host: str | None = None
    port: int | None = None
    database_name: str | None = None
    username: str | None = None
    password_encrypted: str | None = None
    database_path: str | None = None

    # Additional connection parameters (SSL, timeouts, etc.).
    # Sensitive values are stored as "enc:<fernet_token>" strings inside this dict.
    # Always access via the `connection_params` property — never read this directly.
    connection_params_enc: dict[str, Any] | None = None

    status: str = "active"
    last_tested_at: datetime | None = None
    test_result: str | None = None
    deleted_at: datetime | None = None

    # Many-to-many with agents, collapsed from the `database_connection_agents`
    # junction table into an embedded array of agent IDs.
    agent_ids: list[str] = Field(default_factory=list)

    class Settings:
        name = "database_connections"

    @property
    def connection_params(self) -> dict[str, Any]:
        """Return decrypted connection params. Backwards-compatible with unencrypted rows."""
        raw = self.connection_params_enc or {}
        result: dict[str, Any] = {}
        for k, v in raw.items():
            if k in _SENSITIVE_CONN_PARAM_KEYS and isinstance(v, str) and v.startswith("enc:"):
                try:
                    from src.services.agents.security import decrypt_value  # noqa: PLC0415

                    decrypted = decrypt_value(v[4:])
                    try:
                        result[k] = _json.loads(decrypted)
                    except (_json.JSONDecodeError, TypeError):
                        result[k] = decrypted
                except Exception as exc:
                    raise RuntimeError("Credential decryption failed — check ENCRYPTION_KEY configuration") from exc
            else:
                result[k] = v
        return result

    @connection_params.setter
    def connection_params(self, value: dict[str, Any] | None) -> None:
        """Encrypt sensitive keys and store them on the document."""
        if not value:
            self.connection_params_enc = {}
            return
        encrypted: dict[str, Any] = {}
        for k, v in value.items():
            if k in _SENSITIVE_CONN_PARAM_KEYS and v is not None and v != "":
                from src.services.agents.security import encrypt_value  # noqa: PLC0415

                raw_str = _json.dumps(v) if isinstance(v, (dict, list)) else str(v)
                encrypted[k] = f"enc:{encrypt_value(raw_str)}"
            else:
                encrypted[k] = v
        self.connection_params_enc = encrypted

    def get_safe_connection_params(self) -> dict[str, Any]:
        """Return connection_params safe for API responses — sensitive keys omitted."""
        return {k: v for k, v in (self.connection_params_enc or {}).items() if k not in _SENSITIVE_CONN_PARAM_KEYS}

    def set_password(self, password: str) -> None:
        """Encrypt and set the password."""
        from src.services.agents.security import encrypt_value

        self.password_encrypted = encrypt_value(password)

    def get_password(self) -> str:
        """Decrypt and return the password."""
        from src.services.agents.security import decrypt_value

        return decrypt_value(self.password_encrypted)
