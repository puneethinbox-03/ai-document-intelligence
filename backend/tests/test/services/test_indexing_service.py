from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.models.document import Document
from app.services import indexing_service
from app.models.document_index_generation import DocumentIndexGeneration

@pytest.fixture
def mock_db():
    return MagicMock()


@pytest.fixture
def document():
    return Document(
        id=uuid4(),
        user_id=uuid4(),
        original_filename="report.pdf",
        storage_key="original/report.pdf",
        content_type="application/pdf",
        file_size_bytes=1024,
        status="processing",
        sanitization_status="sanitized",
        sanitized_storage_key="sanitized/report.txt",
        sanitized_content_sha256="a" * 64,
        sanitization_policy_version="1.0",
        sanitization_completed_at=datetime.now(timezone.utc),
        validation_version="validation-v1",
    )


# ---------------------------------------------------------
# Verified sanitized artifact tests
# ---------------------------------------------------------


def test_reads_only_verified_sanitized_artifact(
    mock_db,
    document,
    monkeypatch,
):
    mock_db.get.return_value = document

    read_sanitized = MagicMock(
        return_value="Sanitized document content."
    )

    monkeypatch.setattr(
        indexing_service.document_storage,
        "read_sanitized_content",
        read_sanitized,
    )

    result_document, sanitized_text = (
        indexing_service._read_verified_sanitized_document(
            mock_db,
            document.id,
        )
    )

    assert result_document is document
    assert sanitized_text == "Sanitized document content."

    mock_db.get.assert_called_once_with(
        Document,
        document.id,
    )

    read_sanitized.assert_called_once_with(
        storage_key="sanitized/report.txt",
        expected_sha256="a" * 64,
    )


def test_rejects_invalid_document_id(mock_db):
    with pytest.raises(
        ValueError,
        match="Invalid document ID",
    ):
        indexing_service._read_verified_sanitized_document(
            mock_db,
            "not-a-uuid",
        )

    mock_db.get.assert_not_called()


def test_rejects_missing_document(mock_db):
    mock_db.get.return_value = None

    with pytest.raises(
        ValueError,
        match="unavailable",
    ):
        indexing_service._read_verified_sanitized_document(
            mock_db,
            uuid4(),
        )


def test_rejects_document_not_processing(
    mock_db,
    document,
):
    document.status = "indexed"
    mock_db.get.return_value = document

    with pytest.raises(
        ValueError,
        match="processing state",
    ):
        indexing_service._read_verified_sanitized_document(
            mock_db,
            document.id,
        )


def test_rejects_document_not_sanitized(
    mock_db,
    document,
):
    document.sanitization_status = "validating"
    mock_db.get.return_value = document

    with pytest.raises(
        ValueError,
        match="independent sanitization",
    ):
        indexing_service._read_verified_sanitized_document(
            mock_db,
            document.id,
        )


@pytest.mark.parametrize(
    "field",
    [
        "sanitized_storage_key",
        "sanitized_content_sha256",
        "sanitization_policy_version",
        "sanitization_completed_at",
        "validation_version",
    ],
)
def test_rejects_incomplete_sanitization_metadata(
    mock_db,
    document,
    field,
):
    setattr(document, field, None)
    mock_db.get.return_value = document

    with pytest.raises(
        ValueError,
        match="metadata is incomplete",
    ):
        indexing_service._read_verified_sanitized_document(
            mock_db,
            document.id,
        )


def test_rejects_sanitized_key_equal_to_original_key(
    mock_db,
    document,
):
    document.sanitized_storage_key = document.storage_key
    mock_db.get.return_value = document

    with pytest.raises(
        ValueError,
        match="integrity verification failed",
    ):
        indexing_service._read_verified_sanitized_document(
            mock_db,
            document.id,
        )


def test_propagates_storage_integrity_failure(
    mock_db,
    document,
    monkeypatch,
):
    mock_db.get.return_value = document

    read_sanitized = MagicMock(
        side_effect=ValueError(
            "Sanitized content integrity verification failed."
        )
    )

    monkeypatch.setattr(
        indexing_service.document_storage,
        "read_sanitized_content",
        read_sanitized,
    )

    with pytest.raises(
        ValueError,
        match="integrity verification failed",
    ):
        indexing_service._read_verified_sanitized_document(
            mock_db,
            document.id,
        )


