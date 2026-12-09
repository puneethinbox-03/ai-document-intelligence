
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.document_index_generation import DocumentIndexGeneration
from app.services.indexing_service import (
    INDEX_VERSION,
    PROCESSING_VERSION,
    _chunking_version,
    _embedding_model_version,
)
from app.services.sensitive_data_classification_service import (
    SANITIZATION_POLICY_VERSION,
)


@dataclass(frozen=True)
class IndexCompatibilityResult:
    document_id: str
    status: str
    active_generation_id: str | None


def _generation_matches_current_configuration(
    generation: DocumentIndexGeneration,
) -> bool:
    """Compare a generation against the currently configured versions."""

    return all(
        (
            generation.processing_version == PROCESSING_VERSION,
            generation.embedding_model_version
            == _embedding_model_version(),
            generation.chunking_version == _chunking_version(),
            generation.index_version == INDEX_VERSION,
            generation.sanitization_policy_version
            == SANITIZATION_POLICY_VERSION,
            generation.validation_version
            == SANITIZATION_POLICY_VERSION,
        )
    )


def check_document_index_compatibility(
    db: Session,
    document_id: UUID | str,
) -> IndexCompatibilityResult:
    """
    Check the active generation against current configuration.

    Existing active generations are never modified or deleted here.
    """

    try:
        parsed_document_id = UUID(str(document_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Invalid document ID.") from exc

    try:
        document = db.scalar(
            select(Document)
            .where(Document.id == parsed_document_id)
            .with_for_update()
        )

        if document is None:
            raise ValueError("Document is unavailable.")

        # Compatibility is meaningful only after successful indexing.
        if document.status != "indexed":
            return IndexCompatibilityResult(
                document_id=str(parsed_document_id),
                status="current",
                active_generation_id=None,
            )

        generation = db.scalar(
            select(DocumentIndexGeneration)
            .where(
                DocumentIndexGeneration.document_id
                == parsed_document_id,
                DocumentIndexGeneration.status == "active",
            )
            .with_for_update()
        )

        compatible = (
            generation is not None
            and _generation_matches_current_configuration(generation)
        )

        new_status = (
            "current"
            if compatible
            else "requires_reprocessing"
        )

        if document.index_compatibility_status != new_status:
            document.index_compatibility_status = new_status
            db.flush()

        db.commit()

        return IndexCompatibilityResult(
            document_id=str(parsed_document_id),
            status=new_status,
            active_generation_id=(
                str(generation.id)
                if generation is not None
                else None
            ),
        )

    except Exception:
        db.rollback()
        raise
