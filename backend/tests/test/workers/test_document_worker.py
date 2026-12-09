
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.workers import document_worker


class FakeDatabaseSession:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_invalid_job_identifier_is_rejected(monkeypatch):
    def unexpected_database_access():
        pytest.fail("Invalid job must not access PostgreSQL")

    monkeypatch.setattr(
        document_worker,
        "SessionLocal",
        unexpected_database_access,
    )

    with pytest.raises(
        document_worker.DocumentWorkerError,
        match="Invalid document-processing job identifier",
    ):
        document_worker.process_document_job("not-a-uuid")


def test_worker_indexes_sanitized_document_and_completes_job(
    monkeypatch,
):
    job_id = uuid4()
    document_id = uuid4()
    db = FakeDatabaseSession()

    indexing_calls = []
    completion_calls = []

    def fake_process_document_securely(
        session,
        *,
        processing_job_id,
    ):
        return SimpleNamespace(
            status="sanitized",
            claimed=True,
            document_id=document_id,
            failure_category=None,
            sanitized_storage_key="internal-key",
        )

    generation_id = uuid4()

    def fake_index_sanitized_document(
        session,
        *,
        document_id,
        processing_job_id,
    ):
        indexing_calls.append((session, document_id))

        return SimpleNamespace(
            document_id=str(document_id),
            generation_id=generation_id,
            chunk_count=12,
            token_count=1500,
        )

    def fake_complete_document_indexing(
        session,
        *,
        processing_job_id,
        generation_id,
    ):
        completion_calls.append(
            (session, processing_job_id, generation_id)
        )
        return SimpleNamespace(id=processing_job_id)

    def unexpected_failure(*args, **kwargs):
        pytest.fail("Successful indexing must not fail")

    def unexpected_retry(*args, **kwargs):
        pytest.fail("Successful indexing must not schedule a retry")

    monkeypatch.setattr(
        document_worker,
        "SessionLocal",
        lambda: db,
    )
    monkeypatch.setattr(
        document_worker,
        "process_document_securely",
        fake_process_document_securely,
    )
    monkeypatch.setattr(
        document_worker,
        "index_sanitized_document",
        fake_index_sanitized_document,
    )
    monkeypatch.setattr(
        document_worker,
        "complete_document_indexing",
        fake_complete_document_indexing,
    )
    monkeypatch.setattr(
        document_worker,
        "fail_document_indexing",
        unexpected_failure,
    )
    monkeypatch.setattr(
        document_worker,
        "schedule_document_processing_retry",
        unexpected_retry,
    )

    result = document_worker.process_document_job(str(job_id))

    assert indexing_calls == [(db, document_id)]
    assert completion_calls == [(db, job_id, generation_id)]

    assert result == {
        "status": "completed",
        "processing_job_id": str(job_id),
        "claimed": True,
        "document_id": str(document_id),
        "chunk_count": 12,
        "token_count": 1500,
    }

    assert "sanitized_storage_key" not in result
    assert db.closed is True


def test_worker_does_not_index_unclaimed_job(monkeypatch):
    job_id = uuid4()
    db = FakeDatabaseSession()

    def unexpected_indexing(*args, **kwargs):
        pytest.fail("Unclaimed job must not be indexed")

    def unexpected_completion(*args, **kwargs):
        pytest.fail("Unclaimed job must not be completed")

    def unexpected_retry(*args, **kwargs):
        pytest.fail("Unclaimed job must not schedule a retry")

    monkeypatch.setattr(
        document_worker,
        "SessionLocal",
        lambda: db,
    )
    monkeypatch.setattr(
        document_worker,
        "process_document_securely",
        lambda session, *, processing_job_id: SimpleNamespace(
            status="not_claimed",
            claimed=False,
            document_id=None,
            failure_category=None,
        ),
    )
    monkeypatch.setattr(
        document_worker,
        "index_sanitized_document",
        unexpected_indexing,
    )
    monkeypatch.setattr(
        document_worker,
        "complete_document_indexing",
        unexpected_completion,
    )
    monkeypatch.setattr(
        document_worker,
        "schedule_document_processing_retry",
        unexpected_retry,
    )

    result = document_worker.process_document_job(str(job_id))

    assert result == {
        "status": "not_claimed",
        "processing_job_id": str(job_id),
        "claimed": False,
    }

    assert db.closed is True


