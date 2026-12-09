
import uuid
from pathlib import Path
import hashlib
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

import app.models  # Register all SQLAlchemy models.

from app.core.database import SessionLocal
from app.models import (
    Document,
    DocumentProcessingJob,
    DocumentProcessingOutbox,
    User,
)
from app.services.document_job_service import (
    create_document_processing_job,
    fail_document_indexing,
    schedule_document_processing_retry,
)
from app.services.document_storage_service import (
    DocumentStorageService,
)
from app.services.secure_processing_orchestrator import (
    SecureProcessingError,
    process_document_securely,
)
from app.services.document_sanitization_service import (
    DocumentSanitizationResult,
)
from app.services.sanitization_validation_service import (
    SanitizationValidationResult,
)


@pytest.fixture
def secure_processing_setup(tmp_path: Path):
    """Create an isolated PostgreSQL document and temporary storage."""

    db: Session = SessionLocal()

    owner_id = None
    processing_job_id = None
    document_id = uuid.uuid4()
    unique_value = uuid.uuid4().hex
    storage_key = f"{unique_value}.txt"

    storage = DocumentStorageService(
        original_dir=tmp_path / "original",
        sanitized_dir=tmp_path / "sanitized",
        max_file_size_bytes=1024 * 1024,
    )

    try:
        storage.original_dir.mkdir(parents=True, exist_ok=True)

        original_content = (
            "This is a harmless document for secure processing tests. "
            "It contains no personal or confidential information."
        )

        original_path = storage.original_dir / storage_key
        original_path.write_text(
            original_content,
            encoding="utf-8",
        )

        user = User(
            email=f"secure-processing-{unique_value}@example.test",
            email_normalized=(
                f"secure-processing-{unique_value}@example.test"
            ),
            password_hash="integration-test-placeholder",
            display_name="Secure Processing Test User",
        )

        db.add(user)
        db.flush()

        owner_id = user.id

        document = Document(
            id=document_id,
            user_id=owner_id,
            original_filename="secure-processing-test.txt",
            storage_key=storage_key,
            content_type="text/plain",
            file_size_bytes=original_path.stat().st_size,
            status="uploaded",
        )

        db.add(document)
        db.commit()

        job = create_document_processing_job(
            db,
            document_id=document_id,
            owner_id=owner_id,
        )

        assert job is not None
        processing_job_id = job.id

        yield {
            "db": db,
            "owner_id": owner_id,
            "document_id": document_id,
            "job_id": job.id,
            "storage": storage,
            "original_path": original_path,
        }

    finally:
        db.rollback()

        if owner_id is not None:
            try:
                if processing_job_id is not None:
                    db.execute(
                        delete(DocumentProcessingOutbox).where(
                            DocumentProcessingOutbox.processing_job_id
                            == processing_job_id
                        )
                    )

                db.execute(
                    delete(DocumentProcessingJob).where(
                        DocumentProcessingJob.document_id
                        == document_id
                    )
                )

                db.execute(
                    delete(Document).where(
                        Document.id == document_id,
                        Document.user_id == owner_id,
                    )
                )

                db.execute(
                    delete(User).where(User.id == owner_id)
                )

                db.commit()

            except Exception:
                db.rollback()
                raise

        db.close()


@pytest.mark.integration
def test_secure_orchestrator_sanitizes_and_persists_document(
    secure_processing_setup,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
    )

    assert result.claimed is True
    assert result.status == "sanitized"
    assert result.document_id == document_id
    assert result.sanitized_storage_key is not None
    assert result.failure_category is None

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "processing"
    assert document.sanitization_status == "sanitized"

    assert document.sanitized_storage_key == (
        result.sanitized_storage_key
    )
    assert document.sanitized_content_sha256 is not None
    assert document.sanitization_policy_version is not None
    assert document.sanitization_completed_at is not None
    assert document.validation_version is not None

    assert job is not None
    assert job.status == "processing"

    sanitized_path = storage.get_sanitized_path(
        result.sanitized_storage_key
    )

    assert sanitized_path.exists()

    sanitized_text = sanitized_path.read_text(
        encoding="utf-8"
    )

    assert sanitized_text.strip()
    assert "harmless document" in sanitized_text


