"""Knowledge Base API endpoints."""

import logging
from uuid import UUID

import magic
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from src.middleware.auth_middleware import get_current_tenant_id
from src.models_mongo.data_source import DataSource, DataSourceStatus, DataSourceType
from src.models_mongo.document import Document, DocumentStatus
from src.models_mongo.document_chunk import DocumentChunk
from src.models_mongo.knowledge_base import (
    ChunkingStrategy,
    EmbeddingProvider,
    KnowledgeBase,
    KnowledgeBaseStatus,
    VectorDBProvider,
)
from src.services.knowledge_base import RAGService
from src.services.knowledge_base.embedding_service import EmbeddingService
from src.services.security.file_security import FileSecurityService, ScannerUnavailableError
from src.services.storage.s3_storage import S3StorageService
from src.tasks.kb_tasks import crawl_and_process_kb, process_kb_documents

# SECURITY: Global file security service instance for KB document uploads
_kb_file_security = FileSecurityService()

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/knowledge-bases", tags=["knowledge-bases"])


# Request/Response Models
class CreateKnowledgeBaseRequest(BaseModel):
    """Request model for creating a knowledge base."""

    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    embedding_provider: str = Field(default="SENTENCE_TRANSFORMERS")
    embedding_model: str = Field(default="all-MiniLM-L6-v2")
    embedding_config: dict = Field(default_factory=dict)
    vector_db_provider: str = Field(default="QDRANT")
    vector_db_config: dict = Field(default_factory=dict)
    chunking_strategy: str = Field(default="SEMANTIC")
    chunk_size: int = Field(default=1500, ge=100, le=10000)
    chunk_overlap: int = Field(default=150, ge=0, le=1000)
    min_chunk_size: int = Field(default=500, ge=100, le=5000)
    max_chunk_size: int = Field(default=3000, ge=1000, le=10000)
    chunking_config: dict = Field(default_factory=dict)


class UpdateKnowledgeBaseRequest(BaseModel):
    """Request model for updating a knowledge base."""

    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_config: dict | None = None
    vector_db_provider: str | None = None
    vector_db_config: dict | None = None
    chunking_strategy: str | None = None
    chunk_size: int | None = Field(None, ge=100, le=10000)
    chunk_overlap: int | None = Field(None, ge=0, le=1000)
    min_chunk_size: int | None = Field(None, ge=100, le=5000)
    max_chunk_size: int | None = Field(None, ge=1000, le=10000)
    chunking_config: dict | None = None


class KnowledgeBaseResponse(BaseModel):
    """Response model for knowledge base."""

    id: str
    name: str
    description: str | None
    tenant_id: str
    embedding_provider: str
    embedding_model: str
    embedding_config: dict
    vector_db_provider: str
    vector_db_config: dict
    chunking_strategy: str
    chunk_size: int
    chunk_overlap: int
    min_chunk_size: int
    max_chunk_size: int
    chunking_config: dict
    document_count: int
    total_chunks: int
    is_active: bool
    created_at: str
    updated_at: str

    model_config = ConfigDict(from_attributes=True)


class KnowledgeBaseStatsResponse(BaseModel):
    """Response model for knowledge base statistics."""

    id: str
    name: str
    document_count: int
    total_chunks: int
    data_sources: list[dict]
    last_sync: str | None
    storage_size_mb: float | None


class SearchRequest(BaseModel):
    """Request model for searching knowledge base."""

    query: str = Field(..., min_length=1)
    limit: int = Field(default=5, ge=1, le=50)
    min_score: float = Field(default=0.7, ge=0.0, le=1.0)


class SearchResult(BaseModel):
    """Search result model."""

    document_id: str
    chunk_id: str
    text: str
    score: float
    metadata: dict


