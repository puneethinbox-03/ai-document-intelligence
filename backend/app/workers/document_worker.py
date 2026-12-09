
import logging
from uuid import UUID

from app.core.database import SessionLocal
from app.services.document_job_service import (
    complete_document_indexing,
    fail_document_indexing,
    schedule_document_processing_retry,
)
from app.services.indexing_service import index_sanitized_document
from app.services.secure_processing_orchestrator import (
    process_document_securely,
)

logger = logging.getLogger(__name__)


class DocumentWorkerError(RuntimeError):
    """Safe exception for document worker failures."""


def process_document_job(processing_job_id: str) -> dict:
    try:
        job_id = UUID(processing_job_id)
    except (ValueError, TypeError, AttributeError):
        raise DocumentWorkerError(
            "Invalid document-processing job identifier"
        ) from None

    db = SessionLocal()

    try:
        result = process_document_securely(
            db,
            processing_job_id=job_id,
        )

        response_status = result.status
        failure_category = result.failure_category
        indexing_result = None

        # -----------------------------------------------------
        # 1. Index only successfully sanitized and claimed jobs
        # -----------------------------------------------------

        if result.status == "sanitized" and result.claimed:
            try:
                if result.document_id is None:
                    raise ValueError(
                        "Document identifier unavailable for indexing"
                    )

                indexing_result = index_sanitized_document(
                    db,
                    document_id=result.document_id,
                    processing_job_id=job_id,
                )

            except Exception:
                # Do not log exception details because they may
                # contain sensitive information from dependencies.
                logger.error(
                    "Document indexing operation failed",
                    extra={
                        "event": "document_indexing_failed",
                        "processing_job_id": str(job_id),
                    },
                )

                # Persist the indexing failure without changing
                # sanitization metadata or deleting its artifact.
                failed_job = fail_document_indexing(
                    db,
                    processing_job_id=job_id,
                )

                failure_category = "INDEXING_FAILED"

                if failed_job is None:
                    # Failure persistence was not confirmed.
                    # Never schedule a retry in this situation.
                    response_status = (
                        "indexing_failure_not_persisted"
                    )

                else:
                    response_status = "failed"

                    # Retry scheduling independently checks
                    # eligibility and maximum attempt limits.
                    retry_job = schedule_document_processing_retry(
                        db,
                        processing_job_id=job_id,
                    )

                    if retry_job is not None:
                        response_status = "retry_scheduled"

            else:
                # -------------------------------------------------
                # 2. Complete the document/job lifecycle atomically
                # -------------------------------------------------

                completed_job = complete_document_indexing(
                    db,
                    processing_job_id=job_id,
                    generation_id=indexing_result.generation_id,
                )

                if completed_job is None:
                    response_status = (
                        "indexing_completion_not_persisted"
                    )

                    logger.error(
                        "Document indexing completion was not persisted",
                        extra={
                            "event": (
                                "document_indexing_completion_not_persisted"
                            ),
                            "processing_job_id": str(job_id),
                        },
                    )
                else:
                    response_status = "completed"

        # -----------------------------------------------------
        # 3. Preserve existing secure-processing retry behaviour
        # -----------------------------------------------------

        elif result.status == "failed":
            retry_job = schedule_document_processing_retry(
                db,
                processing_job_id=job_id,
            )

            if retry_job is not None:
                response_status = "retry_scheduled"

        # -----------------------------------------------------
        # 4. Build a safe worker response
        # -----------------------------------------------------

        response = {
            "status": response_status,
            "processing_job_id": str(job_id),
            "claimed": result.claimed,
        }

        if result.document_id is not None:
            response["document_id"] = str(result.document_id)

        if failure_category is not None:
            response["failure_category"] = failure_category

        if indexing_result is not None and response_status == "completed":
            response["chunk_count"] = indexing_result.chunk_count
            response["token_count"] = indexing_result.token_count

    finally:
        db.close()

    logger.info(
        "Document processing job finished",
        extra={
            "event": "document_processing_job_finished",
            "processing_job_id": str(job_id),
            "status": response_status,
            "claimed": result.claimed,
        },
    )

    return response