# ---------------------------------------------------------
# Generation-aware indexing test helpers
# ---------------------------------------------------------


def _make_indexing_chunk(
    chunk_index,
    text,
    token_count,
):
    chunk = MagicMock()
    chunk.chunk_index = chunk_index
    chunk.text = text
    chunk.token_count = token_count
    return chunk


def _prepare_generation_indexing(
    document,
    monkeypatch,
    *,
    chunks,
    embeddings=None,
    write_error=None,
):
    db = MagicMock()
    processing_job_id = uuid4()

    # _get_document_for_indexing() retrieves the document.
    # _create_staging_generation() retrieves the previous attempt number.
    db.scalar.side_effect = [
        document,
        None,
    ]

    sanitized_text = "Verified sanitized content."

    monkeypatch.setattr(
        indexing_service,
        "_read_verified_sanitized_document",
        MagicMock(
            return_value=(document, sanitized_text)
        ),
    )

    monkeypatch.setattr(
        indexing_service,
        "chunk_text",
        MagicMock(return_value=chunks),
    )

    embedder = MagicMock(
        return_value=embeddings if embeddings is not None else []
    )

    monkeypatch.setattr(
        indexing_service,
        "embed_texts",
        embedder,
    )

    store_chunks = MagicMock(
        side_effect=write_error
    )

    monkeypatch.setattr(
        indexing_service,
        "add_chunks",
        store_chunks,
    )

    def get_staged_chunks(**kwargs):
        if not store_chunks.called or write_error is not None:
            return {
                "ids": [],
                "documents": [],
                "metadatas": [],
                "embeddings": [],
            }

        stored = store_chunks.call_args.kwargs

        return {
            "ids": stored["chunk_ids"],
            "documents": stored["texts"],
            "metadatas": stored["metadatas"],
            "embeddings": stored["embeddings"],
        }

    get_chunks_mock = MagicMock(
        side_effect=get_staged_chunks
    )

    monkeypatch.setattr(
        indexing_service,
        "get_chunks",
        get_chunks_mock,
    )

    delete_chunks_mock = MagicMock()

    monkeypatch.setattr(
        indexing_service,
        "delete_chunks",
        delete_chunks_mock,
    )

    mark_generation_failed_mock = MagicMock()

    monkeypatch.setattr(
        indexing_service,
        "_mark_generation_failed",
        mark_generation_failed_mock,
    )

    return (
        db,
        processing_job_id,
        embedder,
        store_chunks,
        get_chunks_mock,
        delete_chunks_mock,
        mark_generation_failed_mock,
    )


# ---------------------------------------------------------
# Versioned indexing tests
# ---------------------------------------------------------


def test_indexes_only_verified_sanitized_content(
    document,
    monkeypatch,
):
    chunks = [
        _make_indexing_chunk(
            chunk_index=0,
            text="First sanitized chunk.",
            token_count=7,
        ),
        _make_indexing_chunk(
            chunk_index=1,
            text="Second sanitized chunk.",
            token_count=4,
        ),
    ]

    embeddings = [
        [0.1] * 1024,
        [0.2] * 1024,
    ]

    (
        db,
        processing_job_id,
        embedder,
        store_chunks,
        get_chunks_mock,
        delete_chunks_mock,
        mark_generation_failed_mock,
    ) = _prepare_generation_indexing(
        document,
        monkeypatch,
        chunks=chunks,
        embeddings=embeddings,
    )

    result = indexing_service.index_sanitized_document(
        db=db,
        document_id=document.id,
        processing_job_id=processing_job_id,
    )

    clean_document_id = str(document.id)
    generation_id = str(result.generation_id)

    embedder.assert_called_once_with(
        [
            "First sanitized chunk.",
            "Second sanitized chunk.",
        ]
    )

    store_chunks.assert_called_once()

    stored = store_chunks.call_args.kwargs

    assert stored["texts"] == [
        "First sanitized chunk.",
        "Second sanitized chunk.",
    ]

    assert len(stored["chunk_ids"]) == 2

    assert all(
        generation_id in chunk_id
        for chunk_id in stored["chunk_ids"]
    )

    assert all(
        metadata["document_id"] == clean_document_id
        for metadata in stored["metadatas"]
    )

    assert all(
        metadata["index_generation_id"] == generation_id
        for metadata in stored["metadatas"]
    )

    assert all(
        metadata["user_id"] == str(document.user_id)
        for metadata in stored["metadatas"]
    )

    assert {
        metadata["chunk_index"]
        for metadata in stored["metadatas"]
    } == {0, 1}

    assert get_chunks_mock.called

    generation = db.add.call_args.args[0]

    assert generation.status == "verified"
    assert generation.chunk_count == 2
    assert generation.token_count == 11
    assert generation.verified_at is not None

    assert result.document_id == clean_document_id
    assert result.chunk_count == 2
    assert result.token_count == 11
    assert result.generation_id == generation.id

    delete_chunks_mock.assert_not_called()
    mark_generation_failed_mock.assert_not_called()