def test_worker_persists_indexing_failure_and_schedules_retry(
    monkeypatch,
):
    job_id = uuid4()
    document_id = uuid4()
    db = FakeDatabaseSession()

    failure_calls = []
    retry_calls = []

    def fake_indexing(session, *, document_id):
        raise RuntimeError("Internal indexing exception")

    def fake_failure_persistence(
        session,
        *,
        processing_job_id,
    ):
        failure_calls.append((session, processing_job_id))
        return SimpleNamespace(id=processing_job_id)

    def fake_retry_scheduler(
        session,
        *,
        processing_job_id,
    ):
        retry_calls.append((session, processing_job_id))
        return SimpleNamespace(id=processing_job_id)

    monkeypatch.setattr(
        document_worker,
        "SessionLocal",
        lambda: db,
    )
    monkeypatch.setattr(
        document_worker,
        "process_document_securely",
        lambda session, *, processing_job_id: SimpleNamespace(
            status="sanitized",
            claimed=True,
            document_id=document_id,
            failure_category=None,
        ),
    )
    monkeypatch.setattr(
        document_worker,
        "index_sanitized_document",
        fake_indexing,
    )
    monkeypatch.setattr(
        document_worker,
        "fail_document_indexing",
        fake_failure_persistence,
    )
    monkeypatch.setattr(
        document_worker,
        "schedule_document_processing_retry",
        fake_retry_scheduler,
    )

    result = document_worker.process_document_job(str(job_id))

    assert failure_calls == [(db, job_id)]
    assert retry_calls == [(db, job_id)]

    assert result == {
        "status": "retry_scheduled",
        "processing_job_id": str(job_id),
        "claimed": True,
        "document_id": str(document_id),
        "failure_category": "INDEXING_FAILED",
    }

    assert db.closed is True


def test_worker_does_not_retry_unpersisted_indexing_failure(
    monkeypatch,
):
    job_id = uuid4()
    document_id = uuid4()
    db = FakeDatabaseSession()

    def fake_indexing(session, *, document_id):
        raise RuntimeError("Internal indexing exception")

    def unexpected_retry(*args, **kwargs):
        pytest.fail(
            "Retry must not be scheduled when indexing failure "
            "was not persisted"
        )

    monkeypatch.setattr(
        document_worker,
        "SessionLocal",
        lambda: db,
    )
    monkeypatch.setattr(
        document_worker,
        "process_document_securely",
        lambda session, *, processing_job_id: SimpleNamespace(
            status="sanitized",
            claimed=True,
            document_id=document_id,
            failure_category=None,
        ),
    )
    monkeypatch.setattr(
        document_worker,
        "index_sanitized_document",
        fake_indexing,
    )
    monkeypatch.setattr(
        document_worker,
        "fail_document_indexing",
        lambda session, *, processing_job_id: None,
    )
    monkeypatch.setattr(
        document_worker,
        "schedule_document_processing_retry",
        unexpected_retry,
    )

    result = document_worker.process_document_job(str(job_id))

    assert result == {
        "status": "indexing_failure_not_persisted",
        "processing_job_id": str(job_id),
        "claimed": True,
        "document_id": str(document_id),
        "failure_category": "INDEXING_FAILED",
    }

    assert db.closed is True


def test_worker_reports_completion_not_persisted(monkeypatch):
    job_id = uuid4()
    document_id = uuid4()
    db = FakeDatabaseSession()

    monkeypatch.setattr(
        document_worker,
        "SessionLocal",
        lambda: db,
    )
    monkeypatch.setattr(
        document_worker,
        "process_document_securely",
        lambda session, *, processing_job_id: SimpleNamespace(
            status="sanitized",
            claimed=True,
            document_id=document_id,
            failure_category=None,
        ),
    )
    monkeypatch.setattr(
        document_worker,
        "index_sanitized_document",
        lambda session, *, document_id, processing_job_id: SimpleNamespace(
            document_id=str(document_id),
            generation_id=uuid4(),
            chunk_count=5,
            token_count=500,
        ),
    )
    monkeypatch.setattr(
        document_worker,
        "complete_document_indexing",
        lambda session, *, processing_job_id, generation_id: None,
    )

    result = document_worker.process_document_job(str(job_id))

    assert result == {
        "status": "indexing_completion_not_persisted",
        "processing_job_id": str(job_id),
        "claimed": True,
        "document_id": str(document_id),
    }

    assert db.closed is True


