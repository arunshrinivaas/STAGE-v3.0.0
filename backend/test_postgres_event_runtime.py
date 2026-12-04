from __future__ import annotations

import asyncio
from decimal import Decimal
import json
import os
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text

from app import postgres as pg
from app.repositories import (
    AnalyticsRepository,
    BookingCreate,
    BookingsRepository,
    CausesRepository,
    DeadLetterRepository,
    EventsRepository,
    KafkaConsumerRepository,
    NotificationRepository,
    OutboxRepository,
    StageVenuesRepository,
)
from app.services.pg_kafka_consumers import (
    PgConsumerManager,
    PgKafkaConsumerWorker,
    process_pg_analytics_event,
    process_pg_notification_event,
)
from app.services.pg_outbox_publisher import PgOutboxPublisher


def _live_postgres_url() -> str | None:
    return os.environ.get("LIVE_POSTGRES_TEST_URL") or None


def _require_live_postgres_url() -> str:
    url = _live_postgres_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def _unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


@pytest.mark.asyncio
async def test_pg_unavailable_and_lifecycle_start_stop(monkeypatch) -> None:
    monkeypatch.setattr(pg, "_session_factory", None)
    pub = PgOutboxPublisher(session_factory_provider=lambda: None)
    pub.start()
    assert pub.is_running is False
    assert await pub.publish_pending_batch() == 0

    mgr = PgConsumerManager()
    mgr.start()
    assert mgr._running is False


