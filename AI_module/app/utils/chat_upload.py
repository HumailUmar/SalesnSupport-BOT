"""Chat/widget file-attachment upload glue on top of StorageService."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, UploadFile, status

from app.core.config import settings


# One folder under the upload root for every file a user sends us. It used to
# be "chat" here and "documents" in `document_store_service`, which meant the
# widget's §4.5 upload path wrote the SAME bytes twice -- once as the message
# attachment and once as the `Document` original -- under two different UUIDs,
# leaving an orphan in `chat/` that nothing referenced.
UPLOAD_PREFIX = "documents"


async def save_chat_attachment(
    file: UploadFile, *, prefix: str = UPLOAD_PREFIX
) -> dict[str, Any]:
    """Store an uploaded file once and describe where it went.

    The returned dict is both the message-attachment record AND the storage
    location a `Document` row points at -- see
    `document_intake_service.process_upload`'s `storage` argument, which takes
    this straight through instead of saving a second copy.
    """
    from app.services.storage_service import storage_service

    content = await file.read()

    max_bytes = max(1, int(settings.max_upload_size_mb or 0)) * 1024 * 1024
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds max upload size of {settings.max_upload_size_mb}MB",
        )

    filename = file.filename or "upload.dat"
    stored = storage_service.save_bytes(
        content,
        filename=filename,
        content_type=file.content_type,
        prefix=prefix,
    )

    return {
        "key": stored.key,
        "url": stored.url,
        "name": filename,
        "mime": file.content_type or "application/octet-stream",
        "size": len(content),
    }


def attachment_prompt_text(content: str, extra_data: dict | None) -> str:
    """Fold attachment metadata into the text sent to providers without vision input."""
    text = (content or "").strip()
    if not isinstance(extra_data, dict):
        return text

    attachments = extra_data.get("attachments")
    if not isinstance(attachments, list) or not attachments:
        return text

    lines = [text] if text else []
    for item in attachments:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "attachment").strip()
        url = str(item.get("url") or "").strip()
        mime = str(item.get("mime") or "").strip().lower()
        if mime.startswith("image/"):
            kind = "图片"
        elif mime.startswith("video/"):
            kind = "视频"
        else:
            kind = "文件"
        descriptor = f"[{kind}] {name}"
        if url:
            descriptor += f" ({url})"
        lines.append(descriptor)

    return "\n".join(lines).strip()
