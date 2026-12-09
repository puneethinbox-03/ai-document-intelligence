from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from app.services.rag.relevance.models import RelevanceResult

from app.api import rag as rag_api
from app.core.database import get_db
from app.main import app


@pytest.fixture
def client():
    """Create a test client without connecting to PostgreSQL."""

    mock_db = MagicMock()
    app.dependency_overrides[get_db] = lambda: mock_db

    try:
        with TestClient(app) as test_client:
            yield test_client, mock_db
    finally:
        app.dependency_overrides.clear()


def test_query_uses_active_generation_scope(client):
    test_client, mock_db = client
    generation_id = str(uuid4())

    with (
        patch.object(
            rag_api,
            "get_active_generation_scope",
            return_value=MagicMock(
                has_active_generations=True,
                where={
                    "index_generation_id": {
                        "$in": [generation_id],
                    }
                },
            ),
        ),
        patch.object(rag_api, "_get_llm_provider", return_value=(MagicMock(), "test-model")),
        patch.object(
            rag_api,
            "run_rag_pipeline",
            return_value=MagicMock(
                query="What is in the document?",
                answer="Test answer",
                model="test-model",
                compressed_chunks=[],
                relevance=RelevanceResult(
                    level="high",
                    score=0.9,
                    evidence_count=2,
                    top_rerank_score=0.9,
                ),
                metadata={},
            ),
        ) as mock_pipeline,
    ):
        response = test_client.post(
            "/api/rag/query",
            json={"query": "What is in the document?"},
        )

    assert response.status_code == 200

    mock_pipeline.assert_called_once()
    assert mock_pipeline.call_args.kwargs["where"] == {
        "index_generation_id": {
            "$in": [generation_id],
        }
    }


def test_query_does_not_call_pipeline_without_active_generations(client):
    test_client, _ = client

    with (
        patch.object(
            rag_api,
            "get_active_generation_scope",
            return_value=MagicMock(
                has_active_generations=False,
                where=None,
            ),
        ),
        patch.object(rag_api, "_get_llm_provider") as mock_provider,
        patch.object(rag_api, "run_rag_pipeline") as mock_pipeline,
    ):
        response = test_client.post(
            "/api/rag/query",
            json={"query": "What is in the document?"},
        )

    assert response.status_code == 200
    assert response.json()["sources"] == []
    assert response.json()["model"] == "not_run"
    assert response.json()["metadata"]["retrieval_status"] == "no_active_generations"

    mock_provider.assert_not_called()
    mock_pipeline.assert_not_called()


def test_stream_query_uses_active_generation_scope(client):
    test_client, _ = client
    generation_id = str(uuid4())

    stream_result = MagicMock(
        compressed_chunks=[],
        relevance=RelevanceResult(
            level="high",
            score=0.9,
            evidence_count=2,
            top_rerank_score=0.9,
        ),
        query="Test query",
        model="test-model",
        metadata={},
        token_stream=iter(["Test ", "answer"]),
    )

    with (
        patch.object(
            rag_api,
            "get_active_generation_scope",
            return_value=MagicMock(
                has_active_generations=True,
                where={
                    "index_generation_id": {
                        "$in": [generation_id],
                    }
                },
            ),
        ),
        patch.object(
            rag_api,
            "_get_llm_stream_provider",
            return_value=(MagicMock(), "test-model"),
        ),
        patch.object(
            rag_api,
            "stream_rag_pipeline",
            return_value=stream_result,
        ) as mock_pipeline,
    ):
        response = test_client.post(
            "/api/rag/query/stream",
            json={"query": "Test query"},
        )

    assert response.status_code == 200
    assert "event: sources" in response.text
    assert "event: relevance" in response.text
    assert "event: token" in response.text
    assert "event: complete" in response.text

    mock_pipeline.assert_called_once()
    assert mock_pipeline.call_args.kwargs["where"] == {
        "index_generation_id": {
            "$in": [generation_id],
        }
    }


def test_stream_query_does_not_call_pipeline_without_active_generations(client):
    test_client, _ = client

    with (
        patch.object(
            rag_api,
            "get_active_generation_scope",
            return_value=MagicMock(
                has_active_generations=False,
                where=None,
            ),
        ),
        patch.object(rag_api, "_get_llm_stream_provider") as mock_provider,
        patch.object(rag_api, "stream_rag_pipeline") as mock_pipeline,
    ):
        response = test_client.post(
            "/api/rag/query/stream",
            json={"query": "Test query"},
        )

    assert response.status_code == 200
    assert "event: sources" in response.text
    assert "event: relevance" in response.text
    assert "event: complete" in response.text
    assert "no_active_generations" in response.text

    mock_provider.assert_not_called()
    mock_pipeline.assert_not_called()


def test_query_rejects_invalid_document_id(client):
    test_client, _ = client

    with patch.object(
        rag_api,
        "get_active_generation_scope",
        side_effect=ValueError("Invalid document ID."),
    ):
        response = test_client.post(
            "/api/rag/query",
            json={
                "query": "Test query",
                "document_id": "not-a-uuid",
            },
        )

    assert response.status_code == 422