def test_empty_sanitized_content_creates_verified_empty_generation(
    document,
    monkeypatch,
):
    (
        db,
        processing_job_id,
        embedder,
        store_chunks,
        get_chunks_mock,
        delete_chunks_mock,
        mark_generation_failed_mock,
    ) = _prepare_generation_indexing(
        document,
        monkeypatch,
        chunks=[],
        embeddings=[],
    )

    result = indexing_service.index_sanitized_document(
        db=db,
        document_id=document.id,
        processing_job_id=processing_job_id,
    )

    embedder.assert_not_called()
    store_chunks.assert_not_called()
    get_chunks_mock.assert_not_called()

    generation = db.add.call_args.args[0]

    assert generation.status == "verified"
    assert generation.chunk_count == 0
    assert generation.token_count == 0
    assert generation.verified_at is not None

    assert result.document_id == str(document.id)
    assert result.chunk_count == 0
    assert result.token_count == 0
    assert result.generation_id == generation.id

    delete_chunks_mock.assert_not_called()
    mark_generation_failed_mock.assert_not_called()


def test_embedding_count_mismatch_does_not_write_generation_chunks(
    document,
    monkeypatch,
):
    chunks = [
        _make_indexing_chunk(
            chunk_index=0,
            text="First sanitized chunk.",
            token_count=3,
        ),
        _make_indexing_chunk(
            chunk_index=1,
            text="Second sanitized chunk.",
            token_count=3,
        ),
    ]

    (
        db,
        processing_job_id,
        embedder,
        store_chunks,
        get_chunks_mock,
        delete_chunks_mock,
        mark_generation_failed_mock,
    ) = _prepare_generation_indexing(
        document,
        monkeypatch,
        chunks=chunks,
        embeddings=[[0.1] * 1024],
    )

    with pytest.raises(
        ValueError,
        match="Embedding count does not match",
    ):
        indexing_service.index_sanitized_document(
            db=db,
            document_id=document.id,
            processing_job_id=processing_job_id,
        )

    store_chunks.assert_not_called()

    generation = db.add.call_args.args[0]

    mark_generation_failed_mock.assert_called_once_with(
        db,
        generation.id,
    )

    assert generation.status == "staging"

    delete_chunks_mock.assert_not_called()


def test_invalid_embedding_dimension_does_not_write_generation_chunks(
    document,
    monkeypatch,
):
    chunks = [
        _make_indexing_chunk(
            chunk_index=0,
            text="Sanitized chunk.",
            token_count=3,
        ),
    ]

    (
        db,
        processing_job_id,
        embedder,
        store_chunks,
        get_chunks_mock,
        delete_chunks_mock,
        mark_generation_failed_mock,
    ) = _prepare_generation_indexing(
        document,
        monkeypatch,
        chunks=chunks,
        embeddings=[[0.1] * 768],
    )

    with pytest.raises(
        ValueError,
        match="Embedding dimension must be 1024",
    ):
        indexing_service.index_sanitized_document(
            db=db,
            document_id=document.id,
            processing_job_id=processing_job_id,
        )

    store_chunks.assert_not_called()

    generation = db.add.call_args.args[0]

    mark_generation_failed_mock.assert_called_once_with(
        db,
        generation.id,
    )

    assert generation.status == "staging"

    delete_chunks_mock.assert_not_called()