@pytest.mark.integration
def test_secure_orchestrator_rejects_empty_sanitized_content(
    secure_processing_setup,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    def empty_sanitizer(original_text: str):
        return DocumentSanitizationResult(
            sanitized_text="",
            detected_count=0,
            detected_types=(),
            policy_version="test-policy",
        )

    result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
        sanitizer=empty_sanitizer,
    )

    assert result.claimed is True
    assert result.status == "failed"
    assert result.failure_category == "SANITIZATION_FAILED"
    assert result.sanitized_storage_key is None

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "failed"
    assert document.sanitization_status == "failed"

    assert job is not None
    assert job.status == "failed"
    assert job.error_code == "SANITIZATION_FAILED"

    assert list(storage.sanitized_dir.glob("*")) == []


@pytest.mark.integration
@pytest.mark.parametrize(
    "failure_case",
    [
        "invalid_result",
        "hash_mismatch",
        "policy_mismatch",
    ],
)
def test_secure_orchestrator_rejects_invalid_independent_validation(
    secure_processing_setup,
    failure_case,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    def invalid_validator(sanitized_text: str, policy_version: str):
        actual_hash = hashlib.sha256(
            sanitized_text.encode("utf-8")
        ).hexdigest()

        is_valid = True
        content_sha256 = actual_hash
        validation_policy_version = policy_version

        if failure_case == "invalid_result":
            is_valid = False

        elif failure_case == "hash_mismatch":
            content_sha256 = "f" * 64

        elif failure_case == "policy_mismatch":
            validation_policy_version = "unsupported-policy"

        return SanitizationValidationResult(
            is_valid=is_valid,
            detected_count=0,
            detected_types=(),
            content_sha256=content_sha256,
            policy_version=validation_policy_version,
        )

    result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
        independent_validator=invalid_validator,
    )

    assert result.claimed is True
    assert result.status == "failed"
    assert result.failure_category == "SENSITIVE_DATA_SCAN_FAILED"
    assert result.sanitized_storage_key is None

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "failed"
    assert document.sanitization_status == "failed"

    assert job is not None
    assert job.status == "failed"
    assert job.error_code == "SENSITIVE_DATA_SCAN_FAILED"

    assert list(storage.sanitized_dir.glob("*")) == []


@pytest.mark.integration
def test_secure_orchestrator_rejects_file_validation_failure(
    secure_processing_setup,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    def failing_file_validator(*args):
        raise ValueError("Simulated file validation failure.")

    def unexpected_parser_factory(path):
        pytest.fail("Parser must not run after file validation failure.")

    def unexpected_sanitizer(original_text):
        pytest.fail("Sanitizer must not run after file validation failure.")

    result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
        file_validator=failing_file_validator,
        parser_factory=unexpected_parser_factory,
        sanitizer=unexpected_sanitizer,
    )

    assert result.claimed is True
    assert result.status == "failed"
    assert result.failure_category == "PROCESSING_FAILED"
    assert result.sanitized_storage_key is None

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "failed"
    assert document.sanitization_status == "failed"

    assert job is not None
    assert job.status == "failed"
    assert job.error_code == "PROCESSING_FAILED"

    assert list(storage.sanitized_dir.glob("*")) == []


@pytest.mark.integration
def test_secure_orchestrator_rejects_parser_failure(
    secure_processing_setup,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    def successful_file_validator(*args):
        return "text/plain"

    class FailingParser:
        def parse(self, file_path):
            raise RuntimeError("Simulated parser failure.")

    class FailingParserFactory:
        @staticmethod
        def get_parser(file_path):
            return FailingParser()

    def unexpected_sanitizer(original_text):
        pytest.fail("Sanitizer must not run after parser failure.")

    result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
        file_validator=successful_file_validator,
        parser_factory=FailingParserFactory,
        sanitizer=unexpected_sanitizer,
    )

    assert result.claimed is True
    assert result.status == "failed"
    assert result.failure_category == "PROCESSING_FAILED"
    assert result.sanitized_storage_key is None

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "failed"
    assert document.sanitization_status == "failed"

    assert job is not None
    assert job.status == "failed"
    assert job.error_code == "PROCESSING_FAILED"

    assert list(storage.sanitized_dir.glob("*")) == []


