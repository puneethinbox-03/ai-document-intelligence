
from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.models.document import Document
from app.models.document_index_generation import DocumentIndexGeneration
from app.services import index_compatibility_service as compatibility


@pytest.fixture
def mock_db():
    return MagicMock()


@pytest.fixture
def indexed_document():
    return Document(
        id=uuid4(),
        user_id=uuid4(),
        original_filename="report.pdf",
        storage_key="original/report.pdf",
        content_type="application/pdf",
        file_size_bytes=1024,
        status="indexed",
        sanitization_status="sanitized",
        sanitized_storage_key="sanitized/report.txt",
        sanitized_content_sha256="a" * 64,
        sanitization_policy_version="1.0",
        sanitization_completed_at=datetime.now(timezone.utc),
        validation_version="1.0",
        index_compatibility_status="current",
    )


@pytest.fixture
def active_generation(indexed_document):
    return DocumentIndexGeneration(
        id=uuid4(),
        document_id=indexed_document.id,
        attempt_number=1,
        status="active",
        processing_version="secure-ingestion-v1",
        embedding_model_version="BAAI/bge-large-en-v1.5@test-revision",
        chunking_version="chunk-v1-test",
        index_version="chroma-metadata-v1",
        sanitization_policy_version="1.0",
        validation_version="1.0",
        chunk_count=3,
        token_count=100,
        verified_at=datetime.now(timezone.utc),
        activated_at=datetime.now(timezone.utc),
    )


@pytest.fixture
def current_configuration(monkeypatch):
    monkeypatch.setattr(
        compatibility,
        "PROCESSING_VERSION",
        "secure-ingestion-v1",
    )
    monkeypatch.setattr(
        compatibility,
        "_embedding_model_version",
        lambda: "BAAI/bge-large-en-v1.5@test-revision",
    )
    monkeypatch.setattr(
        compatibility,
        "_chunking_version",
        lambda: "chunk-v1-test",
    )
    monkeypatch.setattr(
        compatibility,
        "INDEX_VERSION",
        "chroma-metadata-v1",
    )
    monkeypatch.setattr(
        compatibility,
        "SANITIZATION_POLICY_VERSION",
        "1.0",
    )


def test_matching_active_generation_is_current(
    mock_db,
    indexed_document,
    active_generation,
    current_configuration,
):
    mock_db.scalar.side_effect = [
        indexed_document,
        active_generation,
    ]

    result = compatibility.check_document_index_compatibility(
        mock_db,
        indexed_document.id,
    )

    assert result.status == "current"
    assert result.active_generation_id == str(active_generation.id)
    assert indexed_document.index_compatibility_status == "current"

    assert active_generation.status == "active"
    mock_db.commit.assert_called_once()
    mock_db.rollback.assert_not_called()


@pytest.mark.parametrize(
    "field,new_value",
    [
        ("processing_version", "older-processing-version"),
        ("embedding_model_version", "older-embedding-model"),
        ("chunking_version", "older-chunking-version"),
        ("index_version", "older-index-version"),
        ("sanitization_policy_version", "older-policy-version"),
        ("validation_version", "older-validation-version"),
    ],
)
def test_version_mismatch_requires_reprocessing(
    mock_db,
    indexed_document,
    active_generation,
    current_configuration,
    field,
    new_value,
):
    setattr(active_generation, field, new_value)

    mock_db.scalar.side_effect = [
        indexed_document,
        active_generation,
    ]

    result = compatibility.check_document_index_compatibility(
        mock_db,
        indexed_document.id,
    )

    assert result.status == "requires_reprocessing"
    assert (
        indexed_document.index_compatibility_status
        == "requires_reprocessing"
    )

    # The existing generation remains active.
    assert active_generation.status == "active"

    mock_db.commit.assert_called_once()
    mock_db.rollback.assert_not_called()


def test_missing_active_generation_requires_reprocessing(
    mock_db,
    indexed_document,
    current_configuration,
):
    mock_db.scalar.side_effect = [
        indexed_document,
        None,
    ]

    result = compatibility.check_document_index_compatibility(
        mock_db,
        indexed_document.id,
    )

    assert result.status == "requires_reprocessing"
    assert result.active_generation_id is None
    assert (
        indexed_document.index_compatibility_status
        == "requires_reprocessing"
    )

    mock_db.commit.assert_called_once()


def test_non_indexed_document_is_not_checked(
    mock_db,
    indexed_document,
):
    indexed_document.status = "processing"
    mock_db.scalar.return_value = indexed_document

    result = compatibility.check_document_index_compatibility(
        mock_db,
        indexed_document.id,
    )

    assert result.status == "current"
    assert result.active_generation_id is None
    assert mock_db.scalar.call_count == 1
    mock_db.commit.assert_not_called()


def test_invalid_document_id_is_rejected(mock_db):
    with pytest.raises(ValueError, match="Invalid document ID"):
        compatibility.check_document_index_compatibility(
            mock_db,
            "not-a-uuid",
        )

    mock_db.scalar.assert_not_called()


def test_missing_document_is_rejected(mock_db):
    mock_db.scalar.return_value = None

    with pytest.raises(ValueError, match="unavailable"):
        compatibility.check_document_index_compatibility(
            mock_db,
            uuid4(),
        )

    mock_db.rollback.assert_called_once()
    mock_db.commit.assert_not_called()


def test_database_error_rolls_back(
    mock_db,
    indexed_document,
):
    mock_db.scalar.side_effect = [
        indexed_document,
        RuntimeError("database failure"),
    ]

    with pytest.raises(RuntimeError, match="database failure"):
        compatibility.check_document_index_compatibility(
            mock_db,
            indexed_document.id,
        )

    mock_db.rollback.assert_called_once()
    mock_db.commit.assert_not_called()
