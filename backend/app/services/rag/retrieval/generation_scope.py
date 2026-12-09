from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document_index_generation import DocumentIndexGeneration


@dataclass(frozen=True)
class ActiveGenerationScope:
    """
    PostgreSQL-backed scope for retrieving active index generations.

    An empty generation_ids tuple means retrieval must return no results.
    Never interpret an empty scope as permission for unrestricted retrieval.
    """

    generation_ids: tuple[str, ...]
    where: dict[str, Any] | None

    @property
    def has_active_generations(self) -> bool:
        return bool(self.generation_ids)


def get_active_generation_scope(
    db: Session,
    *,
    document_id: str | None = None,
) -> ActiveGenerationScope:
    """
    Resolve active index generations from PostgreSQL.

    Optionally restrict the scope to one document.

    Only generations with status='active' are eligible.
    """

    statement = select(
        DocumentIndexGeneration.id
    ).where(
        DocumentIndexGeneration.status == "active"
    )

    if document_id is not None:
        try:
            parsed_document_id = UUID(document_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid document ID.") from exc

        statement = statement.where(
            DocumentIndexGeneration.document_id
            == parsed_document_id
        )

    generation_ids = tuple(
        str(generation_id)
        for generation_id in db.scalars(statement).all()
    )

    # Fail closed: never create an unrestricted filter when
    # PostgreSQL has no active generations.
    if not generation_ids:
        return ActiveGenerationScope(
            generation_ids=(),
            where=None,
        )

    generation_filter = {
        "index_generation_id": {
            "$in": list(generation_ids),
        }
    }

    if document_id is None:
        where = generation_filter
    else:
        where = {
            "$and": [
                {"document_id": document_id},
                generation_filter,
            ]
        }

    return ActiveGenerationScope(
        generation_ids=generation_ids,
        where=where,
    )