@pytest.mark.integration
def test_secure_orchestrator_handles_sanitized_storage_failure(
    secure_processing_setup,
    monkeypatch,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    def failing_save(sanitized_text: str):
        raise OSError("Simulated sanitized storage failure.")

    monkeypatch.setattr(
        storage,
        "save_sanitized_content",
        failing_save,
    )

    result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
    )

    assert result.claimed is True
    assert result.status == "failed"
    assert result.failure_category == "SENSITIVE_DATA_SCAN_FAILED"
    assert result.sanitized_storage_key is None

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "failed"
    assert document.sanitization_status == "failed"

    assert job is not None
    assert job.status == "failed"
    assert job.error_code == "SENSITIVE_DATA_SCAN_FAILED"

    assert list(storage.sanitized_dir.glob("*")) == []


@pytest.mark.integration
def test_secure_orchestrator_deletes_artifact_after_hash_mismatch(
    secure_processing_setup,
    monkeypatch,
):
    from dataclasses import replace

    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    original_save = storage.save_sanitized_content
    published_artifacts = []

    def save_with_incorrect_hash(sanitized_text: str):
        artifact = original_save(sanitized_text)
        published_artifacts.append(artifact)

        return replace(
            artifact,
            sha256_hash="f" * 64,
        )

    monkeypatch.setattr(
        storage,
        "save_sanitized_content",
        save_with_incorrect_hash,
    )

    result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
    )

    assert result.claimed is True
    assert result.status == "failed"
    assert result.failure_category == "SENSITIVE_DATA_SCAN_FAILED"
    assert result.sanitized_storage_key is None

    assert len(published_artifacts) == 1

    published_artifact = published_artifacts[0]
    artifact_path = storage.get_sanitized_path(
        published_artifact.storage_key
    )

    assert not artifact_path.exists()
    assert list(storage.sanitized_dir.glob("*")) == []

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "failed"
    assert document.sanitization_status == "failed"

    assert job is not None
    assert job.status == "failed"
    assert job.error_code == "SENSITIVE_DATA_SCAN_FAILED"


@pytest.mark.integration
def test_secure_orchestrator_does_not_claim_failure_was_persisted(
    secure_processing_setup,
    monkeypatch,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    def failing_file_validator(*args):
        raise ValueError("Simulated file validation failure.")

    def failure_persistence_unavailable(*args, **kwargs):
        return False

    monkeypatch.setattr(
        "app.services.secure_processing_orchestrator._fail_processing_job",
        failure_persistence_unavailable,
    )

    with pytest.raises(SecureProcessingError) as exc_info:
        process_document_securely(
            db,
            processing_job_id=job_id,
            storage=storage,
            file_validator=failing_file_validator,
        )

    assert exc_info.value.category == "PROCESSING_FAILED"

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "processing"

    assert job is not None
    assert job.status == "processing"

    assert list(storage.sanitized_dir.glob("*")) == []


@pytest.mark.integration
def test_secure_orchestrator_preserves_safe_error_when_cleanup_fails(
    secure_processing_setup,
    monkeypatch,
):
    from dataclasses import replace

    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    original_save = storage.save_sanitized_content
    published_artifacts = []

    def save_with_incorrect_hash(sanitized_text: str):
        artifact = original_save(sanitized_text)
        published_artifacts.append(artifact)

        return replace(
            artifact,
            sha256_hash="f" * 64,
        )

    def failing_delete(storage_key: str):
        raise OSError("Simulated sanitized artifact deletion failure.")

    monkeypatch.setattr(
        storage,
        "save_sanitized_content",
        save_with_incorrect_hash,
    )
    monkeypatch.setattr(
        storage,
        "delete_sanitized",
        failing_delete,
    )

    result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
    )

    assert result.claimed is True
    assert result.status == "failed"
    assert result.failure_category == "SENSITIVE_DATA_SCAN_FAILED"
    assert result.sanitized_storage_key is None

    assert len(published_artifacts) == 1

    artifact_path = storage.get_sanitized_path(
        published_artifacts[0].storage_key
    )

    assert artifact_path.exists()

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "failed"
    assert document.sanitization_status == "failed"

    assert job is not None
    assert job.status == "failed"
    assert job.error_code == "SENSITIVE_DATA_SCAN_FAILED"


