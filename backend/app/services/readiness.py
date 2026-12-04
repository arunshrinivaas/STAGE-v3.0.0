"""Timeout-bounded, credential-safe runtime readiness diagnostics for STAGE v3.0.0."""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

from app.config import settings
from app.database import get_db_path
from app.postgres import check_postgres_health, is_postgres_configured
from app.services.kafka_consumers import consumer_manager
from app.services.kafka_producer import kafka_producer
from app.services.outbox_publisher import outbox_publisher

try:
    import redis as redis_lib
except ImportError:  # pragma: no cover - optional in minimal test envs
    redis_lib = None

logger = logging.getLogger(__name__)


def _round_ms(start_perf: float) -> float:
    return round((time.perf_counter() - start_perf) * 1000.0, 2)


def _probe_sqlite_sync() -> bool:
    db_path = get_db_path()
    if not db_path or not os.path.exists(db_path):
        return False
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1")
        row = cur.fetchone()
        return bool(row and row[0] == 1)
    finally:
        conn.close()


async def check_sqlite_readiness(timeout_seconds: float = 1.5) -> dict[str, Any]:
    """Read-only SQLite availability check; never writes or exposes paths."""
    start = time.perf_counter()
    try:
        ok = await asyncio.wait_for(asyncio.to_thread(_probe_sqlite_sync), timeout=timeout_seconds)
        return {
            "status": "healthy" if ok else "unhealthy",
            "enabled": True,
            "required": True,
            "duration_ms": _round_ms(start),
        }
    except asyncio.TimeoutError:
        logger.warning("SQLite readiness check timed out.")
        return {
            "status": "timeout",
            "enabled": True,
            "required": True,
            "duration_ms": _round_ms(start),
        }
    except Exception as exc:
        logger.warning("SQLite readiness check failed (%s).", type(exc).__name__)
        return {
            "status": "unhealthy",
            "enabled": True,
            "required": True,
            "duration_ms": _round_ms(start),
        }


async def check_postgres_readiness(timeout_seconds: float = 2.0) -> dict[str, Any]:
    """Read-only PostgreSQL readiness check when DATABASE_URL is configured."""
    start = time.perf_counter()
    if not is_postgres_configured():
        return {
            "status": "disabled",
            "enabled": False,
            "required": False,
            "duration_ms": 0.0,
        }
    try:
        health = await asyncio.wait_for(check_postgres_health(), timeout=timeout_seconds)
        is_healthy = health.get("status") == "healthy"
        return {
            "status": "healthy" if is_healthy else "unhealthy",
            "enabled": True,
            "required": True,
            "pgvector_enabled": bool(health.get("pgvector_enabled", False)),
            "duration_ms": _round_ms(start),
        }
    except asyncio.TimeoutError:
        logger.warning("PostgreSQL readiness check timed out.")
        return {
            "status": "timeout",
            "enabled": True,
            "required": True,
            "pgvector_enabled": False,
            "duration_ms": _round_ms(start),
        }
    except Exception as exc:
        logger.warning("PostgreSQL readiness check failed (%s).", type(exc).__name__)
        return {
            "status": "unhealthy",
            "enabled": True,
            "required": True,
            "pgvector_enabled": False,
            "duration_ms": _round_ms(start),
        }


def _probe_redis_sync(timeout_seconds: float) -> bool:
    if redis_lib is None:
        return False
    client = redis_lib.Redis.from_url(
        settings.redis_url,
        socket_timeout=timeout_seconds,
        socket_connect_timeout=timeout_seconds,
        decode_responses=True,
    )
    try:
        return bool(client.ping())
    finally:
        try:
            client.close()
        except Exception:
            pass


async def check_redis_readiness(timeout_seconds: float = 1.5) -> dict[str, Any]:
    """Timeout-bounded Redis ping check; non-fatal unless REDIS_REQUIRED=true."""
    start = time.perf_counter()
    enabled = bool((settings.redis_url or "").strip()) and redis_lib is not None
    required = bool(settings.redis_required)
    if not enabled:
        return {
            "status": "disabled",
            "enabled": False,
            "required": False,
            "duration_ms": 0.0,
        }
    try:
        ok = await asyncio.wait_for(
            asyncio.to_thread(_probe_redis_sync, timeout_seconds),
            timeout=timeout_seconds,
        )
        return {
            "status": "healthy" if ok else "unhealthy",
            "enabled": True,
            "required": required,
            "duration_ms": _round_ms(start),
        }
    except asyncio.TimeoutError:
        logger.warning("Redis readiness check timed out.")
        return {
            "status": "timeout",
            "enabled": True,
            "required": required,
            "duration_ms": _round_ms(start),
        }
    except Exception as exc:
        logger.warning("Redis readiness check failed (%s).", type(exc).__name__)
        return {
            "status": "unhealthy",
            "enabled": True,
            "required": required,
            "duration_ms": _round_ms(start),
        }


async def check_kafka_readiness(timeout_seconds: float = 1.5) -> dict[str, Any]:
    """Timeout-bounded Kafka broker and worker readiness check."""
    start = time.perf_counter()
    enabled = bool(settings.kafka_enabled)
    required = bool(settings.kafka_required)
    if not enabled:
        return {
            "status": "disabled",
            "enabled": False,
            "required": False,
            "duration_ms": 0.0,
        }
    try:
        connected = await asyncio.wait_for(
            asyncio.to_thread(kafka_producer.is_connected, timeout_seconds),
            timeout=timeout_seconds,
        )
        publisher_running = bool(outbox_publisher.is_running)
        notif_worker = consumer_manager.get_worker("stage-notifications")
        analytics_worker = consumer_manager.get_worker("stage-analytics")
        consumers_running = bool(
            notif_worker is not None
            and analytics_worker is not None
            and notif_worker.status != "stopped"
            and analytics_worker.status != "stopped"
        )
        healthy = bool(connected)
        return {
            "status": "healthy" if healthy else "unhealthy",
            "enabled": True,
            "required": required,
            "publisher_running": publisher_running,
            "consumers_active": consumers_running,
            "duration_ms": _round_ms(start),
        }
    except asyncio.TimeoutError:
        logger.warning("Kafka readiness check timed out.")
        return {
            "status": "timeout",
            "enabled": True,
            "required": required,
            "duration_ms": _round_ms(start),
        }
    except Exception as exc:
        logger.warning("Kafka readiness check failed (%s).", type(exc).__name__)
        return {
            "status": "unhealthy",
            "enabled": True,
            "required": required,
            "duration_ms": _round_ms(start),
        }


async def evaluate_runtime_readiness(timeout_seconds: float = 2.0) -> dict[str, Any]:
    """Evaluate all runtime dependencies concurrently and return a safe diagnostic payload."""
    overall_start = time.perf_counter()
    sqlite_res, pg_res, redis_res, kafka_res = await asyncio.gather(
        check_sqlite_readiness(timeout_seconds=timeout_seconds),
        check_postgres_readiness(timeout_seconds=timeout_seconds),
        check_redis_readiness(timeout_seconds=timeout_seconds),
        check_kafka_readiness(timeout_seconds=timeout_seconds),
    )

    dependencies = {
        "sqlite": sqlite_res,
        "postgres": pg_res,
        "redis": redis_res,
        "kafka": kafka_res,
    }
    ready = all(
        dep["status"] == "healthy"
        for dep in dependencies.values()
        if dep.get("enabled") and dep.get("required")
    )
    return {
        "status": "ready" if ready else "not_ready",
        "ready": ready,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "duration_ms": _round_ms(overall_start),
        "dependencies": dependencies,
    }
