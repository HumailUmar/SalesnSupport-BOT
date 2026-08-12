"""AgentCompute Document model — isolated compute target (local, remote SSH, platform-managed) assigned to an agent."""

from datetime import datetime
from enum import Enum

from beanie import Indexed

from src.models_mongo.base import MongoBaseDocument

class ComputeType(str, Enum):
    """Type of compute target assigned to an agent."""

    LOCAL = "local"
    REMOTE_SERVER = "remote_server"
    PLATFORM_MANAGED = "platform_managed"

class ComputeStatus(str, Enum):
    """Operational status of the compute assignment."""

    ACTIVE = "active"
    INACTIVE = "inactive"
    ERROR = "error"

class AgentCompute(MongoBaseDocument):
    """Assigns an isolated compute target (local, remote SSH server, or platform-managed) to an agent."""

    tenant_id: Indexed(str)
    agent_id: Indexed(str, unique=True)
    compute_type: ComputeType = ComputeType.LOCAL
    status: ComputeStatus = ComputeStatus.ACTIVE
    remote_host: str | None = None
    remote_port: int | None = 22
    remote_user: str | None = "root"
    remote_auth_type: str | None = "key"
    remote_credentials_encrypted: str | None = None
    remote_base_path: str | None = "/tmp/agent_workspace"
    timeout_seconds: int = 300
    max_output_chars: int = 8000
    allowed_commands_override: list[str] | None = None
    last_connected_at: datetime | None = None
    error_message: str | None = None

    class Settings:
        name = "agent_computes"

    def set_credentials(self, credentials: str) -> None:
        """Encrypt and store the SSH private key or password."""
        from src.services.agents.security import encrypt_value

        self.remote_credentials_encrypted = encrypt_value(credentials)

    def get_credentials(self) -> str | None:
        """Decrypt and return credentials; None if unset."""
        if not self.remote_credentials_encrypted:
            return None
        from src.services.agents.security import decrypt_value

        return decrypt_value(self.remote_credentials_encrypted)