@pytest.mark.integration
def test_secure_orchestrator_retains_artifact_when_commit_outcome_is_uncertain(
    secure_processing_setup,
    monkeypatch,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    original_commit = db.commit

    def commit_then_raise():
        document = db.get(Document, document_id)

        if (
            document is not None
            and document.sanitized_storage_key is not None
        ):
            original_commit()
            raise RuntimeError(
                "Simulated lost database commit acknowledgement."
            )

        original_commit()

    monkeypatch.setattr(db, "commit", commit_then_raise)

    with pytest.raises(SecureProcessingError) as exc_info:
        process_document_securely(
            db,
            processing_job_id=job_id,
            storage=storage,
        )

    assert exc_info.value.category == "PROCESSING_FAILED"

    db.expire_all()

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "processing"
    assert document.sanitization_status == "sanitized"
    assert document.sanitized_storage_key is not None

    assert job is not None
    assert job.status == "processing"

    artifact_path = storage.get_sanitized_path(
        document.sanitized_storage_key
    )

    assert artifact_path.is_file()
    assert artifact_path.stat().st_size > 0


@pytest.mark.integration
def test_secure_orchestrator_does_not_process_already_claimed_job(
    secure_processing_setup,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    first_result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
    )

    assert first_result.claimed is True
    assert first_result.status == "sanitized"
    assert first_result.sanitized_storage_key is not None

    artifact_path = storage.get_sanitized_path(
        first_result.sanitized_storage_key
    )
    assert artifact_path.is_file()

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "processing"

    assert job is not None
    assert job.status == "processing"
    first_attempt_count = job.attempts

    second_result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
    )

    assert second_result.claimed is False
    assert second_result.status == "not_claimed"
    assert second_result.document_id is None
    assert second_result.sanitized_storage_key is None

    db.expire_all()

    document = db.get(Document, document_id)
    job = db.get(DocumentProcessingJob, job_id)

    assert document is not None
    assert document.status == "processing"
    assert document.sanitization_status == "sanitized"

    assert job is not None
    assert job.status == "processing"
    assert job.attempts == first_attempt_count

    assert artifact_path.is_file()


@pytest.mark.integration
def test_secure_orchestrator_reuses_sanitized_artifact_on_indexing_retry(
    secure_processing_setup,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    # First attempt: complete secure sanitization.
    first_result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
    )

    assert first_result.claimed is True
    assert first_result.status == "sanitized"
    assert first_result.sanitized_storage_key is not None

    original_sanitized_key = first_result.sanitized_storage_key
    original_artifact_path = storage.get_sanitized_path(
        original_sanitized_key
    )

    assert original_artifact_path.is_file()

    # Simulate an indexing failure.
    failed_job = fail_document_indexing(
        db,
        processing_job_id=job_id,
    )

    assert failed_job is not None
    assert failed_job.status == "failed"
    assert failed_job.error_code == "INDEXING_FAILED"

    # Schedule the indexing-only retry.
    retry_job = schedule_document_processing_retry(
        db,
        processing_job_id=job_id,
    )

    assert retry_job is not None
    assert retry_job.status == "queued"

    # Make the retry immediately available for this test.
    retry_job.available_at = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    )
    db.commit()

    # Diagnostic: inspect persisted state before the retry claims the job.
    db.refresh(retry_job)

    document_before_retry = db.get(Document, document_id)
    assert document_before_retry is not None

    # The original file must not be validated or processed again.
    original_file_validation_calls = []

    def unexpected_original_file_validation(*args):
        original_file_validation_calls.append(args)

    second_result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
        file_validator=unexpected_original_file_validation,
    )

    assert second_result.claimed is True
    assert second_result.status == "sanitized"
    assert second_result.document_id == document_id

    # No original-file validation should occur on an indexing retry.
    assert original_file_validation_calls == []

    # The same previously validated sanitized artifact must be reused.
    assert second_result.sanitized_storage_key == original_sanitized_key
    assert original_artifact_path.is_file()

    db.refresh(retry_job)

    document = db.get(Document, document_id)

    assert document is not None
    assert document.status == "processing"
    assert document.sanitization_status == "sanitized"
    assert document.sanitized_storage_key == original_sanitized_key

    assert retry_job.status == "processing"
    assert retry_job.attempts == 2

