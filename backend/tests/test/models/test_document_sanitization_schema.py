from datetime import datetime, timezone
import uuid

import pytest
from sqlalchemy import CheckConstraint, UniqueConstraint, delete
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.models.document import Document
from app.models.user import User


# ------------------------------------------------------------
# Model-level schema tests
# ------------------------------------------------------------

def test_sanitization_columns_exist():
    expected = {
        "sanitization_status",
        "sanitized_storage_key",
        "sanitized_content_sha256",
        "sanitization_policy_version",
        "sanitization_completed_at",
        "validation_version",
        "processing_version",
        "embedding_model_version",
        "chunking_version",
        "index_version",
        "sanitization_failure_category",
    }

    assert expected.issubset(set(Document.__table__.columns.keys()))


def test_sanitization_status_defaults_to_pending():
    column = Document.__table__.c.sanitization_status

    assert column.nullable is False
    assert column.default.arg == "pending"
    assert column.server_default is not None


def test_sanitization_check_constraints_exist():
    constraints = {
        constraint.name: constraint
        for constraint in Document.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }

    expected = {
        "ck_documents_sanitization_status_valid",
        "ck_documents_sanitized_artifact_complete",
        "ck_documents_sanitized_storage_key_distinct",
    }

    assert expected.issubset(constraints.keys())


def test_sanitized_storage_key_is_unique():
    constraints = {
        constraint.name: constraint
        for constraint in Document.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    }

    constraint = constraints["uq_documents_sanitized_storage_key"]

    assert [column.name for column in constraint.columns] == [
        "sanitized_storage_key"
    ]


def test_sanitization_status_index_exists():
    indexes = {
        index.name: index
        for index in Document.__table__.indexes
    }

    index = indexes["ix_documents_sanitization_status"]

    assert [column.name for column in index.columns] == [
        "sanitization_status"
    ]


# ------------------------------------------------------------
# Isolated PostgreSQL integration fixture
# ------------------------------------------------------------

@pytest.fixture
def sanitization_test_owner():
    """
    Create an isolated PostgreSQL user for sanitization tests.

    Only records belonging to this test user are deleted.
    """

    db = SessionLocal()
    owner_id = None

    unique_value = uuid.uuid4().hex
    email = f"sanitization-test-{unique_value}@example.test"

    try:
        user = User(
            email=email,
            email_normalized=email,
            password_hash="integration-test-placeholder",
            display_name="Sanitization Integration Test",
        )

        db.add(user)
        db.commit()

        owner_id = user.id

        yield {
            "db": db,
            "owner_id": owner_id,
        }

    finally:
        db.rollback()

        if owner_id is not None:
            try:
                db.execute(
                    delete(Document).where(
                        Document.user_id == owner_id
                    )
                )

                db.execute(
                    delete(User).where(
                        User.id == owner_id
                    )
                )

                db.commit()

            except Exception:
                db.rollback()
                raise

        db.close()


def make_document(owner_id, **overrides):
    """Build a document with unique test-only storage identifiers."""

    values = {
        "user_id": owner_id,
        "original_filename": "sanitization-test.pdf",
        "storage_key": (
            f"sanitization-tests/original-{uuid.uuid4().hex}.pdf"
        ),
        "content_type": "application/pdf",
        "file_size_bytes": 100,
        "status": "uploaded",
    }

    values.update(overrides)

    return Document(**values)


def valid_sanitized_metadata(storage_key=None):
    """Return metadata satisfying the sanitized-artifact constraint."""

    return {
        "sanitization_status": "sanitized",
        "sanitized_storage_key": (
            storage_key
            or f"sanitization-tests/sanitized-{uuid.uuid4().hex}.pdf"
        ),
        "sanitized_content_sha256": "a" * 64,
        "sanitization_policy_version": "policy-v1",
        "sanitization_completed_at": datetime.now(timezone.utc),
        "validation_version": "validator-v1",
    }


# ------------------------------------------------------------
# Actual PostgreSQL constraint enforcement tests
# ------------------------------------------------------------

@pytest.mark.integration
def test_postgres_defaults_sanitization_status_to_pending(
    sanitization_test_owner,
):
    db = sanitization_test_owner["db"]
    owner_id = sanitization_test_owner["owner_id"]

    document = make_document(owner_id)

    db.add(document)
    db.commit()
    db.refresh(document)

    assert document.sanitization_status == "pending"


@pytest.mark.integration
def test_postgres_rejects_invalid_sanitization_status(
    sanitization_test_owner,
):
    db = sanitization_test_owner["db"]
    owner_id = sanitization_test_owner["owner_id"]

    document = make_document(
        owner_id,
        sanitization_status="unapproved_state",
    )

    db.add(document)

    with pytest.raises(IntegrityError):
        db.commit()

    db.rollback()


@pytest.mark.integration
def test_postgres_rejects_incomplete_sanitized_artifact(
    sanitization_test_owner,
):
    db = sanitization_test_owner["db"]
    owner_id = sanitization_test_owner["owner_id"]

    document = make_document(
        owner_id,
        sanitization_status="sanitized",
        sanitized_storage_key="sanitization-tests/incomplete.pdf",
    )

    db.add(document)

    with pytest.raises(IntegrityError):
        db.commit()

    db.rollback()


@pytest.mark.integration
def test_postgres_rejects_sanitized_key_equal_to_original_key(
    sanitization_test_owner,
):
    db = sanitization_test_owner["db"]
    owner_id = sanitization_test_owner["owner_id"]

    original_key = (
        f"sanitization-tests/same-key-{uuid.uuid4().hex}.pdf"
    )

    metadata = valid_sanitized_metadata(original_key)

    document = make_document(
        owner_id,
        storage_key=original_key,
        **metadata,
    )

    db.add(document)

    with pytest.raises(IntegrityError):
        db.commit()

    db.rollback()


@pytest.mark.integration
def test_postgres_rejects_duplicate_sanitized_storage_keys(
    sanitization_test_owner,
):
    db = sanitization_test_owner["db"]
    owner_id = sanitization_test_owner["owner_id"]

    shared_key = (
        f"sanitization-tests/shared-{uuid.uuid4().hex}.pdf"
    )

    first = make_document(
        owner_id,
        **valid_sanitized_metadata(shared_key),
    )

    db.add(first)
    db.commit()

    second = make_document(
        owner_id,
        **valid_sanitized_metadata(shared_key),
    )

    db.add(second)

    with pytest.raises(IntegrityError):
        db.commit()

    db.rollback()


@pytest.mark.integration
def test_postgres_accepts_complete_sanitized_artifact(
    sanitization_test_owner,
):
    db = sanitization_test_owner["db"]
    owner_id = sanitization_test_owner["owner_id"]

    document = make_document(
        owner_id,
        **valid_sanitized_metadata(),
    )

    db.add(document)
    db.commit()
    db.refresh(document)

    assert document.sanitization_status == "sanitized"
    assert document.sanitized_storage_key is not None
    assert document.sanitized_content_sha256 == "a" * 64
    assert document.sanitization_policy_version == "policy-v1"
    assert document.sanitization_completed_at is not None
    assert document.validation_version == "validator-v1"
