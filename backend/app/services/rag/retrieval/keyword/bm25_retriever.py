
from typing import List, Optional

from rank_bm25 import BM25Okapi

from app.services.rag.retrieval.models import RetrievedChunk
from app.services.vectorstore.chroma_service import get_chunks


def _tokenize(text: str) -> List[str]:
    """
    Tokenize text for BM25 retrieval.
    """
    return text.lower().split()


def retrieve_bm25(
    query: str,
    n_results: int = 5,
    where: Optional[dict] = None,
) -> List[RetrievedChunk]:
    """
    Retrieve document chunks using BM25 keyword search.

    Metadata filtering is performed directly by ChromaDB
    before the BM25 index is constructed.
    """

    if not query or not query.strip():
        return []

    if n_results <= 0:
        return []

    # Retrieve only chunks matching the metadata filter.
    chunks = get_chunks(where=where)

    ids = chunks.get("ids", [])
    documents = chunks.get("documents", [])
    metadatas = chunks.get("metadatas", [])

    if not ids or not documents:
        return []

    if not documents:
        return []

    # Tokenize retrieved documents.
    tokenized_documents = [
        _tokenize(document)
        for document in documents
    ]

    # Build BM25 index using only filtered documents.
    bm25 = BM25Okapi(tokenized_documents)

    query_tokens = _tokenize(query)

    scores = bm25.get_scores(query_tokens)

    ranked_indexes = sorted(
        range(len(scores)),
        key=lambda index: scores[index],
        reverse=True,
    )

    results: List[RetrievedChunk] = []

    for index in ranked_indexes[:n_results]:
        results.append(
            RetrievedChunk(
                chunk_id=ids[index],
                text=documents[index],
                metadata=metadatas[index] or {},
                score=float(scores[index]),
            )
        )

    return results