@pytest.mark.integration
def test_secure_orchestrator_never_persists_original_secrets(
    secure_processing_setup,
):
    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]
    original_path = setup["original_path"]

    original_text = (
        "Customer note: ordinary document text. "
        "Password: MySecret123! "
        "OTP: 482731"
    )

    # Replace the fixture's harmless input with synthetic secrets.
    original_path.write_text(
        original_text,
        encoding="utf-8",
    )

    document = db.get(Document, document_id)
    assert document is not None

    document.file_size_bytes = original_path.stat().st_size
    db.commit()

    # Use the real parser, sanitizer and independent validator.
    result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
    )

    assert result.claimed is True
    assert result.status == "sanitized"
    assert result.sanitized_storage_key is not None

    sanitized_path = storage.get_sanitized_path(
        result.sanitized_storage_key
    )

    assert sanitized_path.is_file()

    sanitized_text = sanitized_path.read_text(
        encoding="utf-8",
    )

    # Neither authentication secret may survive in the stored derivative.
    assert "MySecret123!" not in sanitized_text
    assert "482731" not in sanitized_text

    # Confirm that the expected redaction markers are present.
    assert "[REDACTED_PASSWORD]" in sanitized_text
    assert "[REDACTED_OTP]" in sanitized_text

    # Ordinary document text must remain searchable.
    assert "ordinary document text" in sanitized_text

    # The private original remains unchanged in original storage.
    assert original_path.read_text(
        encoding="utf-8",
    ) == original_text

    # Confirm persisted metadata describes the sanitized artifact.
    db.refresh(document)

    assert document.sanitization_status == "sanitized"
    assert document.sanitized_storage_key == result.sanitized_storage_key
    assert document.storage_key != document.sanitized_storage_key

    expected_hash = hashlib.sha256(
        sanitized_text.encode("utf-8")
    ).hexdigest()

    assert document.sanitized_content_sha256 == expected_hash


@pytest.mark.integration
def test_secure_orchestrator_sanitizes_docx_content(
    secure_processing_setup,
):
    from docx import Document as WordDocument

    setup = secure_processing_setup
    db = setup["db"]
    document_id = setup["document_id"]
    job_id = setup["job_id"]
    storage = setup["storage"]

    original_path = setup["original_path"]
    docx_path = original_path.with_suffix(".docx")

    word_document = WordDocument()
    word_document.add_paragraph("Customer account overview.")
    word_document.add_paragraph("Password: DocxSecret123!")

    table = word_document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "OTP"
    table.cell(0, 1).text = "593821"

    word_document.save(docx_path)
    original_path.unlink()

    document = db.get(Document, document_id)
    assert document is not None

    document.original_filename = "secure-processing-test.docx"
    document.storage_key = docx_path.name
    document.content_type = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    document.file_size_bytes = docx_path.stat().st_size
    db.commit()

    result = process_document_securely(
        db,
        processing_job_id=job_id,
        storage=storage,
    )

    assert result.claimed is True
    assert result.status == "sanitized"
    assert result.sanitized_storage_key is not None

    sanitized_path = storage.get_sanitized_path(
        result.sanitized_storage_key
    )
    assert sanitized_path.is_file()

    sanitized_text = sanitized_path.read_text(encoding="utf-8")

    assert "DocxSecret123!" not in sanitized_text
    assert "593821" not in sanitized_text
    assert "[REDACTED_PASSWORD]" in sanitized_text
    assert "[REDACTED_OTP]" in sanitized_text
    assert "Customer account overview" in sanitized_text

    assert docx_path.is_file()
    assert document.storage_key != result.sanitized_storage_key

    db.refresh(document)
    assert document.sanitization_status == "sanitized"