def test_cleans_up_only_failed_generation_when_chroma_write_fails(
    document,
    monkeypatch,
):
    chunks = [
        _make_indexing_chunk(
            chunk_index=0,
            text="First sanitized chunk.",
            token_count=3,
        ),
        _make_indexing_chunk(
            chunk_index=1,
            text="Second sanitized chunk.",
            token_count=3,
        ),
    ]

    write_error = RuntimeError(
        "ChromaDB write failed"
    )

    (
        db,
        processing_job_id,
        embedder,
        store_chunks,
        get_chunks_mock,
        delete_chunks_mock,
        mark_generation_failed_mock,
    ) = _prepare_generation_indexing(
        document,
        monkeypatch,
        chunks=chunks,
        embeddings=[
            [0.1] * 1024,
            [0.2] * 1024,
        ],
        write_error=write_error,
    )

    with pytest.raises(
        RuntimeError,
        match="ChromaDB write failed",
    ):
        indexing_service.index_sanitized_document(
            db=db,
            document_id=document.id,
            processing_job_id=processing_job_id,
        )

    store_chunks.assert_called_once()

    generation = db.add.call_args.args[0]

    # Cleanup lookup must be scoped to this generation.
    cleanup_calls = [
        call
        for call in get_chunks_mock.call_args_list
        if call.kwargs.get("where")
    ]

    assert cleanup_calls

    assert cleanup_calls[-1].kwargs["where"] == {
        "index_generation_id": str(generation.id)
    }

    # The cleanup deletes only IDs belonging to this generation.
    delete_chunks_mock.assert_not_called()

    mark_generation_failed_mock.assert_called_once_with(
        db,
        generation.id,
    )

def test_rejects_outdated_sanitization_policy_before_generation_creation(
    document,
    monkeypatch,
):
    document.sanitization_policy_version = "0.9"

    db = MagicMock()
    db.scalar.return_value = document

    reader = MagicMock(
        return_value=(document, "Sanitized content.")
    )

    monkeypatch.setattr(
        indexing_service,
        "_read_verified_sanitized_document",
        reader,
    )

    with pytest.raises(
        ValueError,
        match="outdated sanitization policy",
    ):
        indexing_service.index_sanitized_document(
            db=db,
            document_id=document.id,
            processing_job_id=uuid4(),
        )

    # No staging generation should be created.
    db.add.assert_not_called()

def test_verifies_staged_generation_when_chroma_returns_different_order(
    monkeypatch,
):
    generation_id = uuid4()

    first_id = f"{generation_id}-0"
    second_id = f"{generation_id}-1"

    first_metadata = {
        "chunk_id": first_id,
        "chunk_index": 0,
        "index_generation_id": str(generation_id),
    }

    second_metadata = {
        "chunk_id": second_id,
        "chunk_index": 1,
        "index_generation_id": str(generation_id),
    }

    generation = DocumentIndexGeneration(
        id=generation_id,
        chunk_count=2,
        token_count=10,
    )

    # Simulate ChromaDB returning the second chunk first.
    monkeypatch.setattr(
        indexing_service,
        "get_chunks",
        MagicMock(
            return_value={
                "ids": [second_id, first_id],
                "documents": [
                    "Second sanitized chunk.",
                    "First sanitized chunk.",
                ],
                "metadatas": [
                    second_metadata,
                    first_metadata,
                ],
                "embeddings": [
                    [0.2] * 1024,
                    [0.1] * 1024,
                ],
            }
        ),
    )

    indexing_service._verify_staged_generation(
        generation,
        chunk_ids=[first_id, second_id],
        chunk_texts=[
            "First sanitized chunk.",
            "Second sanitized chunk.",
        ],
        expected_metadatas=[
            first_metadata,
            second_metadata,
        ],
    )