# Endpoints
@router.post("", response_model=KnowledgeBaseResponse, status_code=201)
async def create_knowledge_base(
    request: CreateKnowledgeBaseRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Create a new knowledge base."""
    try:
        # Convert string values to enums
        try:
            embedding_provider_enum = EmbeddingProvider(request.embedding_provider)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid embedding provider: {request.embedding_provider}")

        try:
            vector_db_provider_enum = VectorDBProvider(request.vector_db_provider)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid vector DB provider: {request.vector_db_provider}")

        try:
            chunking_strategy_enum = ChunkingStrategy(request.chunking_strategy)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid chunking strategy: {request.chunking_strategy}")

        kb = KnowledgeBase(
            name=request.name,
            description=request.description,
            tenant_id=str(tenant_id),
            embedding_provider=embedding_provider_enum,
            embedding_model=request.embedding_model,
            vector_db_provider=vector_db_provider_enum,
            chunking_strategy=chunking_strategy_enum,
            chunk_size=request.chunk_size,
            chunk_overlap=request.chunk_overlap,
            min_chunk_size=request.min_chunk_size,
            max_chunk_size=request.max_chunk_size,
            chunking_config=request.chunking_config,
            status=KnowledgeBaseStatus.ACTIVE,
        )

        # Set configs with encryption
        kb.set_embedding_config_encrypted(request.embedding_config)
        kb.set_vector_db_config_encrypted(request.vector_db_config)

        await kb.insert()

        logger.info(f"Created knowledge base: {kb.name} (ID: {kb.id})")

        return KnowledgeBaseResponse(
            id=str(kb.id),
            name=kb.name,
            description=kb.description,
            tenant_id=str(kb.tenant_id),
            embedding_provider=kb.embedding_provider,
            embedding_model=kb.embedding_model,
            embedding_config=kb.get_embedding_config_decrypted(),
            vector_db_provider=kb.vector_db_provider,
            vector_db_config=kb.get_vector_db_config_decrypted(),
            chunking_strategy=kb.chunking_strategy,
            chunk_size=kb.chunk_size,
            chunk_overlap=kb.chunk_overlap,
            min_chunk_size=kb.min_chunk_size,
            max_chunk_size=kb.max_chunk_size,
            chunking_config=kb.chunking_config or {},
            document_count=kb.total_documents,
            total_chunks=kb.total_chunks,
            is_active=(kb.status == KnowledgeBaseStatus.ACTIVE),
            created_at=kb.created_at.isoformat(),
            updated_at=kb.updated_at.isoformat(),
        )

    except HTTPException:
        raise
    except Exception as e:
        import traceback

        logger.error(f"Error creating knowledge base: {e}")
        logger.error(f"Traceback: {traceback.format_exc()}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("", response_model=list[KnowledgeBaseResponse])
async def list_knowledge_bases(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=100),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """List all knowledge bases."""
    try:
        kbs = await KnowledgeBase.find(KnowledgeBase.tenant_id == str(tenant_id)).skip(skip).limit(limit).to_list()

        return [
            KnowledgeBaseResponse(
                id=str(kb.id),
                name=kb.name,
                description=kb.description,
                tenant_id=str(kb.tenant_id),
                embedding_provider=kb.embedding_provider,
                embedding_model=kb.embedding_model,
                embedding_config=kb.get_embedding_config_decrypted(),
                vector_db_provider=kb.vector_db_provider,
                vector_db_config=kb.get_vector_db_config_decrypted(),
                chunking_strategy=kb.chunking_strategy,
                chunk_size=kb.chunk_size,
                chunk_overlap=kb.chunk_overlap,
                min_chunk_size=kb.min_chunk_size,
                max_chunk_size=kb.max_chunk_size,
                chunking_config=kb.chunking_config or {},
                document_count=kb.total_documents,
                total_chunks=kb.total_chunks,
                is_active=(kb.status == KnowledgeBaseStatus.ACTIVE),
                created_at=kb.created_at.isoformat(),
                updated_at=kb.updated_at.isoformat(),
            )
            for kb in kbs
        ]

    except Exception as e:
        logger.error(f"Error listing knowledge bases: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{kb_id}", response_model=KnowledgeBaseResponse)
async def get_knowledge_base(
    kb_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Get a specific knowledge base.

    SECURITY: Requires authentication and verifies KB belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        return KnowledgeBaseResponse(
            id=str(kb.id),
            name=kb.name,
            description=kb.description,
            tenant_id=str(kb.tenant_id),
            embedding_provider=kb.embedding_provider,
            embedding_model=kb.embedding_model,
            embedding_config=kb.get_embedding_config_decrypted(),
            vector_db_provider=kb.vector_db_provider,
            vector_db_config=kb.get_vector_db_config_decrypted(),
            chunking_strategy=kb.chunking_strategy,
            chunk_size=kb.chunk_size,
            chunk_overlap=kb.chunk_overlap,
            min_chunk_size=kb.min_chunk_size,
            max_chunk_size=kb.max_chunk_size,
            chunking_config=kb.chunking_config or {},
            document_count=kb.total_documents,
            total_chunks=kb.total_chunks,
            is_active=(kb.status == KnowledgeBaseStatus.ACTIVE),
            created_at=kb.created_at.isoformat(),
            updated_at=kb.updated_at.isoformat(),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting knowledge base: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{kb_id}", response_model=KnowledgeBaseResponse)
async def update_knowledge_base(
    kb_id: str,
    request: UpdateKnowledgeBaseRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Update a knowledge base.

    SECURITY: Requires authentication and verifies KB belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Update fields
        if request.name is not None:
            kb.name = request.name
        if request.description is not None:
            kb.description = request.description
        if request.embedding_provider is not None:
            kb.embedding_provider = request.embedding_provider
        if request.embedding_model is not None:
            kb.embedding_model = request.embedding_model
        if request.embedding_config is not None:
            kb.set_embedding_config_encrypted(request.embedding_config)
        if request.vector_db_provider is not None:
            kb.vector_db_provider = request.vector_db_provider
        if request.vector_db_config is not None:
            kb.set_vector_db_config_encrypted(request.vector_db_config)
        if request.chunking_strategy is not None:
            kb.chunking_strategy = request.chunking_strategy
        if request.chunk_size is not None:
            kb.chunk_size = request.chunk_size
        if request.chunk_overlap is not None:
            kb.chunk_overlap = request.chunk_overlap
        if request.min_chunk_size is not None:
            kb.min_chunk_size = request.min_chunk_size
        if request.max_chunk_size is not None:
            kb.max_chunk_size = request.max_chunk_size
        if request.chunking_config is not None:
            kb.chunking_config = request.chunking_config

        await kb.save()

        logger.info(f"Updated knowledge base: {kb.name} (ID: {kb.id})")

        return KnowledgeBaseResponse(
            id=str(kb.id),
            name=kb.name,
            description=kb.description,
            tenant_id=str(kb.tenant_id),
            embedding_provider=kb.embedding_provider,
            embedding_model=kb.embedding_model,
            embedding_config=kb.get_embedding_config_decrypted(),
            vector_db_provider=kb.vector_db_provider,
            vector_db_config=kb.get_vector_db_config_decrypted(),
            chunking_strategy=kb.chunking_strategy,
            chunk_size=kb.chunk_size,
            chunk_overlap=kb.chunk_overlap,
            min_chunk_size=kb.min_chunk_size,
            max_chunk_size=kb.max_chunk_size,
            chunking_config=kb.chunking_config or {},
            document_count=kb.total_documents,
            total_chunks=kb.total_chunks,
            is_active=(kb.status == KnowledgeBaseStatus.ACTIVE),
            created_at=kb.created_at.isoformat(),
            updated_at=kb.updated_at.isoformat(),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating knowledge base: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{kb_id}", status_code=204)
async def delete_knowledge_base(
    kb_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Delete a knowledge base.

    SECURITY: Requires authentication and verifies KB belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Delete associated documents
        await Document.find(Document.knowledge_base_id == kb_id).delete()

        # Delete knowledge base
        await kb.delete()

        logger.info(f"Deleted knowledge base: {kb.name} (ID: {kb.id})")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting knowledge base: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{kb_id}/stats", response_model=KnowledgeBaseStatsResponse)
async def get_knowledge_base_stats(
    kb_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Get statistics for a knowledge base.

    SECURITY: Requires authentication and verifies KB belongs to tenant.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Get data sources (limit to prevent loading thousands of rows)
        data_sources = await DataSource.find(DataSource.knowledge_base_id == kb_id).limit(500).to_list()

        data_source_info = [
            {
                "id": str(ds.id),
                "name": ds.name,
                "type": ds.type.value,
                "is_connected": ds.status == DataSourceStatus.ACTIVE,
                "last_sync": ds.last_sync_at.isoformat() if ds.last_sync_at else None,
            }
            for ds in data_sources
        ]

        # Get last sync time
        last_sync = None
        if data_sources:
            sync_times = [ds.last_sync_at for ds in data_sources if ds.last_sync_at]
            if sync_times:
                last_sync = max(sync_times).isoformat()

        return KnowledgeBaseStatsResponse(
            id=str(kb.id),
            name=kb.name,
            document_count=kb.total_documents,
            total_chunks=kb.total_chunks,
            data_sources=data_source_info,
            last_sync=last_sync,
            storage_size_mb=None,  # Vector DB storage tracking not implemented
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting knowledge base stats: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{kb_id}/search", response_model=list[SearchResult])
async def search_knowledge_base(
    kb_id: str,
    request: SearchRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Search a knowledge base.

    SECURITY: Requires authentication and verifies KB belongs to tenant.

    NOTE: `RAGService.search_knowledge_base()` does not exist anywhere in the
    codebase (only `retrieve_context()`, which is agent-scoped, not KB-scoped) —
    this endpoint has been non-functional (AttributeError) since before this
    migration. Preserved as-is; the (pre-existing) failure mode is unchanged.
    """
    try:
        # SECURITY: Filter by tenant_id to prevent IDOR attacks
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Initialize services
        embedding_service = EmbeddingService()
        rag_service = RAGService(embedding_service.client)

        # Search
        results = await rag_service.search_knowledge_base(
            knowledge_base=kb, query=request.query, limit=request.limit, min_score=request.min_score
        )

        return [
            SearchResult(
                document_id=r["document_id"],
                chunk_id=r["chunk_id"],
                text=r["text"],
                score=r["score"],
                metadata=r["metadata"],
            )
            for r in results
        ]

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error searching knowledge base: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class DocumentUploadResponse(BaseModel):
    """Response model for document upload."""

    success: bool
    message: str
    documents_processed: int
    documents_embedded: int
    total_chunks: int
    failed_files: list[dict] = []


class AddTextContentRequest(BaseModel):
    """Request model for adding text content directly."""

    title: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=1)
    metadata: dict = Field(default_factory=dict)


