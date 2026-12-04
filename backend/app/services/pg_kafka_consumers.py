"""PostgreSQL-native Kafka Consumer Services (Task 18D).

Implements ``stage-notifications`` and ``stage-analytics`` consumer groups backed
by PostgreSQL repositories (``KafkaConsumerRepository``, ``NotificationRepository``,
``AnalyticsRepository``, ``DeadLetterRepository``) with durable ``processed_events``
idempotency and strict post-commit Kafka offset commits.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_kafka_consumer_groups, settings
from app.postgres import get_session_factory
from app.repositories import (
    AnalyticsRepository,
    BookingsRepository,
    CausesRepository,
    DeadLetterRepository,
    EventsRepository,
    KafkaConsumerRepository,
    NotificationRepository,
)

try:
    from confluent_kafka import Consumer, KafkaError
except ImportError:  # pragma: no cover
    Consumer = None
    KafkaError = None

logger = logging.getLogger(__name__)


async def process_pg_notification_event(
    session: AsyncSession,
    event_dict: Any,
    *,
    group_id: Optional[str] = None,
    worker: Optional["PgKafkaConsumerWorker"] = None,
) -> bool:
    """Idempotently process a domain event for ``stage-notifications`` in PostgreSQL."""
    notif_group, _ = get_kafka_consumer_groups()
    effective_group = group_id or notif_group

    consumer_repo = KafkaConsumerRepository(session)
    dlq_repo = DeadLetterRepository(session)
    notif_repo = NotificationRepository(session)
    bookings_repo = BookingsRepository(session)
    events_repo = EventsRepository(session)
    causes_repo = CausesRepository(session)

    if not isinstance(event_dict, dict):
        await dlq_repo.record_failure(
            consumer_group=effective_group,
            event_id="malformed-payload",
            failure_category="invalid_payload",
            error_message="Event is not a valid JSON dictionary.",
            payload={"raw": str(event_dict)[:500]} if event_dict is not None else None,
        )
        if worker:
            worker.record_failure("invalid_payload")
        return True

    event_id = event_dict.get("event_id")
    if not event_id:
        fail_id = f"missing-event-id-{uuid.uuid4().hex[:6]}"
        await dlq_repo.record_failure(
            consumer_group=effective_group,
            event_id=fail_id,
            failure_category="invalid_payload",
            error_message="Event payload missing required 'event_id' attribute.",
            event_type=event_dict.get("event_type"),
            aggregate_type=event_dict.get("aggregate_type"),
            aggregate_id=event_dict.get("aggregate_id"),
            payload=event_dict,
        )
        if worker:
            worker.record_failure("invalid_payload")
        return True

    if await consumer_repo.is_event_processed(
        consumer_group=effective_group, event_id=event_id
    ):
        if worker:
            worker.record_duplicate()
        return True

    event_type = str(event_dict.get("event_type") or "")
    aggregate_type = str(event_dict.get("aggregate_type") or "")
    aggregate_id = str(event_dict.get("aggregate_id") or "")
    payload = event_dict.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {}

    if event_type in ("booking.created", "booking.cancelled"):
        booking_id = str(payload.get("id") or aggregate_id)
        booking = await bookings_repo.get_by_id(booking_id)
        if booking is None:
            await dlq_repo.record_failure(
                consumer_group=effective_group,
                event_id=event_id,
                failure_category="missing_entity",
                error_message=f"Booking '{booking_id}' not found.",
                event_type=event_type,
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                payload=event_dict,
            )
            await consumer_repo.record_event_processed(
                consumer_group=effective_group, event_id=event_id
            )
            if worker:
                worker.record_failure("missing_entity")
            return True

        event = await events_repo.get_by_id(booking.event_id)
        if event_type == "booking.created":
            if booking.user_id:
                await notif_repo.create_notification(
                    role="audience",
                    recipient_id=booking.user_id,
                    title="Booking Confirmed",
                    message=f"Pass {booking.booking_code} for '{booking.event_title}' is confirmed.",
                    notif_type="booking",
                    source_entity_id=booking.id,
                    source_entity_type="booking",
                    dedup_key=f"booking.created:{booking.user_id}:{booking.id}",
                )
            if event and event.organiser_id:
                await notif_repo.create_notification(
                    role="organiser",
                    recipient_id=event.organiser_id,
                    title="New Attendee Booking",
                    message=(
                        f"Pass {booking.booking_code} reserved by {booking.attendee_name} "
                        f"for '{booking.event_title}'."
                    ),
                    notif_type="booking",
                    source_entity_id=booking.id,
                    source_entity_type="booking",
                    dedup_key=f"booking.created:{event.organiser_id}:{booking.id}",
                )
        else:
            if booking.user_id:
                await notif_repo.create_notification(
                    role="audience",
                    recipient_id=booking.user_id,
                    title="Booking Cancelled",
                    message=f"Booking {booking.booking_code} for '{booking.event_title}' has been cancelled.",
                    notif_type="alert",
                    source_entity_id=booking.id,
                    source_entity_type="booking",
                    dedup_key=f"booking.cancelled:{booking.user_id}:{booking.id}",
                )
            if event and event.organiser_id:
                await notif_repo.create_notification(
                    role="organiser",
                    recipient_id=event.organiser_id,
                    title="Attendee Reservation Cancelled",
                    message=f"Pass {booking.booking_code} for '{booking.event_title}' was cancelled.",
                    notif_type="alert",
                    source_entity_id=booking.id,
                    source_entity_type="booking",
                    dedup_key=f"booking.cancelled:{event.organiser_id}:{booking.id}",
                )

    elif event_type == "contribution.recorded":
        cause_id = str(payload.get("cause_id") or "")
        cause = await causes_repo.get_by_id(cause_id) if cause_id else None
        if cause is None:
            await dlq_repo.record_failure(
                consumer_group=effective_group,
                event_id=event_id,
                failure_category="missing_entity",
                error_message=f"Cause '{cause_id}' not found.",
                event_type=event_type,
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                payload=event_dict,
            )
            await consumer_repo.record_event_processed(
                consumer_group=effective_group, event_id=event_id
            )
            if worker:
                worker.record_failure("missing_entity")
            return True

        if cause.organizer_id:
            impact_amt = payload.get("impact_amount", "0.00")
            await notif_repo.create_notification(
                role="organiser",
                recipient_id=cause.organizer_id,
                title="Cause Contribution Recorded",
                message=f"₹{impact_amt} recorded for '{cause.title}'.",
                notif_type="cause",
                source_entity_id=aggregate_id or cause.id,
                source_entity_type="contribution",
                dedup_key=f"contribution.recorded:{cause.organizer_id}:{event_id}",
            )

    elif event_type in (
        "pass.checked_in",
        "settlement.pending",
        "settlement.completed",
        "settlement.reversed",
        "payment.simulated_transaction",
        "payment.refund_simulated",
        "donation.simulated_transaction",
        "event.created",
        "event.updated",
        "event.cancelled",
        "cause.created",
        "cause.paused",
        "cause.resumed",
        "cause.withdrawn",
    ):
        # Validated domain events acknowledged idempotently without extra fan-out
        pass
    else:
        await dlq_repo.record_failure(
            consumer_group=effective_group,
            event_id=event_id,
            failure_category="unknown_event_type",
            error_message=f"Unrecognized event type '{event_type}'.",
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            payload=event_dict,
        )
        await consumer_repo.record_event_processed(
            consumer_group=effective_group, event_id=event_id
        )
        if worker:
            worker.record_unknown()
        return True

    await consumer_repo.record_event_processed(
        consumer_group=effective_group, event_id=event_id
    )
    if worker:
        worker.record_success()
    return True


async def process_pg_analytics_event(
    session: AsyncSession,
    event_dict: Any,
    *,
    group_id: Optional[str] = None,
    worker: Optional["PgKafkaConsumerWorker"] = None,
) -> bool:
    """Idempotently ingest a domain event for ``stage-analytics`` in PostgreSQL."""
    _, analytics_group = get_kafka_consumer_groups()
    effective_group = group_id or analytics_group

    consumer_repo = KafkaConsumerRepository(session)
    dlq_repo = DeadLetterRepository(session)
    analytics_repo = AnalyticsRepository(session)

    if not isinstance(event_dict, dict):
        await dlq_repo.record_failure(
            consumer_group=effective_group,
            event_id="malformed-payload",
            failure_category="invalid_payload",
            error_message="Event is not a valid JSON dictionary.",
            payload={"raw": str(event_dict)[:500]} if event_dict is not None else None,
        )
        if worker:
            worker.record_failure("invalid_payload")
        return True

    event_id = event_dict.get("event_id")
    if not event_id:
        fail_id = f"missing-event-id-{uuid.uuid4().hex[:6]}"
        await dlq_repo.record_failure(
            consumer_group=effective_group,
            event_id=fail_id,
            failure_category="invalid_payload",
            error_message="Event payload missing required 'event_id' attribute.",
            event_type=event_dict.get("event_type"),
            aggregate_type=event_dict.get("aggregate_type"),
            aggregate_id=event_dict.get("aggregate_id"),
            payload=event_dict,
        )
        if worker:
            worker.record_failure("invalid_payload")
        return True

    if await consumer_repo.is_event_processed(
        consumer_group=effective_group, event_id=event_id
    ):
        if worker:
            worker.record_duplicate()
        return True

    payload = event_dict.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {"value": payload}

    await analytics_repo.record_event(
        event_id=str(event_id),
        event_type=str(event_dict.get("event_type") or ""),
        aggregate_type=str(event_dict.get("aggregate_type") or ""),
        aggregate_id=str(event_dict.get("aggregate_id") or ""),
        payload=payload,
        on_conflict_ignore=True,
    )
    await consumer_repo.record_event_processed(
        consumer_group=effective_group, event_id=str(event_id)
    )
    if worker:
        worker.record_success()
    return True


class PgKafkaConsumerWorker:
    """Async Kafka consumer worker backed by PostgreSQL repositories."""

    def __init__(
        self,
        group_id: str,
        handler_fn: Callable[..., Awaitable[bool]],
        *,
        session_factory_provider: Optional[
            Callable[[], Optional[async_sessionmaker[AsyncSession]]]
        ] = None,
        consumer_factory: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self.group_id = group_id
        self.handler_fn = handler_fn
        self._session_factory_provider = session_factory_provider or get_session_factory
        self._consumer_factory = consumer_factory
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._running = False
        self._consumer: Optional[Any] = None

        self.status = "stopped"
        self.events_processed_count = 0
        self.events_failed_count = 0
        self.unknown_events_count = 0
        self.duplicates_suppressed_count = 0
        self.last_success_at: Optional[str] = None
        self.last_error: Optional[str] = None

    def record_success(self) -> None:
        self.events_processed_count += 1
        self.last_success_at = datetime.now(timezone.utc).isoformat()

    def record_failure(self, category: str = "error", error: Optional[str] = None) -> None:
        del category
        self.events_failed_count += 1
        if error:
            self.last_error = error

    def record_unknown(self) -> None:
        self.unknown_events_count += 1

    def record_duplicate(self) -> None:
        self.duplicates_suppressed_count += 1

    def _build_consumer(self) -> Optional[Any]:
        if self._consumer_factory is not None:
            return self._consumer_factory(self.group_id)
        if Consumer is None:
            return None
        conf = {
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "group.id": self.group_id,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
        }
        return Consumer(conf)

    async def process_raw_message(
        self,
        raw_bytes: bytes,
        *,
        consumer: Optional[Any] = None,
        msg: Optional[Any] = None,
    ) -> bool:
        """Process one Kafka message in a PostgreSQL tx; commit offset strictly after DB commit."""
        factory = self._session_factory_provider()
        if factory is None:
            return False

        try:
            event_dict = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            async with factory() as session:
                try:
                    await DeadLetterRepository(session).record_failure(
                        consumer_group=self.group_id,
                        event_id=f"malformed-{uuid.uuid4().hex[:8]}",
                        failure_category="invalid_payload",
                        error_message=f"Malformed JSON payload: {type(exc).__name__}",
                        payload={"raw": str(raw_bytes)[:500]},
                    )
                    await session.commit()
                except Exception:
                    await session.rollback()
                    return False
            self.record_failure("invalid_payload", error=str(exc))
            if consumer is not None and msg is not None:
                await asyncio.to_thread(consumer.commit, msg, asynchronous=False)
            return True

        committed = False
        async with factory() as session:
            try:
                ok = await self.handler_fn(
                    session, event_dict, group_id=self.group_id, worker=self
                )
                if ok:
                    await session.commit()
                    committed = True
                else:
                    await session.rollback()
            except Exception as exc:
                await session.rollback()
                self.record_failure("processing_exception", error=str(exc))
                logger.warning(
                    "[%s] PostgreSQL consumer failed (%s); offset not committed.",
                    self.group_id,
                    type(exc).__name__,
                )
                return False

        if committed and consumer is not None and msg is not None:
            await asyncio.to_thread(consumer.commit, msg, asynchronous=False)
        return committed

    def start(self) -> None:
        if self._running:
            return
        if self._session_factory_provider() is None:
            return
        self._stop_event = asyncio.Event()
        self._running = True
        self.status = "starting"
        self._task = asyncio.create_task(
            self._run_loop(), name=f"stage-pg-consumer-{self.group_id}"
        )

    async def stop(self, timeout: float = 3.0) -> None:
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
        self.status = "stopped"

    async def _run_loop(self) -> None:
        while self._running and (
            self._stop_event is None or not self._stop_event.is_set()
        ):
            consumer = None
            try:
                consumer = self._build_consumer()
                if consumer is None:
                    self.status = "stopped"
                    return
                self._consumer = consumer
                await asyncio.to_thread(consumer.subscribe, [settings.kafka_topic])
                self.status = "running"

                while self._running and (
                    self._stop_event is None or not self._stop_event.is_set()
                ):
                    msg = await asyncio.to_thread(consumer.poll, 0.5)
                    if msg is None:
                        continue
                    if msg.error():
                        if KafkaError is not None and msg.error().code() == KafkaError._PARTITION_EOF:
                            continue
                        self.last_error = str(msg.error())
                        break
                    await self.process_raw_message(
                        msg.value(), consumer=consumer, msg=msg
                    )
            except Exception as exc:
                self.status = "reconnecting"
                self.last_error = str(exc)
                if self._stop_event is not None:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        pass
            finally:
                if consumer is not None:
                    try:
                        await asyncio.to_thread(consumer.close)
                    except Exception:
                        pass
                self._consumer = None


class PgConsumerManager:
    """Manages PostgreSQL-native ``stage-notifications`` and ``stage-analytics`` workers."""

    def __init__(self) -> None:
        notif_group, analytics_group = get_kafka_consumer_groups()
        self._notif_worker = PgKafkaConsumerWorker(
            f"{notif_group}-pg", process_pg_notification_event
        )
        self._analytics_worker = PgKafkaConsumerWorker(
            f"{analytics_group}-pg", process_pg_analytics_event
        )
        self._running = False

    def get_all_metrics(self) -> Dict[str, Any]:
        return {
            "stage-notifications-pg": {
                "status": self._notif_worker.status,
                "events_processed": self._notif_worker.events_processed_count,
                "events_failed": self._notif_worker.events_failed_count,
                "duplicates_suppressed": self._notif_worker.duplicates_suppressed_count,
            },
            "stage-analytics-pg": {
                "status": self._analytics_worker.status,
                "events_processed": self._analytics_worker.events_processed_count,
                "events_failed": self._analytics_worker.events_failed_count,
                "duplicates_suppressed": self._analytics_worker.duplicates_suppressed_count,
            },
        }

    def start(self) -> None:
        if self._running:
            return
        if get_session_factory() is None:
            return
        self._notif_worker.start()
        self._analytics_worker.start()
        self._running = True
        logger.info("PostgreSQL Kafka consumer workers started.")

    async def stop(self, timeout: float = 3.0) -> None:
        if not self._running:
            return
        await self._notif_worker.stop(timeout=timeout)
        await self._analytics_worker.stop(timeout=timeout)
        self._running = False
        logger.info("PostgreSQL Kafka consumer workers stopped.")


pg_consumer_manager = PgConsumerManager()
