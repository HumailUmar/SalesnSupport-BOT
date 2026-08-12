"""Upload file model for managing file uploads."""

from enum import StrEnum
from typing import Any

from src.models_mongo.base import MongoBaseDocument

class FileType(StrEnum):
    """File type enumeration."""

    IMAGE = "IMAGE"
    DOCUMENT = "DOCUMENT"
    AUDIO = "AUDIO"
    VIDEO = "VIDEO"
    OTHER = "OTHER"

class FileSource(StrEnum):
    """File source enumeration."""

    UPLOAD = "UPLOAD"
    URL = "URL"
    GENERATED = "GENERATED"

class UploadFile(MongoBaseDocument):
    """Metadata about uploaded files (local/S3/Azure storage, image/document/audio/video type classification)."""

    tenant_id: str
    created_by: str | None = None
    name: str
    key: str
    size: int
    extension: str
    mime_type: str
    file_type: FileType = FileType.OTHER
    source: FileSource = FileSource.UPLOAD
    storage_type: str = "local"
    hash: str | None = None
    metadata_: str | None = None

    class Settings:
        name = "upload_files"

    @property
    def url(self) -> str:
        """Get file URL (to be implemented based on storage type)."""
        return f"/files/{self.id}"

    @property
    def size_mb(self) -> float:
        """Get file size in MB."""
        return self.size / (1024 * 1024)

    def is_image(self) -> bool:
        """Check if file is an image."""
        return self.file_type == FileType.IMAGE

    def is_document(self) -> bool:
        """Check if file is a document."""
        return self.file_type == FileType.DOCUMENT

    def to_dict(self, exclude: set[str] | None = None) -> dict[str, Any]:
        """Convert to dictionary, exposing metadata_ as metadata for API compatibility."""
        data = super().to_dict(exclude=exclude)
        if "metadata_" in data:
            data["metadata"] = data.pop("metadata_")
        return data