class CrawlWebsiteRequest(BaseModel):
    """Request model for crawling a website."""

    url: str = Field(..., min_length=1)
    max_pages: int = Field(default=1, ge=1, le=50)
    include_subpages: bool = Field(default=False)


# File upload constants
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB
MAX_FILES_PER_UPLOAD = 10
ALLOWED_MIME_TYPES = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "text/plain": "txt",
    "text/markdown": "md",
    "text/html": "html",
    "text/csv": "csv",
}


@router.post("/{kb_id}/documents/upload", response_model=DocumentUploadResponse)
async def upload_documents(
    kb_id: str,
    files: list[UploadFile] = File(...),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Upload documents directly to a knowledge base.

    Supports: PDF, DOCX, TXT, MD, HTML, CSV
    Max file size: 50MB per file
    Max files: 10 per request
    """
    try:
        # Get knowledge base
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Validate number of files
        if len(files) > MAX_FILES_PER_UPLOAD:
            raise HTTPException(status_code=400, detail=f"Maximum {MAX_FILES_PER_UPLOAD} files allowed per upload")

        # Initialize services
        s3_storage = S3StorageService()

        failed_files = []
        processed_docs = []

        for file in files:
            try:
                # Read file content
                content = await file.read()
                file_size = len(content)

                # Validate file size
                if file_size > MAX_FILE_SIZE:
                    failed_files.append(
                        {
                            "filename": file.filename,
                            "error": f"File size ({file_size / 1024 / 1024:.2f}MB) exceeds maximum ({MAX_FILE_SIZE / 1024 / 1024}MB)",
                        }
                    )
                    continue

                # SECURITY: Comprehensive file validation (magic bytes, dangerous extensions,
                # malicious content patterns) before any further processing.
                try:
                    validation_result = _kb_file_security.validate_file(
                        file_content=content,
                        filename=file.filename or "unnamed",
                        category="document",
                    )
                    if not validation_result["is_valid"]:
                        error_details = "; ".join(validation_result["errors"])
                        logger.warning(
                            f"KB document upload rejected for tenant {tenant_id}: {file.filename} — {error_details}"
                        )
                        failed_files.append(
                            {"filename": file.filename, "error": f"File validation failed: {error_details}"}
                        )
                        continue
                except ScannerUnavailableError as scan_err:
                    logger.error(f"File scanning service unavailable: {scan_err}")
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="File scanning service unavailable. Please try again later.",
                    )

                # Detect MIME type
                mime = magic.from_buffer(content, mime=True)

                # libmagic does content-based detection and misidentifies markdown files
                # containing code blocks (e.g. Python snippets) as text/x-script.python.
                # For plain-text formats, trust the file extension over magic detection.
                ext = (file.filename or "").rsplit(".", 1)[-1].lower()
                ext_mime_override = {
                    "md": "text/markdown",
                    "markdown": "text/markdown",
                    "txt": "text/plain",
                    "csv": "text/csv",
                    "html": "text/html",
                    "htm": "text/html",
                }
                if ext in ext_mime_override:
                    mime = ext_mime_override[ext]

                # Validate file type
                if mime not in ALLOWED_MIME_TYPES:
                    failed_files.append({"filename": file.filename, "error": f"Unsupported file type: {mime}"})
                    continue

                file_type = ALLOWED_MIME_TYPES[mime]

                # SECURITY: Sanitize filename to prevent path traversal attacks
                import re
                import uuid as uuid_module

                # Remove any path components and dangerous characters
                safe_filename = re.sub(r"[^\w\s\-\.]", "", file.filename.replace("/", "_").replace("\\", "_"))
                safe_filename = safe_filename.strip(". ")  # Remove leading/trailing dots and spaces
                if not safe_filename:
                    safe_filename = f"file_{uuid_module.uuid4().hex[:8]}"
                # Add unique prefix to prevent overwrites
                unique_filename = f"{uuid_module.uuid4().hex[:8]}_{safe_filename}"

                # Generate S3 key with sanitized filename
                s3_key = f"knowledge-bases/kb-{kb.id}/uploads/{unique_filename}"

                # Upload to S3
                logger.info(f"Uploading {file.filename} to S3...")
                s3_result = s3_storage.upload_file(
                    file_content=content,
                    key=s3_key,
                    content_type=mime,
                    metadata={
                        "knowledge_base_id": str(kb.id),
                        "tenant_id": str(tenant_id),
                        "original_filename": file.filename,
                        "upload_source": "ui",
                    },
                )

                # Extract text content based on file type
                text_content = ""
                if file_type == "txt" or file_type == "md" or file_type == "csv":
                    text_content = content.decode("utf-8", errors="ignore")
                elif file_type == "html":
                    from bs4 import BeautifulSoup

                    soup = BeautifulSoup(content, "html.parser")
                    text_content = soup.get_text(separator="\n", strip=True)
                elif file_type == "pdf":
                    import fitz  # PyMuPDF

                    doc = fitz.open(stream=content, filetype="pdf")
                    text_content = "\n".join([page.get_text() for page in doc])
                    doc.close()
                elif file_type == "docx":
                    from io import BytesIO

                    from docx import Document as DocxDocument

                    doc = DocxDocument(BytesIO(content))
                    text_content = "\n".join([para.text for para in doc.paragraphs])

                # Create a stub Document record immediately so the file
                # is visible in the browser before Celery finishes.
                stub_doc = Document(
                    tenant_id=str(tenant_id),
                    knowledge_base_id=str(kb.id),
                    title=file.filename,
                    external_id=file.filename,
                    s3_key=s3_key,
                    s3_url=s3_result.get("url"),
                    file_size=file_size,
                    mime_type=mime,
                    original_filename=file.filename,
                    source_type=DataSourceType.MANUAL.value,
                    content_type=file_type,
                    upload_source="ui",
                    status=DocumentStatus.PENDING,
                    doc_metadata={
                        "title": file.filename,
                        "file_type": file_type,
                        "upload_source": "ui",
                    },
                )
                await stub_doc.insert()

                processed_docs.append(
                    {
                        "id": file.filename,
                        "text": text_content,
                        "metadata": {
                            "title": file.filename,
                            "url": s3_result.get("url", ""),
                            "s3_url": s3_result.get("url", ""),
                            "file_type": file_type,
                            "file_size": file_size,
                            "mime_type": mime,
                            "original_filename": file.filename,
                            "upload_source": "ui",
                        },
                    }
                )

                logger.info(f"✓ Processed {file.filename}")

            except Exception as e:
                logger.error(f"Error processing file {file.filename}: {e}")
                failed_files.append({"filename": file.filename, "error": str(e)})
                continue

        # Dispatch chunking + embedding to Celery so the HTTP request returns immediately
        if processed_docs:
            # Get or create the manual data source
            data_source = await DataSource.find_one(
                DataSource.knowledge_base_id == kb.id, DataSource.type == DataSourceType.MANUAL
            )

            if not data_source:
                data_source = DataSource(
                    tenant_id=str(tenant_id),
                    knowledge_base_id=kb.id,
                    name="Manual Uploads",
                    type=DataSourceType.MANUAL,
                    status=DataSourceStatus.ACTIVE,
                )
                await data_source.insert()

            # Update KB document count to include the stub docs
            kb.total_documents = (kb.total_documents or 0) + len(processed_docs)
            await kb.save()

            process_kb_documents.delay(data_source.id, str(tenant_id), processed_docs)

            return DocumentUploadResponse(
                success=True,
                message=f"{len(processed_docs)} document(s) uploaded and queued for processing",
                documents_processed=len(processed_docs),
                documents_embedded=0,
                total_chunks=0,
                failed_files=failed_files,
            )
        else:
            return DocumentUploadResponse(
                success=False,
                message="No documents were successfully processed",
                documents_processed=0,
                documents_embedded=0,
                total_chunks=0,
                failed_files=failed_files,
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error uploading documents: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{kb_id}/documents/text", response_model=DocumentUploadResponse)
async def add_text_content(
    kb_id: str,
    request: AddTextContentRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Add text content directly to a knowledge base.

    This endpoint allows users to paste text content without uploading a file.
    """
    try:
        # Get knowledge base
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Get or create manual data source
        data_source = await DataSource.find_one(
            DataSource.knowledge_base_id == kb.id, DataSource.type == DataSourceType.MANUAL
        )

        if not data_source:
            data_source = DataSource(
                tenant_id=str(tenant_id),
                knowledge_base_id=kb.id,
                name="Manual Content",
                type=DataSourceType.MANUAL,
                status=DataSourceStatus.ACTIVE,
            )
            await data_source.insert()

        documents = [
            {
                "id": request.title,
                "text": request.content,
                "metadata": {
                    "title": request.title,
                    "source_type": "text",
                    "upload_source": "paste",
                    **request.metadata,
                },
            }
        ]

        # Dispatch chunking + embedding to Celery
        process_kb_documents.delay(data_source.id, str(tenant_id), documents)

        logger.info(f"Queued text content '{request.title}' for KB {kb_id}")

        return DocumentUploadResponse(
            success=True,
            message=f"Text content '{request.title}' queued for processing",
            documents_processed=1,
            documents_embedded=0,
            total_chunks=0,
            failed_files=[],
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error adding text content: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{kb_id}/documents/crawl", response_model=DocumentUploadResponse)
async def crawl_website(
    kb_id: str,
    request: CrawlWebsiteRequest,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    Crawl a website URL and add its content to the knowledge base.

    This endpoint fetches content from a URL and processes it.
    """
    try:
        from urllib.parse import urlparse

        from src.services.security.url_validator import validate_url

        # Get knowledge base
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Validate URL format and SSRF before queuing
        parsed_url = urlparse(request.url)
        if not parsed_url.scheme or not parsed_url.netloc:
            raise HTTPException(status_code=400, detail="Invalid URL format")

        is_valid, error_msg = validate_url(
            request.url, allowed_schemes=["http", "https"], block_private_ips=True, resolve_dns=True
        )
        if not is_valid:
            raise HTTPException(status_code=400, detail=f"URL not allowed: {error_msg}")

        # Get or create web data source
        data_source = await DataSource.find_one(
            DataSource.knowledge_base_id == kb.id, DataSource.type == DataSourceType.WEB
        )

        if not data_source:
            data_source = DataSource(
                tenant_id=str(tenant_id),
                knowledge_base_id=kb.id,
                name="Web Content",
                type=DataSourceType.WEB,
                status=DataSourceStatus.ACTIVE,
            )
            await data_source.insert()

        # Dispatch crawl + embed to Celery
        crawl_and_process_kb.delay(
            data_source.id,
            str(tenant_id),
            request.url,
            request.max_pages,
            request.include_subpages,
        )

        logger.info(f"Queued crawl of {request.url} for KB {kb_id}")

        return DocumentUploadResponse(
            success=True,
            message=f"Crawl of '{request.url}' queued for processing",
            documents_processed=0,
            documents_embedded=0,
            total_chunks=0,
            failed_files=[],
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error queuing website crawl: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# Document Browser Models
class DocumentResponse(BaseModel):
    """Response model for document."""

    id: str
    title: str
    source_type: str
    source_url: str | None
    file_size: int | None
    chunk_count: int
    has_images: bool
    image_count: int
    status: str
    created_at: str
    updated_at: str
    metadata: dict

    model_config = ConfigDict(from_attributes=True)


class DocumentListResponse(BaseModel):
    """Response model for document list with pagination."""

    documents: list[DocumentResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class DocumentDetailResponse(BaseModel):
    """Response model for detailed document view."""

    id: str
    title: str
    source_type: str
    source_url: str | None
    s3_url: str | None
    mime_type: str | None
    file_size: int | None
    chunk_count: int
    has_images: bool
    image_count: int
    images: list[dict]
    created_at: str
    updated_at: str
    metadata: dict
    data_source: dict | None
    content: str | None  # Full document content
    segments: list[dict]  # List of chunks/segments

    model_config = ConfigDict(from_attributes=True)


@router.get("/{kb_id}/documents", response_model=DocumentListResponse)
async def list_documents(
    kb_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = Query(None),
    source_type: str | None = Query(None),
    has_images: bool | None = Query(None),
    sort_by: str = Query("created_at", pattern="^(created_at|updated_at|title|chunk_count)$"),
    sort_order: str = Query("desc", pattern="^(asc|desc)$"),
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """
    List all documents in a knowledge base with pagination and filtering.

    Query Parameters:
    - page: Page number (default: 1)
    - page_size: Items per page (default: 20, max: 100)
    - search: Search in document titles
    - source_type: Filter by source type (manual, SLACK, gmail, etc.)
    - has_images: Filter documents with/without images
    - sort_by: Sort field (created_at, updated_at, title, chunk_count)
    - sort_order: Sort order (asc, desc)
    """
    try:
        import re as _re

        from beanie.operators import RegEx

        # Verify knowledge base exists and belongs to tenant
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Build query conditions
        conditions = [Document.knowledge_base_id == kb_id]

        if search:
            conditions.append(RegEx(Document.title, _re.escape(search), "i"))

        if source_type:
            conditions.append(Document.source_type == source_type)

        if has_images is not None:
            conditions.append(Document.has_images == has_images)

        # Get total count
        total = await Document.find(*conditions).count()

        # Apply sorting
        sort_field = getattr(Document, sort_by)
        sort_spec = -sort_field if sort_order == "desc" else +sort_field

        # Apply pagination
        offset = (page - 1) * page_size
        documents = await Document.find(*conditions).sort(sort_spec).skip(offset).limit(page_size).to_list()

        # Batch-fetch chunk counts — avoids lazy-loading segments relationship per doc
        doc_ids = [doc.id for doc in documents]
        segment_counts: dict = {}
        if doc_ids:
            pipeline = [
                {"$match": {"document_id": {"$in": doc_ids}}},
                {"$group": {"_id": "$document_id", "count": {"$sum": 1}}},
            ]
            rows = await DocumentChunk.get_motor_collection().aggregate(pipeline).to_list(length=None)
            segment_counts = {r["_id"]: r["count"] for r in rows}

        # Calculate total pages
        total_pages = (total + page_size - 1) // page_size

        return DocumentListResponse(
            documents=[
                DocumentResponse(
                    id=str(doc.id),
                    title=doc.title,
                    source_type=doc.source_type,
                    source_url=doc.external_url,
                    file_size=doc.file_size,
                    chunk_count=segment_counts.get(doc.id, 0),
                    has_images=doc.has_images,
                    image_count=doc.image_count,
                    status=doc.status.value,
                    created_at=doc.created_at.isoformat(),
                    updated_at=doc.updated_at.isoformat(),
                    metadata=doc.doc_metadata or {},
                )
                for doc in documents
            ],
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing documents: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{kb_id}/documents/{doc_id}", response_model=DocumentDetailResponse)
async def get_document_details(
    kb_id: str, doc_id: str, tenant_id: UUID = Depends(get_current_tenant_id)
):
    """Get detailed information about a specific document."""
    try:
        # Verify knowledge base exists and belongs to tenant
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Get document
        doc = await Document.find_one(Document.id == doc_id, Document.knowledge_base_id == kb_id)

        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")

        # Get data source info if available
        data_source_info = None
        if doc.data_source_id:
            data_source = await DataSource.get(doc.data_source_id)
            if data_source:
                data_source_info = {
                    "id": str(data_source.id),
                    "name": data_source.name,
                    "type": data_source.type.value,
                }

        # Get document segments (chunks) — limit to prevent loading entire large document into memory
        segments = await (
            DocumentChunk.find(DocumentChunk.document_id == doc.id)
            .sort(DocumentChunk.chunk_index)
            .limit(200)
            .to_list()
        )

        segments_data = [
            {
                "id": str(seg.id),
                "position": seg.chunk_index,
                "content": seg.content,
                "word_count": seg.word_count,
                "tokens": seg.tokens,
                "created_at": seg.created_at.isoformat(),
            }
            for seg in segments
        ]

        # Generate pre-signed URL - check both s3_url and external_url (source_url) fields
        s3_uri = doc.s3_url or doc.external_url
        presigned_url = None

        # If we have an S3 URI, generate pre-signed URL
        if s3_uri and s3_uri.startswith("s3://"):
            try:
                s3_storage = S3StorageService()
                presigned_url = s3_storage.generate_presigned_url(
                    s3_uri,
                    expiration=3600,  # 1 hour
                )
                logger.info(f"Generated presigned URL for document {doc.id}: {presigned_url[:50]}...")
            except Exception as e:
                logger.error(f"Failed to generate presigned URL for document {doc.id}: {e}")
                raise HTTPException(status_code=500, detail=f"Failed to generate presigned URL: {str(e)}")

        return DocumentDetailResponse(
            id=str(doc.id),
            title=doc.title,
            source_type=doc.source_type,
            source_url=doc.external_url if not (doc.external_url and doc.external_url.startswith("s3://")) else None,
            s3_url=presigned_url,  # Always use presigned URL
            mime_type=doc.mime_type,
            file_size=doc.file_size,
            chunk_count=len(segments),
            has_images=doc.has_images,
            image_count=doc.image_count,
            images=doc.images or [],
            created_at=doc.created_at.isoformat(),
            updated_at=doc.updated_at.isoformat(),
            metadata=doc.doc_metadata or {},
            data_source=data_source_info,
            content=doc.content,  # Full document content
            segments=segments_data,  # List of chunks
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting document details: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{kb_id}/documents/{doc_id}", status_code=204)
async def delete_document(
    kb_id: str, doc_id: str, tenant_id: UUID = Depends(get_current_tenant_id)
):
    """Delete a document from the knowledge base."""
    try:
        # Verify knowledge base exists and belongs to tenant
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Get document
        doc = await Document.find_one(Document.id == doc_id, Document.knowledge_base_id == kb_id)

        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")

        # Note: Vector DB segments are cleaned up by the RAG service
        # S3 cleanup happens via storage service cascade

        # Delete document
        await doc.delete()

        logger.info(f"Deleted document: {doc.title} (ID: {doc.id})")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting document: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{kb_id}/documents/{doc_id}/reprocess", status_code=202)
async def reprocess_document(
    kb_id: str,
    doc_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Re-queue a PENDING or ERROR document for processing."""
    try:
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))
        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        doc = await Document.find_one(Document.id == doc_id, Document.knowledge_base_id == kb_id)
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")

        if doc.status not in (DocumentStatus.PENDING, DocumentStatus.ERROR):
            raise HTTPException(status_code=409, detail="Only PENDING or ERROR documents can be reprocessed")

        # Get the data source to pass to the Celery task
        data_source_id = doc.data_source_id
        if not data_source_id:
            raise HTTPException(
                status_code=422, detail="Document has no associated data source and cannot be reprocessed"
            )

        doc.status = DocumentStatus.PENDING
        doc.error = None
        await doc.save()

        documents = [
            {
                "id": doc.external_id or doc.title,
                "text": doc.content or "",
                "metadata": {
                    **(doc.doc_metadata or {}),
                    "title": doc.title,
                    "s3_url": doc.s3_url or "",
                },
            }
        ]
        process_kb_documents.delay(data_source_id, str(tenant_id), documents)

        logger.info(f"Reprocessing queued for document {doc.id} in KB {kb_id}")
        return {"message": "Document queued for reprocessing"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error reprocessing document: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{kb_id}/documents/{doc_id}/cancel", status_code=200)
async def cancel_document_processing(
    kb_id: str,
    doc_id: str,
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Cancel a PROCESSING document by marking it as ERROR."""
    try:
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))
        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        doc = await Document.find_one(Document.id == doc_id, Document.knowledge_base_id == kb_id)
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")

        if doc.status != DocumentStatus.PROCESSING:
            raise HTTPException(status_code=409, detail="Only PROCESSING documents can be cancelled")

        doc.status = DocumentStatus.ERROR
        doc.error = "Cancelled by user"
        await doc.save()

        logger.info(f"Processing cancelled for document {doc.id} in KB {kb_id}")
        return {"message": "Document processing cancelled"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error cancelling document: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{kb_id}/documents/bulk-delete", status_code=204)
async def bulk_delete_documents(
    kb_id: str,
    document_ids: list[str],
    tenant_id: UUID = Depends(get_current_tenant_id),
):
    """Delete multiple documents from the knowledge base."""
    try:
        from beanie.operators import In

        # Verify knowledge base exists and belongs to tenant
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Delete documents
        delete_result = await Document.find(
            In(Document.id, document_ids), Document.knowledge_base_id == kb_id
        ).delete()
        deleted_count = delete_result.deleted_count if delete_result else 0

        logger.info(f"Bulk deleted {deleted_count} documents from KB {kb_id}")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error bulk deleting documents: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{kb_id}/documents/{doc_id}/download")
async def download_document(
    kb_id: str, doc_id: str, tenant_id: UUID = Depends(get_current_tenant_id)
):
    """
    Download or access the original document.

    For uploaded files: Downloads from S3
    For synced documents (Gmail, Slack, etc.): Redirects to external URL or returns content as text
    """
    try:
        # Verify knowledge base exists and belongs to tenant
        kb = await KnowledgeBase.find_one(KnowledgeBase.id == kb_id, KnowledgeBase.tenant_id == str(tenant_id))

        if not kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        # Get document
        doc = await Document.find_one(Document.id == doc_id, Document.knowledge_base_id == kb_id)

        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")

        # Check if document has S3 URL (uploaded files)
        if doc.s3_url:
            # Download from S3
            s3_storage = S3StorageService()

            try:
                file_content = await s3_storage.download_file_content(doc.s3_url)

                # Determine content type
                content_type = "application/octet-stream"
                if doc.mime_type:
                    content_type = doc.mime_type
                elif doc.doc_metadata and "file_type" in doc.doc_metadata:
                    file_type = doc.doc_metadata["file_type"]
                    if file_type in ALLOWED_MIME_TYPES.values():
                        # Reverse lookup MIME type
                        for mime, ftype in ALLOWED_MIME_TYPES.items():
                            if ftype == file_type:
                                content_type = mime
                                break

                # Return file as streaming response
                from io import BytesIO
                from urllib.parse import quote

                # Encode filename for Content-Disposition header (RFC 5987)
                encoded_filename = quote(doc.title)

                return StreamingResponse(
                    BytesIO(file_content),
                    media_type=content_type,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"},
                )

            except Exception as e:
                logger.error(f"Error downloading file from S3: {e}")
                raise HTTPException(status_code=500, detail="Failed to download document file")

        # For synced documents (Gmail, Slack, etc.)
        elif doc.external_url:
            # Validate scheme before redirecting to prevent open redirect to javascript:/data: URIs
            from urllib.parse import urlparse

            parsed = urlparse(doc.external_url)
            if parsed.scheme not in ("http", "https"):
                raise HTTPException(status_code=400, detail="Invalid document URL")

            from fastapi.responses import RedirectResponse

            return RedirectResponse(url=doc.external_url)

        # If no S3 URL or external URL, return content as text file
        elif doc.content:
            from io import BytesIO
            from urllib.parse import quote

            content_bytes = doc.content.encode("utf-8")

            # Encode filename for Content-Disposition header (RFC 5987)
            encoded_filename = quote(f"{doc.title}.txt")

            return StreamingResponse(
                BytesIO(content_bytes),
                media_type="text/plain",
                headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"},
            )

        else:
            raise HTTPException(status_code=404, detail="Document content not available for download")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error downloading document: {e}")
        raise HTTPException(status_code=500, detail=str(e))