def test_worker_schedules_retry_for_persisted_processing_failure(
    monkeypatch,
):
    job_id = uuid4()
    document_id = uuid4()
    db = FakeDatabaseSession()
    retry_calls = []

    def fake_retry_scheduler(
        session,
        *,
        processing_job_id,
    ):
        retry_calls.append((session, processing_job_id))
        return SimpleNamespace(id=job_id)

    monkeypatch.setattr(
        document_worker,
        "SessionLocal",
        lambda: db,
    )
    monkeypatch.setattr(
        document_worker,
        "process_document_securely",
        lambda session, *, processing_job_id: SimpleNamespace(
            status="failed",
            claimed=True,
            document_id=document_id,
            failure_category="PROCESSING_FAILED",
        ),
    )
    monkeypatch.setattr(
        document_worker,
        "schedule_document_processing_retry",
        fake_retry_scheduler,
    )

    result = document_worker.process_document_job(str(job_id))

    assert retry_calls == [(db, job_id)]

    assert result == {
        "status": "retry_scheduled",
        "processing_job_id": str(job_id),
        "claimed": True,
        "document_id": str(document_id),
        "failure_category": "PROCESSING_FAILED",
    }

    assert db.closed is True


def test_worker_keeps_failure_when_retry_is_not_eligible(
    monkeypatch,
):
    job_id = uuid4()
    db = FakeDatabaseSession()
    retry_calls = []

    def fake_retry_scheduler(
        session,
        *,
        processing_job_id,
    ):
        retry_calls.append((session, processing_job_id))
        return None

    monkeypatch.setattr(
        document_worker,
        "SessionLocal",
        lambda: db,
    )
    monkeypatch.setattr(
        document_worker,
        "process_document_securely",
        lambda session, *, processing_job_id: SimpleNamespace(
            status="failed",
            claimed=True,
            document_id=None,
            failure_category="SANITIZATION_FAILED",
        ),
    )
    monkeypatch.setattr(
        document_worker,
        "schedule_document_processing_retry",
        fake_retry_scheduler,
    )

    result = document_worker.process_document_job(str(job_id))

    assert retry_calls == [(db, job_id)]
    assert result["status"] == "failed"
    assert result["failure_category"] == "SANITIZATION_FAILED"
    assert db.closed is True


def test_database_session_closes_when_orchestrator_raises(
    monkeypatch,
):
    job_id = uuid4()
    db = FakeDatabaseSession()

    def failing_orchestrator(
        session,
        *,
        processing_job_id,
    ):
        raise RuntimeError("Processing failed")

    monkeypatch.setattr(
        document_worker,
        "SessionLocal",
        lambda: db,
    )
    monkeypatch.setattr(
        document_worker,
        "process_document_securely",
        failing_orchestrator,
    )

    with pytest.raises(
        RuntimeError,
        match="Processing failed",
    ):
        document_worker.process_document_job(str(job_id))

    assert db.closed is True


def test_database_session_closes_when_retry_scheduler_raises(
    monkeypatch,
):
    job_id = uuid4()
    db = FakeDatabaseSession()

    def failing_retry_scheduler(
        session,
        *,
        processing_job_id,
    ):
        raise RuntimeError("Retry scheduling failed")

    monkeypatch.setattr(
        document_worker,
        "SessionLocal",
        lambda: db,
    )
    monkeypatch.setattr(
        document_worker,
        "process_document_securely",
        lambda session, *, processing_job_id: SimpleNamespace(
            status="failed",
            claimed=True,
            document_id=None,
            failure_category="PROCESSING_FAILED",
        ),
    )
    monkeypatch.setattr(
        document_worker,
        "schedule_document_processing_retry",
        failing_retry_scheduler,
    )

    with pytest.raises(
        RuntimeError,
        match="Retry scheduling failed",
    ):
        document_worker.process_document_job(str(job_id))

    assert db.closed is True
