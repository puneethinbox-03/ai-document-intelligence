from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.services.rag.retrieval.generation_scope import (
    get_active_generation_scope,
)


def test_returns_active_generations_without_document_filter():
    generation_id_1 = uuid4()
    generation_id_2 = uuid4()

    db = Mock()
    db.scalars.return_value.all.return_value = [
        generation_id_1,
        generation_id_2,
    ]

    result = get_active_generation_scope(db)

    assert result.has_active_generations is True
    assert result.generation_ids == (
        str(generation_id_1),
        str(generation_id_2),
    )
    assert result.where == {
        "index_generation_id": {
            "$in": [
                str(generation_id_1),
                str(generation_id_2),
            ]
        }
    }


def test_returns_document_specific_active_generation_scope():
    document_id = uuid4()
    generation_id = uuid4()

    db = Mock()
    db.scalars.return_value.all.return_value = [generation_id]

    result = get_active_generation_scope(
        db,
        document_id=str(document_id),
    )

    assert result.has_active_generations is True
    assert result.where == {
        "$and": [
            {"document_id": str(document_id)},
            {
                "index_generation_id": {
                    "$in": [str(generation_id)]
                }
            },
        ]
    }


def test_returns_empty_scope_when_no_active_generations():
    db = Mock()
    db.scalars.return_value.all.return_value = []

    result = get_active_generation_scope(db)

    assert result.has_active_generations is False
    assert result.generation_ids == ()
    assert result.where is None


def test_rejects_invalid_document_id_before_database_query():
    db = Mock()

    with pytest.raises(ValueError, match="Invalid document ID"):
        get_active_generation_scope(
            db,
            document_id="not-a-uuid",
        )

    db.scalars.assert_not_called()