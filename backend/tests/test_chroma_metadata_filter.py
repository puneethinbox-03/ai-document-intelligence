from app.services.embeddings.embedding_service import embed_texts
from app.services.vectorstore.chroma_service import (
    add_chunks,
    search_chunks,
    get_chunks,
    get_collection,
)


def test_metadata_filter():

    texts = [
        "Python is a programming language.",
        "SQL is used to query databases.",
        "Basketball is a popular sport.",
    ]

    embeddings = embed_texts(texts)

    chunk_ids = [
        "filter-python",
        "filter-sql",
        "filter-basketball",
    ]

    metadatas = [
        {
            "document_id": "document-a",
            "chunk_index": 0,
        },
        {
            "document_id": "document-a",
            "chunk_index": 1,
        },
        {
            "document_id": "document-b",
            "chunk_index": 0,
        },
    ]

    add_chunks(
        chunk_ids=chunk_ids,
        texts=texts,
        embeddings=embeddings,
        metadatas=metadatas,
    )

    query_embedding = embeddings[0]

    result = search_chunks(
        query_embedding=query_embedding,
        n_results=5,
        where={"document_id": "document-a"},
    )

    documents = result["documents"][0]

    print("\nFiltered results:")
    print(documents)

    assert len(documents) == 2


def test_get_chunks_applies_metadata_filter():
    chunk_ids = [
        "get-filter-document-a",
        "get-filter-document-b",
    ]

    texts = [
        "Private document A content.",
        "Private document B content.",
    ]

    embeddings = [
        [0.1] * 1024,
        [0.2] * 1024,
    ]

    metadatas = [
        {
            "document_id": "get-filter-a",
            "chunk_index": 0,
        },
        {
            "document_id": "get-filter-b",
            "chunk_index": 0,
        },
    ]

    collection = get_collection()
    collection.delete(ids=chunk_ids)

    try:
        add_chunks(
            chunk_ids=chunk_ids,
            texts=texts,
            embeddings=embeddings,
            metadatas=metadatas,
        )

        result = get_chunks(
            where={"document_id": "get-filter-a"}
        )

        assert result["ids"] == ["get-filter-document-a"]
        assert result["documents"] == [
            "Private document A content."
        ]
        assert all(
            metadata["document_id"] == "get-filter-a"
            for metadata in result["metadatas"]
        )

    finally:
        collection.delete(ids=chunk_ids)
