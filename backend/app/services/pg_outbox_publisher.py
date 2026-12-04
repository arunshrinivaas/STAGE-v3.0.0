"""PostgreSQL-native Background Transactional Outbox Publisher (Task 18D).

Polls unpublished rows from PostgreSQL ``event_outbox`` using ``OutboxRepository``
(``FOR UPDATE SKIP LOCKED`` with lease expiration), relays to Apache Kafka outside
any database transaction via ``asyncio.to_thread``, and records delivery
confirmation or retry/dead-letter failure in PostgreSQL.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import uuid
from typing import Any, Callable, Optional

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.postgres import get_session_factory
from app.repositories import OutboxEventRecord, OutboxRepository
from app.services.kafka_producer import kafka_producer

logger = logging.getLogger(__name__)


class PgOutboxPublisher:
    """Async PostgreSQL transactional outbox publisher."""

    def __init__(
        self,
        *,
        publisher_id: Optional[str] = None,
        session_factory_provider: Optional[
            Callable[[], Optional[async_sessionmaker[AsyncSession]]]
        ] = None,
        producer: Optional[Any] = None,
    ) -> None:
        hostname = socket.gethostname() if hasattr(socket, "gethostname") else "localhost"
        self.publisher_id = (
            publisher_id or f"pg-pub-{hostname}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        )
        self._session_factory_provider = session_factory_provider or get_session_factory
        self._producer = producer or kafka_producer
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> None:
        """Start the async background outbox publisher task on the active event loop."""
        if self._running:
            return
        factory = self._session_factory_provider()
        if factory is None:
            logger.info(
                "PostgreSQL not configured; PgOutboxPublisher [%s] will not start.",
                self.publisher_id,
            )
            return
        self._stop_event = asyncio.Event()
        self._running = True
        self._task = asyncio.create_task(
            self._run_loop(),
            name=f"stage-pg-outbox-publisher-{self.publisher_id}",
        )
        logger.info(
            "PostgreSQL outbox publisher [%s] started.", self.publisher_id
        )

    async def stop(self, timeout: float = 3.0) -> None:
        """Signal the publisher task to stop and await graceful completion."""
        if not self._running:
            return
        self._running = False
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=timeout)
            except asyncio.TimeoutError:
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None
        logger.info(
            "PostgreSQL outbox publisher [%s] stopped.", self.publisher_id
        )

    async def publish_pending_batch(self, limit: Optional[int] = None) -> int:
        """Claim a batch via SKIP LOCKED, publish to Kafka outside DB tx, and confirm."""
        factory = self._session_factory_provider()
        if factory is None:
            return 0

        batch_size = limit or settings.kafka_outbox_batch_size
        max_retries = getattr(settings, "kafka_outbox_max_attempts", 10)
        claimed_events: list[OutboxEventRecord] = []

        # Step 1: Claim batch in short PostgreSQL transaction (SKIP LOCKED)
        try:
            async with factory() as session:
                repo = OutboxRepository(session)
                claimed_events = await repo.claim_pending_batch(
                    publisher_id=self.publisher_id,
                    limit=batch_size,
                    claim_timeout_seconds=30,
                    max_attempts=max_retries,
                )
                await session.commit()
        except Exception as exc:
            logger.warning(
                "PostgreSQL outbox publisher [%s] failed to claim batch (%s).",
                self.publisher_id,
                type(exc).__name__,
            )
            return 0

        if not claimed_events:
            return 0

        success_count = 0
        # Step 2: Publish to Kafka outside DB transaction
        for ev in claimed_events:
            if self._stop_event is not None and self._stop_event.is_set():
                break

            event_dict = {
                "event_id": ev.event_id,
                "event_type": ev.event_type,
                "aggregate_type": ev.aggregate_type,
                "aggregate_id": ev.aggregate_id,
                "payload": ev.payload,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }

            try:
                await asyncio.to_thread(
                    self._producer.publish_event,
                    event_dict=event_dict,
                    topic=settings.kafka_topic,
                    timeout=3.0,
                )
                # Step 3a: Mark published only after broker delivery confirmation
                async with factory() as session:
                    repo = OutboxRepository(session)
                    marked = await repo.mark_published(
                        event_id=ev.event_id,
                        publisher_id=self.publisher_id,
                    )
                    await session.commit()
                if marked:
                    success_count += 1
            except Exception as exc:
                error_msg = f"{type(exc).__name__}: {str(exc)}"
                logger.warning(
                    "PostgreSQL outbox publisher [%s] failed delivering event %s (%s).",
                    self.publisher_id,
                    ev.event_id,
                    type(exc).__name__,
                )
                try:
                    # Step 3b: Persist retry count / failure or transition to dead_letter
                    async with factory() as session:
                        repo = OutboxRepository(session)
                        await repo.record_failure(
                            event_id=ev.event_id,
                            error_message=error_msg,
                            publisher_id=self.publisher_id,
                            max_attempts=max_retries,
                        )
                        await session.commit()
                except Exception as db_exc:
                    logger.warning(
                        "PostgreSQL outbox publisher [%s] failed recording failure for %s (%s).",
                        self.publisher_id,
                        ev.event_id,
                        type(db_exc).__name__,
                    )

        return success_count

    async def _run_loop(self) -> None:
        poll_interval = settings.kafka_outbox_poll_interval_seconds
        while self._running and (
            self._stop_event is None or not self._stop_event.is_set()
        ):
            try:
                processed = await self.publish_pending_batch()
                wait_time = 0.05 if processed > 0 else poll_interval
            except Exception as exc:
                logger.warning(
                    "PostgreSQL outbox publisher [%s] loop error (%s).",
                    self.publisher_id,
                    type(exc).__name__,
                )
                wait_time = poll_interval

            if self._stop_event is not None:
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=wait_time)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(wait_time)


pg_outbox_publisher = PgOutboxPublisher()
