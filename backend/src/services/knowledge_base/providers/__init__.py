"""Provider abstraction layer for vector databases."""

import logging

from .base_vector_db import BaseVectorDBProvider

logger = logging.getLogger(__name__)

# QdrantProvider pulls in `grpc`'s native `cygrpc` extension, which can be
# blocked outright by an OS-level Application Control policy / antivirus on
# some machines -- that ImportError previously crashed the entire app at
# startup (this package is imported unconditionally from deep in the router
# registration chain), even for deployments that don't use Qdrant at all
# (this app's actual vector store is elsewhere). Degrades to `None` instead,
# matching this codebase's existing "app boots without an optional SDK
# installed if unused" convention (see AI_module's LLM provider lazy-imports).
try:
    from .qdrant_provider import QdrantProvider
except ImportError as e:
    logger.warning(f"QdrantProvider unavailable ({e}); Qdrant vector DB support disabled")
    QdrantProvider = None

from .vector_db_factory import VectorDBProviderFactory

__all__ = [
    "BaseVectorDBProvider",
    "VectorDBProviderFactory",
    "QdrantProvider",
]
