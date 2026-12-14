"""Repository-layer exceptions for STAGE v3.0.0 PostgreSQL data access."""
from typing import Optional


class RepositoryError(Exception):
    """Base exception for all repository data-access failures."""


class EntityNotFoundError(RepositoryError):
    """Raised when an explicitly required entity does not exist."""

    def __init__(self, entity_type: str, entity_id: str):
        self.entity_type = entity_type
        self.entity_id = entity_id
        super().__init__(f"{entity_type} '{entity_id}' was not found.")


class DatabaseUnavailableError(RepositoryError):
    """Raised when the PostgreSQL session/engine is not configured or unreachable."""


class RepositoryQueryError(RepositoryError):
    """Raised when a parameterized database query fails."""

    def __init__(self, operation: str, detail: Optional[str] = None):
        self.operation = operation
        msg = f"Repository query failed during '{operation}'"
        if detail:
            msg = f"{msg}: {detail}"
        super().__init__(msg)


class DuplicateEntityError(RepositoryError):
    """Raised when a unique constraint is violated; preserves original DB error via __cause__."""

    def __init__(self, entity_type: str, detail: Optional[str] = None):
        self.entity_type = entity_type
        msg = f"Duplicate {entity_type} violates unique constraint"
        if detail:
            msg = f"{msg}: {detail}"
        super().__init__(msg)


class RepositoryIntegrityError(RepositoryError):
    """Raised when a foreign-key or check constraint is violated; preserves __cause__."""

    def __init__(self, operation: str, detail: Optional[str] = None):
        self.operation = operation
        msg = f"Repository integrity constraint failed during '{operation}'"
        if detail:
            msg = f"{msg}: {detail}"
        super().__init__(msg)
