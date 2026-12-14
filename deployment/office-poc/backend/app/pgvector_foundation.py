"""SQLAlchemy 2.x DeclarativeBase and pgvector 384-dim foundation for STAGE v3.0.0.

Matches the existing `sentence-transformers/all-MiniLM-L6-v2` embedding model
(384 dimensions) used in `app/agents/civic_assist/rag.py` without altering
ChromaDB or existing RAG workflows.
"""
from typing import Any
from pgvector.sqlalchemy import Vector
from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIMENSION = 384

POSTGRES_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class PostgresBase(DeclarativeBase):
    """Base declarative class for future PostgreSQL v3.0.0 SQLAlchemy models."""

    metadata = MetaData(naming_convention=POSTGRES_NAMING_CONVENTION)


def create_vector_type(dim: int = EMBEDDING_DIMENSION) -> Vector:
    """Return a pgvector SQLAlchemy column type configured for the target dimension."""
    if not isinstance(dim, int) or dim <= 0:
        raise ValueError(f"Embedding dimension must be a positive integer, got {dim!r}")
    return Vector(dim)


def cosine_distance(column: Any, query_embedding: list[float]) -> Any:
    """Build a pgvector cosine distance expression (`<=>`) for similarity queries."""
    return column.cosine_distance(query_embedding)
