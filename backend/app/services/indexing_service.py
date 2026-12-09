
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.document_index_generation import DocumentIndexGeneration
from app.services.chunking.chunking_service import (
    chunk_overlap,
    chunk_size,
    chunk_text,
    get_tokenizer,
)
from app.services.document_storage_service import document_storage
from app.services.embeddings.embedding_model import (
    EMBEDDING_DIMENSION,
    MODEL_NAME,
    MODEL_REVISION,
)
from app.services.embeddings.embedding_service import embed_texts
from app.services.sensitive_data_classification_service import (
    SANITIZATION_POLICY_VERSION,
)
from app.services.vectorstore.chroma_service import (
    add_chunks,
    delete_chunks,
    get_chunks,
)


PROCESSING_VERSION = "secure-ingestion-v1"
INDEX_VERSION = "chroma-metadata-v1"


@dataclass
class IndexingResult:
    """Result returned after successfully verifying an index generation."""

    document_id: str
    chunk_count: int
    token_count: int
    generation_id: UUID


def _embedding_model_version() -> str:
    return f"{MODEL_NAME}@{MODEL_REVISION}"


def _chunking_version() -> str:
    configuration = {
        "algorithm": "token-window-v1",
        "tokenizer": get_tokenizer().name,
        "chunk_size": chunk_size,
        "chunk_overlap": chunk_overlap,
    }
    serialized = json.dumps(
        configuration,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()[:16]

    return f"chunk-v1-{digest}"


def _read_verified_sanitized_document(
    db: Session,
    document_id: UUID | str,
    *,
    required_status: str = "processing",
    document: Document | None = None,
) -> tuple[Document, str]:
    """Read only the independently validated sanitized artifact."""

    try:
        clean_document_id = (
            document_id
            if isinstance(document_id, UUID)
            else UUID(str(document_id))
        )
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Invalid document ID.") from None

    if document is None:
        document = db.get(Document, clean_document_id)
    elif document.id != clean_document_id:
        raise ValueError("Document identifier verification failed.")

    if document is None:
        raise ValueError(
            "Document is unavailable for secure processing."
        )

    if document.status != required_status:
        raise ValueError(
            "Document is not in the required processing state."
        )

    if document.sanitization_status != "sanitized":
        raise ValueError(
            "Document has not passed independent sanitization."
        )

    if (
        not document.sanitized_storage_key
        or not document.sanitized_content_sha256
        or not document.sanitization_policy_version
        or not document.sanitization_completed_at
        or not document.validation_version
    ):
        raise ValueError("Sanitized document metadata is incomplete.")

    if document.sanitized_storage_key == document.storage_key:
        raise ValueError(
            "Sanitized artifact integrity verification failed."
        )

    sanitized_text = document_storage.read_sanitized_content(
        storage_key=document.sanitized_storage_key,
        expected_sha256=document.sanitized_content_sha256,
    )

    return document, sanitized_text


def _get_document_for_indexing(
    db: Session,
    document_id: UUID | str,
) -> Document:
    try:
        clean_document_id = (
            document_id
            if isinstance(document_id, UUID)
            else UUID(str(document_id))
        )
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Invalid document ID.") from None

    document = db.scalar(
        select(Document)
        .where(Document.id == clean_document_id)
        .with_for_update()
    )

    if document is None:
        raise ValueError(
            "Document is unavailable for secure processing."
        )

    return document


def _create_staging_generation(
    db: Session,
    *,
    document: Document,
    processing_job_id: UUID,
) -> DocumentIndexGeneration:
    previous_attempt = db.scalar(
        select(func.max(DocumentIndexGeneration.attempt_number))
        .where(
            DocumentIndexGeneration.document_id == document.id
        )
    )

    generation = DocumentIndexGeneration(
        id=uuid4(),
        document_id=document.id,
        processing_job_id=processing_job_id,
        attempt_number=(previous_attempt or 0) + 1,
        status="staging",
        processing_version=PROCESSING_VERSION,
        embedding_model_version=_embedding_model_version(),
        chunking_version=_chunking_version(),
        index_version=INDEX_VERSION,
        sanitization_policy_version=(
            document.sanitization_policy_version
        ),
        validation_version=document.validation_version,
        chunk_count=0,
        token_count=0,
    )

    db.add(generation)
    db.commit()
    db.refresh(generation)

    return generation


def _verify_staged_generation(
    generation: DocumentIndexGeneration,
    *,
    chunk_ids: list[str],
    chunk_texts: list[str],
    expected_metadatas: list[dict],
) -> None:
    """Verify the exact records written for one generation."""

    if not chunk_ids:
        if generation.chunk_count != 0 or generation.token_count != 0:
            raise ValueError(
                "Empty index generation verification failed."
            )
        return

    stored = get_chunks(
        where={
            "index_generation_id": str(generation.id),
        },
        include_embeddings=True,
    )

    stored_ids = stored.get("ids") or []
    stored_documents = stored.get("documents") or []
    stored_metadatas = stored.get("metadatas") or []
    stored_embeddings = stored.get("embeddings")

    if len(stored_ids) != len(chunk_ids):
        raise ValueError("Index generation chunk count mismatch.")

    if set(stored_ids) != set(chunk_ids):
        raise ValueError("Index generation chunk identifiers mismatch.")

    if len(stored_documents) != len(chunk_ids):
        raise ValueError("Index generation document count mismatch.")

    if len(stored_metadatas) != len(chunk_ids):
        raise ValueError("Index generation metadata count mismatch.")

    documents_by_id = dict(zip(stored_ids, stored_documents))
    metadata_by_id = dict(zip(stored_ids, stored_metadatas))

    expected_documents_by_id = dict(zip(chunk_ids, chunk_texts))
    expected_metadata_by_id = dict(zip(chunk_ids, expected_metadatas))

    for chunk_id, expected_text in expected_documents_by_id.items():
        actual_text = documents_by_id.get(chunk_id)

        if actual_text != expected_text:
            raise ValueError(
                "Index generation content verification failed."
            )

    for chunk_id, expected in expected_metadata_by_id.items():
        actual = metadata_by_id.get(chunk_id)

        if actual is None:
            raise ValueError("Index generation metadata is missing.")

        for key, expected_value in expected.items():
            if actual.get(key) != expected_value:
                raise ValueError(
                    "Index generation metadata verification failed."
                )

    if (
        stored_embeddings is None
        or len(stored_embeddings) != len(chunk_ids)
    ):
        raise ValueError("Index generation embedding count mismatch.")

    for embedding in stored_embeddings:
        if len(embedding) != EMBEDDING_DIMENSION:
            raise ValueError(
                "Index generation embedding dimension mismatch."
            )

def _delete_generation_chunks(generation_id: UUID) -> None:
    """Delete only ChromaDB records belonging to one generation."""

    stored = get_chunks(
        where={
            "index_generation_id": str(generation_id),
        },
    )

    generation_chunk_ids = stored.get("ids") or []

    if generation_chunk_ids:
        delete_chunks(generation_chunk_ids)


def _mark_generation_failed(
    db: Session,
    generation_id: UUID,
) -> None:
    """Persist a safe failure state for a non-active generation."""

    try:
        db.rollback()

        generation = db.scalar(
            select(DocumentIndexGeneration)
            .where(DocumentIndexGeneration.id == generation_id)
            .with_for_update()
        )

        if generation is None or generation.status == "active":
            return

        generation.status = "failed"
        generation.failure_category = "INDEXING_FAILED"
        db.commit()
    except Exception:
        db.rollback()
        raise


def index_sanitized_document(
    db: Session,
    document_id: UUID | str,
    processing_job_id: UUID,
) -> IndexingResult:
    """
    Stage, store, and verify a new index generation.

    This function never deletes or replaces an existing active
    generation. Activation is performed separately by the
    document-job completion transaction.
    """

    document = _get_document_for_indexing(
        db,
        document_id,
    )

    document, sanitized_text = _read_verified_sanitized_document(
        db=db,
        document_id=document.id,
        document=document,
    )

    if not isinstance(processing_job_id, UUID):
        raise ValueError("Invalid processing job identifier.")

    if (
        document.sanitization_policy_version
        != SANITIZATION_POLICY_VERSION
    ):
        raise ValueError(
            "Sanitized document uses an outdated sanitization policy."
        )
    generation = _create_staging_generation(
        db,
        document=document,
        processing_job_id=processing_job_id,
    )

    try:
        chunks = chunk_text(
            text=sanitized_text,
            document_id=str(document.id),
        )

        chunk_texts = [
            chunk.text
            for chunk in chunks
        ]

        total_tokens = sum(
            chunk.token_count
            for chunk in chunks
        )

        chunk_ids = []
        metadatas = []

        for chunk in chunks:
            chunk_id = (
                f"{generation.id}-{chunk.chunk_index}"
            )
            chunk_ids.append(chunk_id)

            metadatas.append(
                {
                    "user_id": str(document.user_id),
                    "document_id": str(document.id),
                    "index_generation_id": str(generation.id),
                    "chunk_id": chunk_id,
                    "chunk_index": chunk.chunk_index,
                    "filename": document.original_filename,
                    "file_type": document.content_type,
                    "token_count": chunk.token_count,
                    "processing_version": generation.processing_version,
                    "embedding_model_version": (
                        generation.embedding_model_version
                    ),
                    "chunking_version": generation.chunking_version,
                    "index_version": generation.index_version,
                    "sanitization_policy_version": (
                        generation.sanitization_policy_version
                    ),
                    "validation_version": generation.validation_version,
                }
            )

        if chunks:
            embeddings = embed_texts(chunk_texts)

            if len(embeddings) != len(chunks):
                raise ValueError(
                    "Embedding count does not match chunk count."
                )

            for embedding in embeddings:
                if len(embedding) != EMBEDDING_DIMENSION:
                    raise ValueError(
                        "Embedding dimension must be 1024."
                    )

            add_chunks(
                chunk_ids=chunk_ids,
                texts=chunk_texts,
                embeddings=embeddings,
                metadatas=metadatas,
            )

        generation.chunk_count = len(chunks)
        generation.token_count = total_tokens

        _verify_staged_generation(
            generation,
            chunk_ids=chunk_ids,
            chunk_texts=chunk_texts,
            expected_metadatas=metadatas,
        )

        generation.status = "verified"
        generation.verified_at = datetime.now(timezone.utc)

        db.commit()

    except Exception:
        try:
            db.rollback()
            _delete_generation_chunks(generation.id)
            _mark_generation_failed(
                db,
                generation.id,
            )
        except Exception:
            db.rollback()

        raise

    return IndexingResult(
        document_id=str(document.id),
        chunk_count=generation.chunk_count,
        token_count=generation.token_count,
        generation_id=generation.id,
    )
