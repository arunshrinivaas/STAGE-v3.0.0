"""Alembic async migration environment for STAGE v3.0.0 PostgreSQL foundation."""
import asyncio
import os
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# Ensure backend/ is on sys.path so `app.*` imports resolve cleanly
BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.config import get_postgres_database_url  # noqa: E402
from app.pgvector_foundation import PostgresBase  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = PostgresBase.metadata


def get_configured_url() -> str:
    """Resolve DATABASE_URL from application settings; fail clearly if missing."""
    url = get_postgres_database_url()
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not configured. Set DATABASE_URL in environment "
            "before running Alembic PostgreSQL migrations."
        )
    return url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode without opening a live DB connection."""
    url = get_postgres_database_url() or "postgresql+asyncpg://localhost:5432/stage"
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Execute migrations synchronously on an asyncpg-backed connection."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create an async engine from settings and run migrations online."""
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = get_configured_url()

    connectable = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Entrypoint for online async migrations."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
