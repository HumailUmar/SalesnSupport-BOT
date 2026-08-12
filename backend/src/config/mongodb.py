"""MongoDB Atlas configuration.

Target datastore for the unified schema described in UNIFIED_DATABASE_SCHEMA.md
(project root). This runs alongside the existing PostgreSQL config during the
migration — see backend/src/core/mongodb.py for the connection/Beanie setup that
consumes these settings.
"""

from pydantic import Field
from pydantic_settings import BaseSettings

class MongoConfig(BaseSettings):
    """MongoDB Atlas configuration settings."""

    mongodb_uri: str = Field(
        default="",
        validation_alias="MONGODB_URI",
        description=(
            "Full MongoDB Atlas connection string (mongodb+srv://...). "
            "Must be set via environment variable — never hardcode in source."
        ))

    mongodb_database: str = Field(
        default="synkora",
        validation_alias="MONGODB_DATABASE",
        description=(
            "Database name within the Atlas cluster. Shared with the AI Engine "
            "module — both services connect to the same database name."
        ))

    mongodb_min_pool_size: int = Field(
        default=0,
        validation_alias="MONGODB_MIN_POOL_SIZE",
        description="Minimum number of connections in the Motor connection pool.")

    mongodb_max_pool_size: int = Field(
        default=100,
        validation_alias="MONGODB_MAX_POOL_SIZE",
        description="Maximum number of connections in the Motor connection pool.")

    mongodb_server_selection_timeout_ms: int = Field(
        default=10000,
        validation_alias="MONGODB_SERVER_SELECTION_TIMEOUT_MS",
        description="How long to wait when selecting a server before raising a timeout error.")