
"""Secure orchestration of document validation and sanitization.

This service deliberately stops after independently validated sanitized
content has been persisted. It does not perform indexing or AI processing.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from pathlib import Path
from typing import Callable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.processing_job import DocumentProcessingJob
from app.services.document_job_service import (
    SAFE_JOB_ERRORS,
    claim_document_processing_job,
)
from app.services.document_storage_service import (
    DocumentStorageService,
    StoredSanitizedContent,
    document_storage,
)
from app.services.document_sanitization_service import (
    DocumentSanitizationResult,
    sanitize_document_text,
)
from app.services.sanitization_validation_service import (
    SanitizationValidationResult,
    validate_sanitized_content,
)
from app.services.file_validation_service import validate_document_file
from app.parsers.parser_factory import ParserFactory
from app.services.sensitive_data_classification_service import (
    SANITIZATION_POLICY_VERSION,
)


@dataclass(frozen=True)
class SecureProcessingResult:
    """Safe processing outcome containing no document content."""

    processing_job_id: UUID
    document_id: UUID | None
    claimed: bool
    status: str
    sanitized_storage_key: str | None = None
    failure_category: str | None = None


class SecureProcessingError(Exception):
    """Safe exception for controlled orchestrator failures."""

    def __init__(self, category: str) -> None:
        if category not in SAFE_JOB_ERRORS:
            category = "PROCESSING_FAILED"

        self.category = category
        super().__init__(SAFE_JOB_ERRORS[category])


def _update_sanitization_stage(
    db: Session,
    *,
    processing_job_id: UUID,
    stage: str,
) -> bool:
    """Persist a stage only while the job and document remain processing."""

    allowed_stages = {
        "scanning",
        "sanitizing",
        "validating",
    }

    if stage not in allowed_stages:
        raise ValueError("Invalid sanitization stage.")

    try:
        job = db.scalar(
            select(DocumentProcessingJob)
            .where(DocumentProcessingJob.id == processing_job_id)
            .with_for_update()
        )

        if job is None or job.status != "processing":
            db.rollback()
            return False

        document = db.scalar(
            select(Document)
            .where(Document.id == job.document_id)
            .with_for_update()
        )

        if document is None or document.status != "processing":
            db.rollback()
            return False

        document.sanitization_status = stage

        db.commit()
        return True

    except Exception:
        db.rollback()
        raise


def _fail_processing_job(
    db: Session,
    *,
    processing_job_id: UUID,
    category: str,
) -> bool:
    """Fail the job and document in one transaction using safe errors."""

    if category not in SAFE_JOB_ERRORS:
        category = "PROCESSING_FAILED"

    try:
        job = db.scalar(
            select(DocumentProcessingJob)
            .where(DocumentProcessingJob.id == processing_job_id)
            .with_for_update()
        )

        if job is None:
            db.rollback()
            return False

        document = db.scalar(
            select(Document)
            .where(Document.id == job.document_id)
            .with_for_update()
        )

        if document is None:
            db.rollback()
            return False

        if job.status != "processing" or document.status != "processing":
            db.rollback()
            return False

        now = datetime.now(timezone.utc)
        safe_message = SAFE_JOB_ERRORS[category]

        job.status = "failed"
        job.completed_at = now
        job.error_code = category
        job.error_message = safe_message

        document.status = "failed"
        document.sanitization_status = "failed"
        document.sanitization_failure_category = category
        document.error_code = category
        document.error_message = safe_message

        db.commit()
        return True

    except Exception:
        db.rollback()
        raise


def _verify_validation_result(
    sanitized_text: str,
    sanitization_result: DocumentSanitizationResult,
    validation_result: SanitizationValidationResult,
) -> str:
    """Verify the independent validation outcome before storage."""

    if not validation_result.is_valid:
        raise SecureProcessingError("SENSITIVE_DATA_SCAN_FAILED")

    if (
        sanitization_result.policy_version
        != SANITIZATION_POLICY_VERSION
        or validation_result.policy_version
        != SANITIZATION_POLICY_VERSION
        or sanitization_result.policy_version
        != validation_result.policy_version
    ):
        raise SecureProcessingError("SENSITIVE_DATA_SCAN_FAILED")

    actual_hash = hashlib.sha256(
        sanitized_text.encode("utf-8")
    ).hexdigest()

    if (
        validation_result.content_sha256 != actual_hash
        or len(validation_result.content_sha256) != 64
    ):
        raise SecureProcessingError("SENSITIVE_DATA_SCAN_FAILED")

    if (
        not all(
            character in "0123456789abcdef"
            for character in validation_result.content_sha256
        )
    ):
        raise SecureProcessingError("SENSITIVE_DATA_SCAN_FAILED")

    return actual_hash


def process_document_securely(
    db: Session,
    *,
    processing_job_id: UUID,
    storage: DocumentStorageService | None = None,
    file_validator: Callable | None = None,
    parser_factory=None,
    sanitizer: Callable | None = None,
    independent_validator: Callable | None = None,
) -> SecureProcessingResult:
    """Validate, extract, sanitize and persist a document securely.

    Original extracted text is held only in memory. It is never written
    to the database, logs, sanitized storage, or an AI component.

    A successful result intentionally leaves the processing job and
    document in the processing lifecycle for later indexing integration.
    """

    storage = storage or document_storage
    file_validator = file_validator or validate_document_file
    parser_factory = parser_factory or ParserFactory
    sanitizer = sanitizer or sanitize_document_text
    independent_validator = (
        independent_validator or validate_sanitized_content
    )

    job = claim_document_processing_job(
        db,
        processing_job_id=processing_job_id,
    )

    if job is None:
        return SecureProcessingResult(
            processing_job_id=processing_job_id,
            document_id=None,
            claimed=False,
            status="not_claimed",
        )

    document_id = job.document_id
    sanitized_artifact: StoredSanitizedContent | None = None
    metadata_commit_attempted = False
    stage = "scanning"

    try:
        document = db.scalar(
            select(Document).where(Document.id == document_id)
        )

        if document is None:
            raise SecureProcessingError("DOCUMENT_UNAVAILABLE")

        # An indexing-only retry must reuse the previously
         # validated sanitized artifact. Never re-read or
        # reprocess the original document on this path.
        if (
            document.sanitization_status == "sanitized"
            and document.sanitized_storage_key
        ):
            return SecureProcessingResult(
            processing_job_id=processing_job_id,
            document_id=document_id,
            claimed=True,
            status="sanitized",
            sanitized_storage_key=document.sanitized_storage_key,
        )
        if not _update_sanitization_stage(
            db,
            processing_job_id=processing_job_id,
            stage="scanning",
        ):
            raise SecureProcessingError("PROCESSING_FAILED")

        original_path = storage.get_original_path(document.storage_key)

        file_validator(
            original_path,
            document.original_filename,
            document.content_type,
        )

        # Extract original text directly. Do not call the older
        # extract_document_text() helper, which performs extra processing.
        parser = parser_factory.get_parser(original_path)
        original_text = parser.parse(original_path)

        if not isinstance(original_text, str) or not original_text:
            raise SecureProcessingError("PROCESSING_FAILED")

        if not _update_sanitization_stage(
            db,
            processing_job_id=processing_job_id,
            stage="sanitizing",
        ):
            raise SecureProcessingError("PROCESSING_FAILED")

        stage = "sanitizing"

        sanitization_result = sanitizer(original_text)

        # Do not retain the original text beyond sanitization.
        del original_text

        if (
            not isinstance(sanitization_result, DocumentSanitizationResult)
            or not isinstance(sanitization_result.sanitized_text, str)
            or not sanitization_result.sanitized_text.strip()
        ):
            raise SecureProcessingError("SANITIZATION_FAILED")

        if not _update_sanitization_stage(
            db,
            processing_job_id=processing_job_id,
            stage="validating",
        ):
            raise SecureProcessingError("PROCESSING_FAILED")

        stage = "validating"

        validation_result = independent_validator(
            sanitization_result.sanitized_text,
            sanitization_result.policy_version,
        )

        if not isinstance(validation_result, SanitizationValidationResult):
            raise SecureProcessingError("SENSITIVE_DATA_SCAN_FAILED")

        verified_hash = _verify_validation_result(
            sanitization_result.sanitized_text,
            sanitization_result,
            validation_result,
        )

        # Persist only independently validated sanitized content.
        sanitized_artifact = storage.save_sanitized_content(
            sanitization_result.sanitized_text
        )

        if sanitized_artifact.sha256_hash != verified_hash:
            raise SecureProcessingError("SENSITIVE_DATA_SCAN_FAILED")

        # Store the artifact metadata and sanitized status together.
        try:
            current_job = db.scalar(
                select(DocumentProcessingJob)
                .where(DocumentProcessingJob.id == processing_job_id)
                .with_for_update()
            )

            current_document = db.scalar(
                select(Document)
                .where(Document.id == document_id)
                .with_for_update()
            )

            if (
                current_job is None
                or current_document is None
                or current_job.status != "processing"
                or current_document.status != "processing"
            ):
                raise SecureProcessingError("PROCESSING_FAILED")

            current_document.sanitized_storage_key = (
                sanitized_artifact.storage_key
            )
            current_document.sanitized_content_sha256 = verified_hash
            current_document.sanitization_policy_version = (
                sanitization_result.policy_version
            )
            current_document.sanitization_completed_at = (
                datetime.now(timezone.utc)
            )
            # The current independent validator uses the same versioned
            # sanitization policy; no separate validator version exists.
            current_document.validation_version = (
                validation_result.policy_version
            )
            current_document.sanitization_status = "sanitized"
            current_document.sanitization_failure_category = None

            # Once commit is attempted, its outcome may be uncertain
            # if the database connection fails.
            metadata_commit_attempted = True
            db.commit()

        except Exception:
            db.rollback()
            raise

        return SecureProcessingResult(
            processing_job_id=processing_job_id,
            document_id=document_id,
            claimed=True,
            status="sanitized",
            sanitized_storage_key=sanitized_artifact.storage_key,
        )

    except SecureProcessingError as exc:
        category = exc.category

    except Exception:
        # Do not expose or persist raw parser, storage, or service errors.
        if stage == "sanitizing":
            category = "SANITIZATION_FAILED"
        elif stage == "validating":
            category = "SENSITIVE_DATA_SCAN_FAILED"
        else:
            category = "PROCESSING_FAILED"

    # A failed commit call can have an uncertain outcome.
    # Retain the artifact rather than risk deleting content whose
    # database metadata may already have been committed.
    if metadata_commit_attempted:
        raise SecureProcessingError("PROCESSING_FAILED") from None

    # Before a commit attempt, the artifact cannot have been
    # successfully referenced by the metadata transaction.
    if sanitized_artifact is not None:
        try:
            storage.delete_sanitized(sanitized_artifact.storage_key)
        except Exception:
            # Never replace the safe processing error with a storage error.
            pass

    try:
        failure_persisted = _fail_processing_job(
            db,
            processing_job_id=processing_job_id,
            category=category,
        )

        if not failure_persisted:
            raise SecureProcessingError("PROCESSING_FAILED")

    except SecureProcessingError:
        raise

    except Exception:
        # The database may be unavailable. Do not pretend failure metadata
        # was persisted; the caller can handle the failed transaction.
        raise SecureProcessingError("PROCESSING_FAILED") from None

    return SecureProcessingResult(
        processing_job_id=processing_job_id,
        document_id=document_id,
        claimed=True,
        status="failed",
        failure_category=category,
    )