@pytest.mark.asyncio
async def test_live_outbox_publisher_delivery_concurrency_retry_and_recovery() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    ev_ok_1 = _unique_id("evok1")
    ev_ok_2 = _unique_id("evok2")
    ev_fail = _unique_id("evfail")
    ev_recover = _unique_id("evrec")
    all_ids = [ev_ok_1, ev_ok_2, ev_fail, ev_recover]

    try:
        async with factory() as session:
            repo = OutboxRepository(session)
            await repo.record_event(
                event_id=ev_ok_1,
                event_type="booking.created",
                aggregate_type="booking",
                aggregate_id="agg-1",
                payload={"id": "book-1"},
            )
            await repo.record_event(
                event_id=ev_ok_2,
                event_type="contribution.recorded",
                aggregate_type="contribution",
                aggregate_id="agg-2",
                payload={"id": "con-1"},
            )
            await session.commit()

        # 1. Concurrent publisher safety with SKIP LOCKED: 2 publishers race on 2 events
        delivered_ids: list[str] = []
        delivered_agg_keys: list[str] = []

        class _FakeProducer:
            def publish_event(self, *, event_dict, topic, timeout=3.0):
                del topic, timeout
                delivered_ids.append(event_dict["event_id"])
                delivered_agg_keys.append(event_dict["aggregate_id"])
                return True

        pub_a = PgOutboxPublisher(
            publisher_id="pub-a",
            session_factory_provider=lambda: factory,
            producer=_FakeProducer(),
        )
        pub_b = PgOutboxPublisher(
            publisher_id="pub-b",
            session_factory_provider=lambda: factory,
            producer=_FakeProducer(),
        )
        c1, c2 = await asyncio.gather(
            pub_a.publish_pending_batch(limit=10),
            pub_b.publish_pending_batch(limit=10),
        )
        assert c1 + c2 >= 2
        assert len(delivered_ids) == len(set(delivered_ids))
        assert {ev_ok_1, ev_ok_2}.issubset(set(delivered_ids))
        assert {"agg-1", "agg-2"}.issubset(set(delivered_agg_keys))

        async with factory() as session:
            r1 = await OutboxRepository(session).get_by_id(ev_ok_1)
            r2 = await OutboxRepository(session).get_by_id(ev_ok_2)
            assert r1 is not None and r1.status == "published" and r1.published_at is not None
            assert r2 is not None and r2.status == "published" and r2.published_at is not None

        # 2. Failed delivery & retry (Kafka unavailable -> event preserved, attempts incremented)
        async with factory() as session:
            await OutboxRepository(session).record_event(
                event_id=ev_fail,
                event_type="booking.created",
                aggregate_type="booking",
                aggregate_id="agg-fail",
                payload={"id": "book-fail"},
            )
            await session.commit()

        class _FailingProducer:
            def publish_event(self, *, event_dict, topic, timeout=3.0):
                del event_dict, topic, timeout
                raise RuntimeError("Kafka broker unavailable")

        pub_fail = PgOutboxPublisher(
            publisher_id="pub-fail",
            session_factory_provider=lambda: factory,
            producer=_FailingProducer(),
        )
        assert await pub_fail.publish_pending_batch(limit=10) == 0
        async with factory() as session:
            rf = await OutboxRepository(session).get_by_id(ev_fail)
            assert rf is not None
            assert rf.status == "pending"
            assert rf.attempts == 1
            assert "Kafka broker unavailable" in (rf.last_error or "")

        # Mark ev_fail as published or delete so it doesn't interfere with recovery test
        async with factory() as session:
            await session.execute(
                text("DELETE FROM event_outbox WHERE event_id = :id"),
                {"id": ev_fail},
            )
            await session.commit()

        # 3. Interruption & lease-expiry recovery: simulate crashed publisher with expired lease
        async with factory() as session:
            await OutboxRepository(session).record_event(
                event_id=ev_recover,
                event_type="settlement.completed",
                aggregate_type="financial_settlement",
                aggregate_id="agg-rec",
                payload={"settlement_id": "stl-rec"},
            )
            await session.execute(
                text(
                    """
                    UPDATE event_outbox
                    SET claimed_by = 'crashed-pub',
                        claimed_at = NOW() - INTERVAL '120 seconds'
                    WHERE event_id = :id
                    """
                ),
                {"id": ev_recover},
            )
            await session.commit()

        delivered_ids.clear()
        assert await pub_a.publish_pending_batch(limit=10) >= 1
        assert ev_recover in delivered_ids

        # 4. Graceful start() and stop() lifecycle
        pub_a.start()
        assert pub_a.is_running is True
        await pub_a.stop(timeout=2.0)
        assert pub_a.is_running is False
    finally:
        async with factory() as cleanup:
            await cleanup.execute(
                text("DELETE FROM event_outbox WHERE event_id = ANY(:ids)"),
                {"ids": all_ids},
            )
            await cleanup.commit()
        await pg.dispose_postgres_engine()


