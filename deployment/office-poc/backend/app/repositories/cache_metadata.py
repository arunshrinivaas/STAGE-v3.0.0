"""PostgreSQL repository for durable generational cache metadata (``platform_cache_metadata``)."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.repositories.base import BaseAsyncRepository
from app.repositories.exceptions import RepositoryIntegrityError, RepositoryQueryError


class CacheMetadataRecord(BaseModel):
    """Typed representation of a row in ``platform_cache_metadata``."""

    model_config = ConfigDict(from_attributes=True)

    namespace: str
    generation: int
    updated_at: datetime


_CACHE_METADATA_COLUMNS = """
    namespace,
    generation,
    updated_at
"""


class CacheMetadataRepository(BaseAsyncRepository):
    """PostgreSQL async repository for ``platform_cache_metadata``.

    All operations execute on the caller-provided ``AsyncSession`` and never
    call ``commit()`` or ``rollback()``, allowing generation increments to
    participate atomically in domain mutation transactions (e.g. ``stage_venues``)
    before post-commit Redis invalidation.
    """

    async def get_metadata(self, *, namespace: str = "venues") -> CacheMetadataRecord | None:
        """Retrieve cache metadata for ``namespace``, or ``None`` if absent."""
        stmt = text(
            f"""
            SELECT {_CACHE_METADATA_COLUMNS}
            FROM platform_cache_metadata
            WHERE namespace = :namespace
            """
        )
        row = await self._fetch_one_mapping(
            stmt,
            {"namespace": namespace},
            operation="get_cache_metadata",
        )
        return CacheMetadataRecord.model_validate(row) if row is not None else None

    async def ensure_initialized(
        self,
        *,
        namespace: str = "venues",
        initial_generation: int = 1,
    ) -> CacheMetadataRecord:
        """Return metadata for ``namespace``, initializing it safely if absent."""
        insert_stmt = text(
            """
            INSERT INTO platform_cache_metadata (namespace, generation)
            VALUES (:namespace, :initial_generation)
            ON CONFLICT (namespace) DO NOTHING
            """
        )
        try:
            await self.session.execute(
                insert_stmt,
                {"namespace": namespace, "initial_generation": initial_generation},
            )
        except IntegrityError as exc:
            raise RepositoryIntegrityError(
                "ensure_cache_metadata_initialized",
                type(exc).__name__,
            ) from exc
        except SQLAlchemyError as exc:
            raise RepositoryQueryError(
                "ensure_cache_metadata_initialized",
                type(exc).__name__,
            ) from exc

        record = await self.get_metadata(namespace=namespace)
        if record is None:
            raise RepositoryQueryError(
                "ensure_cache_metadata_initialized",
                f"Failed to retrieve initialized metadata for namespace '{namespace}'",
            )
        return record

    async def get_generation(self, *, namespace: str = "venues") -> int:
        """Read the current durable generation for ``namespace``, initializing to ``1`` if absent."""
        existing = await self.get_metadata(namespace=namespace)
        if existing is not None:
            return existing.generation
        record = await self.ensure_initialized(namespace=namespace, initial_generation=1)
        return record.generation

    async def increment_generation(self, *, namespace: str = "venues") -> CacheMetadataRecord:
        """Atomically increment the durable generation for ``namespace``.

        If ``namespace`` does not yet exist, initializes it directly to ``2``
        (matching the existing SQLite ``_do_increment_generation`` semantics
        where the initial baseline is ``1``). Under concurrent writers,
        PostgreSQL ``ON CONFLICT (namespace) DO UPDATE`` serializes the row
        update so no increments are lost.
        """
        stmt = text(
            f"""
            INSERT INTO platform_cache_metadata (namespace, generation, updated_at)
            VALUES (:namespace, 2, NOW())
            ON CONFLICT (namespace) DO UPDATE
            SET generation = platform_cache_metadata.generation + 1,
                updated_at = NOW()
            RETURNING {_CACHE_METADATA_COLUMNS}
            """
        )
        try:
            row = await self._fetch_one_mapping(
                stmt,
                {"namespace": namespace},
                operation="increment_cache_generation",
            )
        except RepositoryQueryError:
            raise
        except SQLAlchemyError as exc:
            raise RepositoryQueryError(
                "increment_cache_generation",
                type(exc).__name__,
            ) from exc

        if row is None:
            raise RepositoryQueryError(
                "increment_cache_generation",
                f"Increment did not return metadata row for namespace '{namespace}'",
            )
        return CacheMetadataRecord.model_validate(row)

    async def list_metadata(self, *, limit: int = 100) -> list[CacheMetadataRecord]:
        """List all cache metadata namespaces ordered by ``namespace ASC``."""
        stmt = text(
            f"""
            SELECT {_CACHE_METADATA_COLUMNS}
            FROM platform_cache_metadata
            ORDER BY namespace ASC
            LIMIT :limit
            """
        )
        rows = await self._fetch_all_mappings(
            stmt,
            {"limit": limit},
            operation="list_cache_metadata",
        )
        return [CacheMetadataRecord.model_validate(row) for row in rows]
