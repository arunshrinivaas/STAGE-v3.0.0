"""Isolated PostgreSQL 16 + pgvector async connection layer for STAGE v3.0.0.

Preserves existing SQLite database.py and get_db() behavior; PostgreSQL remains
optional unless DATABASE_URL is explicitly configured.
"""
import logging
from typing import Any, AsyncGenerator, Dict, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_postgres_database_url, mask_database_url, settings

logger = logging.getLogger(__name__)

_engine: Optional[AsyncEngine] = None
_session_factory: Optional[async_sessionmaker[AsyncSession]] = None


def is_postgres_configured(explicit_url: Optional[str] = None) -> bool:
    """Return True if a PostgreSQL DATABASE_URL is configured."""
    return get_postgres_database_url(explicit_url=explicit_url) is not None


def create_postgres_engine(
    database_url: Optional[str] = None,
    pool_size: Optional[int] = None,
    max_overflow: Optional[int] = None,
    pool_timeout: Optional[float] = None,
    pool_recycle: Optional[int] = None,
    echo: bool = False,
) -> Optional[AsyncEngine]:
    """Construct a SQLAlchemy AsyncEngine for PostgreSQL, or return None if unconfigured."""
    url = get_postgres_database_url(explicit_url=database_url)
    if not url:
        return None

    return create_async_engine(
        url,
        pool_size=pool_size if pool_size is not None else settings.pg_pool_size,
        max_overflow=max_overflow if max_overflow is not None else settings.pg_max_overflow,
        pool_timeout=pool_timeout if pool_timeout is not None else settings.pg_pool_timeout,
        pool_recycle=pool_recycle if pool_recycle is not None else settings.pg_pool_recycle,
        pool_pre_ping=True,
        echo=echo,
    )


def create_postgres_session_factory(
    engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """Construct an async_sessionmaker bound to the given AsyncEngine."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


def init_postgres_engine(
    database_url: Optional[str] = None,
    echo: bool = False,
) -> Optional[AsyncEngine]:
    """Initialize the module-level PostgreSQL AsyncEngine and session factory if configured."""
    global _engine, _session_factory
    if _engine is not None:
        return _engine

    url = get_postgres_database_url(explicit_url=database_url)
    if not url:
        logger.info("PostgreSQL DATABASE_URL not configured; continuing with SQLite-only mode.")
        return None

    engine = create_postgres_engine(database_url=url, echo=echo)
    if engine is None:
        return None

    _engine = engine
    _session_factory = create_postgres_session_factory(engine)
    logger.info("Initialized PostgreSQL AsyncEngine (%s).", mask_database_url(url))
    return _engine


def get_postgres_engine() -> Optional[AsyncEngine]:
    """Return the active PostgreSQL AsyncEngine, or None if not initialized."""
    return _engine


def get_session_factory() -> Optional[async_sessionmaker[AsyncSession]]:
    """Return the active async_sessionmaker, or None if not initialized."""
    return _session_factory


async def get_async_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI async dependency yielding a PostgreSQL AsyncSession."""
    if _session_factory is None:
        raise RuntimeError(
            "PostgreSQL async session factory is not initialized. "
            "Configure DATABASE_URL and call init_postgres_engine() first."
        )
    async with _session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def dispose_postgres_engine() -> None:
    """Dispose the active PostgreSQL AsyncEngine and clear module state."""
    global _engine, _session_factory
    if _engine is not None:
        try:
            await _engine.dispose()
            logger.info("Disposed PostgreSQL AsyncEngine.")
        finally:
            _engine = None
            _session_factory = None


async def check_postgres_health() -> Dict[str, Any]:
    """Execute a lightweight connectivity and pgvector extension health check."""
    if _engine is None:
        return {
            "status": "not_configured" if not is_postgres_configured() else "not_initialized",
            "enabled": False,
            "pgvector_enabled": False,
        }

    try:
        async with _engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            ext_res = await conn.execute(
                text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
            )
            pgvector_enabled = bool(ext_res.scalar())
        return {
            "status": "healthy",
            "enabled": True,
            "pgvector_enabled": pgvector_enabled,
        }
    except Exception as exc:
        logger.warning("PostgreSQL health check failed (%s).", type(exc).__name__)
        return {
            "status": "unhealthy",
            "enabled": True,
            "pgvector_enabled": False,
            "error": type(exc).__name__,
        }