@pytest.mark.asyncio
async def test_live_kafka_consumers_idempotency_rollback_offset_order_and_dlq() -> None:
    url = _require_live_postgres_url()
    await pg.dispose_postgres_engine()
    pg.init_postgres_engine(database_url=url)
    factory = pg.get_session_factory()
    assert factory is not None

    org_id = _unique_id("org")
    user_id = _unique_id("u")
    venue_id = _unique_id("venue")
    cause_id = _unique_id("cause")
    event_id = _unique_id("evt")
    book_id = _unique_id("book")
    bcode = f"STG-{uuid.uuid4().hex[:6].upper()}-BLR"

    ev_booking = _unique_id("evbk")
    ev_missing = _unique_id("evmiss")
    ev_unknown = _unique_id("evunk")
    notif_group = f"stage-notifications-test-{uuid.uuid4().hex[:6]}"
    analytics_group = f"stage-analytics-test-{uuid.uuid4().hex[:6]}"

    try:
        async with factory() as session:
            for uid, role in ((org_id, "organiser"), (user_id, "audience")):
                await session.execute(
                    text(
                        "INSERT INTO users (id, email, name, role, created_at) VALUES (:id, :email, :name, :role, NOW())"
                    ),
                    {"id": uid, "email": f"{uid}@example.test", "name": uid, "role": role},
                )
            await StageVenuesRepository(session).create_venue(
                venue_id=venue_id,
                name="Venue",
                venue_type="Loft",
                address="100 Plaza",
                neighborhood="Central",
                city="Bengaluru",
                seated_capacity=50,
                standing_capacity=50,
                formatted_capacity="50",
                suitable_categories=["Music"],
                amenities=[],
                host_name="Host",
                host_role="Provider",
                host_policy="Standard",
                image_url="https://example.test/v.jpg",
                provider_id=org_id,
            )
            await CausesRepository(session).create_cause(
                cause_id=cause_id,
                title="Cause",
                tagline="Tag",
                description="Desc",
                target_amount=Decimal("1000.00"),
                organizer_name="Org",
                organizer_type="NGO",
                focus_area="Music",
                image_url="https://example.test/c.jpg",
                organizer_id=org_id,
            )
            await EventsRepository(session).create_event(
                event_id=event_id,
                title="Live Jazz",
                performer_id="p-1",
                performer_name="Aria",
                performer_handle="@aria",
                performer_bio="Bio",
                art_form="Music",
                sub_genre="Jazz",
                date="2026-12-28",
                time_str="19:00",
                date_time_iso="2026-12-28T19:00:00+05:30",
                venue_id=venue_id,
                venue_name="Venue",
                neighborhood="Central",
                city="Bengaluru",
                total_seats=50,
                price_label="₹500",
                image_url="https://example.test/e.jpg",
                description="Desc",
                organiser_id=org_id,
                event_model="model_1_commercial",
                ticketing_type="paid_pass",
            )
            await BookingsRepository(session).create_booking(
                BookingCreate(
                    id=book_id,
                    booking_code=bcode,
                    event_id=event_id,
                    event_title="Live Jazz",
                    event_art_form="Music",
                    event_date="2026-12-28",
                    event_time="19:00",
                    venue_name="Venue",
                    city="Bengaluru",
                    ticket_count=1,
                    total_paid=Decimal("500.00"),
                    attendee_name="Patron",
                    attendee_email="patron@example.test",
                    user_id=user_id,
                )
            )
            await session.commit()

        notif_worker = PgKafkaConsumerWorker(
            notif_group,
            process_pg_notification_event,
            session_factory_provider=lambda: factory,
        )
        analytics_worker = PgKafkaConsumerWorker(
            analytics_group,
            process_pg_analytics_event,
            session_factory_provider=lambda: factory,
        )

        mock_consumer = MagicMock()
        mock_msg = MagicMock()

        booking_event_bytes = json.dumps(
            {
                "event_id": ev_booking,
                "event_type": "booking.created",
                "aggregate_type": "booking",
                "aggregate_id": book_id,
                "payload": {"id": book_id},
            }
        ).encode("utf-8")

        # 1. Process booking.created in both notification and analytics consumers -> offset committed
        assert await notif_worker.process_raw_message(
            booking_event_bytes, consumer=mock_consumer, msg=mock_msg
        )
        assert await analytics_worker.process_raw_message(
            booking_event_bytes, consumer=mock_consumer, msg=mock_msg
        )
        assert mock_consumer.commit.call_count == 2

        # 2. Replay same event_id -> duplicate suppressed, zero duplicate notifications/analytics
        assert await notif_worker.process_raw_message(
            booking_event_bytes, consumer=mock_consumer, msg=mock_msg
        )
        assert await analytics_worker.process_raw_message(
            booking_event_bytes, consumer=mock_consumer, msg=mock_msg
        )
        assert notif_worker.duplicates_suppressed_count == 1
        assert analytics_worker.duplicates_suppressed_count == 1

        async with factory() as session:
            user_notifs = await NotificationRepository(session).list_for_user(
                user_id=user_id, user_role="audience"
            )
            assert len(user_notifs) == 1
            analytics_row = await AnalyticsRepository(session).get_by_event_id(ev_booking)
            assert analytics_row is not None
            assert await KafkaConsumerRepository(session).is_event_processed(
                consumer_group=notif_group, event_id=ev_booking
            )
            assert await KafkaConsumerRepository(session).is_event_processed(
                consumer_group=analytics_group, event_id=ev_booking
            )

        # 3. DB failure -> rollback + Kafka offset MUST NOT be committed
        async def _failing_handler(session, event_dict, *, group_id=None, worker=None):
            del event_dict, group_id, worker
            await AnalyticsRepository(session).record_event(
                event_id=_unique_id("rb"),
                event_type="booking.created",
                aggregate_type="booking",
                aggregate_id=book_id,
                payload={},
            )
            raise RuntimeError("Simulated DB failure")

        failing_worker = PgKafkaConsumerWorker(
            analytics_group,
            _failing_handler,
            session_factory_provider=lambda: factory,
        )
        commit_before = mock_consumer.commit.call_count
        ok = await failing_worker.process_raw_message(
            booking_event_bytes, consumer=mock_consumer, msg=mock_msg
        )
        assert ok is False
        assert mock_consumer.commit.call_count == commit_before

        # 4. Dead-letter handling for missing_entity, unknown_event_type, and malformed JSON
        missing_bytes = json.dumps(
            {
                "event_id": ev_missing,
                "event_type": "booking.created",
                "aggregate_type": "booking",
                "aggregate_id": "nonexistent-book",
                "payload": {"id": "nonexistent-book"},
            }
        ).encode("utf-8")
        unknown_bytes = json.dumps(
            {
                "event_id": ev_unknown,
                "event_type": "unrecognized.event",
                "aggregate_type": "test",
                "aggregate_id": "1",
                "payload": {},
            }
        ).encode("utf-8")

        assert await notif_worker.process_raw_message(
            missing_bytes, consumer=mock_consumer, msg=mock_msg
        )
        assert await notif_worker.process_raw_message(
            unknown_bytes, consumer=mock_consumer, msg=mock_msg
        )
        assert await notif_worker.process_raw_message(
            b"{bad-json", consumer=mock_consumer, msg=mock_msg
        )

        async with factory() as session:
            dlqs = await DeadLetterRepository(session).list_failures(
                consumer_group=notif_group
            )
            cats = {d.failure_category for d in dlqs}
            assert {"missing_entity", "unknown_event_type", "invalid_payload"}.issubset(cats)

        # 5. Graceful PgConsumerManager start/stop when session factory exists
        mgr = PgConsumerManager()
        mgr.start()
        assert mgr._running is True
        await mgr.stop(timeout=2.0)
        assert mgr._running is False
    finally:
        async with factory() as cleanup:
            await cleanup.execute(
                text(
                    "DELETE FROM consumer_dead_letter_events WHERE consumer_group = :g"
                ),
                {"g": notif_group},
            )
            await cleanup.execute(
                text(
                    "DELETE FROM processed_events WHERE consumer_group IN (:g1, :g2)"
                ),
                {"g1": notif_group, "g2": analytics_group},
            )
            await cleanup.execute(
                text("DELETE FROM event_analytics WHERE event_id = :id"),
                {"id": ev_booking},
            )
            await cleanup.execute(
                text("DELETE FROM notifications WHERE recipient_id IN (:u, :o)"),
                {"u": user_id, "o": org_id},
            )
            await cleanup.execute(
                text("DELETE FROM bookings WHERE id = :id"),
                {"id": book_id},
            )
            await cleanup.execute(
                text("DELETE FROM events WHERE id = :id"),
                {"id": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM causes WHERE id = :id"),
                {"id": cause_id},
            )
            await cleanup.execute(
                text("DELETE FROM stage_venues WHERE id = :id"),
                {"id": venue_id},
            )
            await cleanup.execute(
                text("DELETE FROM users WHERE id IN (:u, :o)"),
                {"u": user_id, "o": org_id},
            )
            await cleanup.commit()
        await pg.dispose_postgres_engine()
