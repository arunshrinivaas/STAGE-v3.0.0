"""Base asynchronous PostgreSQL repository and FastAPI dependency helpers.

Transaction ownership belongs strictly to the caller / FastAPI session
dependency (`app.postgres.get_async_db`). Repositories must never call
`commit()` or `rollback()` directly.
"""
from typing import Any, Callable, Dict, List, Mapping, Optional, Type, TypeVar

from fastapi import Depends
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Executable

from app.postgres import get_async_db
from app.repositories.exceptions import RepositoryQueryError


class BaseAsyncRepository:
    """Base class for typed, parameterized async PostgreSQL repositories."""

    def __init__(self, session: AsyncSession) -> None:
        if session is None:
            raise ValueError("AsyncSession must not be None.")
        self.session = session

    async def _fetch_one_mapping(
        self,
        stmt: Executable,
        params: Optional[Mapping[str, Any]] = None,
        operation: str = "fetch_one",
    ) -> Optional[Dict[str, Any]]:
        """Execute a parameterized query and return a single row as a dict, or None."""
        try:
            result = await self.session.execute(stmt, params or {})
            row = result.mappings().first()
            return dict(row) if row is not None else None
        except SQLAlchemyError as exc:
            raise RepositoryQueryError(operation, type(exc).__name__) from exc

    async def _fetch_all_mappings(
        self,
        stmt: Executable,
        params: Optional[Mapping[str, Any]] = None,
        operation: str = "fetch_all",
    ) -> List[Dict[str, Any]]:
        """Execute a parameterized query and return all rows as dicts."""
        try:
            result = await self.session.execute(stmt, params or {})
            return [dict(r) for r in result.mappings().all()]
        except SQLAlchemyError as exc:
            raise RepositoryQueryError(operation, type(exc).__name__) from exc


T = TypeVar("T", bound=BaseAsyncRepository)


def get_repository(repo_cls: Type[T]) -> Callable[[AsyncSession], T]:
    """FastAPI dependency factory injecting `app.postgres.get_async_db` into `repo_cls`."""

    def _dependency(session: AsyncSession = Depends(get_async_db)) -> T:
        return repo_cls(session)

    return _dependency
