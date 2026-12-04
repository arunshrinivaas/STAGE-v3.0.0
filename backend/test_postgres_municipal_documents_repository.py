from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
import os
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.repositories import (
    CausesRepository,
    DuplicateEntityError,
    EventsRepository,
    MunicipalDocumentRecord,
    MunicipalDocumentsRepository,
    MunicipalDocumentUpdate,
    OutboxRepository,
    RepositoryIntegrityError,
    RepositoryQueryError,
    StageVenuesRepository,
)


def _create_postgres_engine(url: str):
    return create_async_engine(url, pool_pre_ping=True)


def _create_postgres_session_factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@asynccontextmanager
async def _session_scope(factory):
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def _live_postgres_url() -> str | None:
    return os.environ.get("LIVE_POSTGRES_TEST_URL") or None


def _require_live_postgres_url() -> str:
    url = _live_postgres_url()
    if not url:
        pytest.skip("LIVE_POSTGRES_TEST_URL is not set; skipping live PostgreSQL tests.")
    return url


def _make_fake_session() -> AsyncMock:
    session = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


def _unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _sample_structured_data(event_title: str = "Civic Evening") -> dict:
    return {
        "event_title": event_title,
        "authority": "Municipal Corporation",
        "expected_attendance": 250,
        "sound_equipment": ["2x PA speakers", "1x mixer"],
        "nested": {"compliance": True, "zones": ["A", "B"]},
    }


def _sample_validation_report(score: int = 96) -> dict:
    return {
        "is_valid": True,
        "score": score,
        "warnings": [],
        "checks": {"venue_present": True, "dates_present": True},
    }


def _sample_rag_sources() -> list[dict]:
    return [
        {"doc_id": "guide-1", "title": "Noise Ordinance 2026", "score": 0.91},
        {"doc_id": "guide-2", "title": "Public Assembly Circular", "score": 0.87},
    ]


# ---------------------------------------------------------------------------
# Unit tests (no live database required)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unit_create_document_does_not_commit_or_rollback() -> None:
    session = _make_fake_session()
    now = datetime.now(timezone.utc)
    fake_row = {
        "id": "doc-1",
        "cause_id": None,
        "event_id": None,
        "venue_id": None,
        "organiser_id": "org-1",
        "title": "Intimation Letter",
        "status": "Draft",
        "version": 1,
        "structured_data_json": _sample_structured_data(),
        "rendered_text": "To the Commissioner,\nSubject: Civic Evening",
        "validation_report_json": _sample_validation_report(),
        "rag_sources_json": _sample_rag_sources(),
        "generation_mode": "deterministic_template",
        "model_used": None,
        "reviewed_by": None,
        "reviewed_at": None,
        "submitted_at": None,
        "status_history_json": [{"status": "Draft", "at": now.isoformat()}],
        "created_at": now,
        "updated_at": now,
    }
    mock_result = MagicMock()
    mock_result.mappings.return_value.first.return_value = fake_row
    session.execute = AsyncMock(return_value=mock_result)

    repo = MunicipalDocumentsRepository(session)
    record = await repo.create_document(
        document_id="doc-1",
        organiser_id="org-1",
        title="Intimation Letter",
        structured_data_json=_sample_structured_data(),
        rendered_text="To the Commissioner,\nSubject: Civic Evening",
        validation_report_json=_sample_validation_report(),
        rag_sources_json=_sample_rag_sources(),
    )

    assert isinstance(record, MunicipalDocumentRecord)
    assert record.id == "doc-1"
    assert record.version == 1
    assert record.status == "Draft"
    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_unit_translates_duplicate_and_fk_integrity_errors() -> None:
    session = _make_fake_session()
    repo = MunicipalDocumentsRepository(session)

    orig_unique = Exception("unique violation")
    orig_unique.pgcode = "23505"
    session.execute = AsyncMock(
        side_effect=IntegrityError("INSERT", {}, orig_unique)
    )
    with pytest.raises(DuplicateEntityError):
        await repo.create_document(
            organiser_id="org-1",
            title="Dup",
            structured_data_json={},
            rendered_text="text",
            validation_report_json={},
            rag_sources_json=[],
        )

    orig_fk = Exception("foreign key violation")
    orig_fk.pgcode = "23503"
    session.execute = AsyncMock(
        side_effect=IntegrityError("INSERT", {}, orig_fk)
    )
    with pytest.raises(RepositoryIntegrityError):
        await repo.create_document(
            organiser_id="missing-org",
            title="FK",
            structured_data_json={},
            rendered_text="text",
            validation_report_json={},
            rag_sources_json=[],
        )

    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_unit_translates_operational_error_to_query_error() -> None:
    session = _make_fake_session()
    session.execute = AsyncMock(
        side_effect=OperationalError("SELECT", {}, Exception("connection lost"))
    )
    repo = MunicipalDocumentsRepository(session)
    with pytest.raises(RepositoryQueryError):
        await repo.get_by_id("doc-1")
    session.commit.assert_not_awaited()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_unit_validation_guards() -> None:
    session = _make_fake_session()
    repo = MunicipalDocumentsRepository(session)

    with pytest.raises(ValueError, match="Invalid municipal document status"):
        await repo.create_document(
            organiser_id="org-1",
            title="Bad Status",
            structured_data_json={},
            rendered_text="text",
            validation_report_json={},
            rag_sources_json=[],
            status="Unknown",  # type: ignore[arg-type]
        )

    with pytest.raises(
        ValueError, match="structured_data_json is NOT NULL and cannot be cleared to None"
    ):
        await repo.update_document(
            document_id="doc-1",
            updates=MunicipalDocumentUpdate(structured_data_json=None),
        )

    with pytest.raises(
        ValueError, match="validation_report_json is NOT NULL and cannot be cleared to None"
    ):
        await repo.update_document(
            document_id="doc-1",
            updates=MunicipalDocumentUpdate(validation_report_json=None),
        )

    with pytest.raises(
        ValueError, match="rag_sources_json is NOT NULL and cannot be cleared to None"
    ):
        await repo.update_document(
            document_id="doc-1",
            updates=MunicipalDocumentUpdate(rag_sources_json=None),
        )

    with pytest.raises(ValueError, match="version is NOT NULL and cannot be cleared to None"):
        await repo.update_document(
            document_id="doc-1",
            updates=MunicipalDocumentUpdate(version=None),
        )


# ---------------------------------------------------------------------------
# Live PostgreSQL tests against stage_v3_mig_test
# ---------------------------------------------------------------------------


async def _seed_user(session: AsyncSession, user_id: str, email_prefix: str = "org") -> None:
    await session.execute(
        text(
            """
            INSERT INTO users (id, email, name, role, created_at)
            VALUES (:id, :email, :name, 'organiser', NOW())
            """
        ),
        {
            "id": user_id,
            "email": f"{email_prefix}-{user_id}@example.test",
            "name": f"Test User {user_id}",
        },
    )


async def _seed_venue(session: AsyncSession, venue_id: str, organiser_id: str) -> None:
    v_repo = StageVenuesRepository(session)
    await v_repo.create_venue(
        venue_id=venue_id,
        name=f"Venue {venue_id}",
        venue_type="Loft",
        address="100 Civic Plaza",
        neighborhood="Central",
        city="Bengaluru",
        seated_capacity=100,
        standing_capacity=150,
        formatted_capacity="100/150",
        suitable_categories=["Music"],
        amenities=["PA"],
        host_name="Host",
        host_role="Provider",
        host_policy="Standard",
        image_url="https://example.test/v.jpg",
        provider_id=organiser_id,
    )


async def _seed_cause(session: AsyncSession, cause_id: str, organiser_id: str) -> None:
    c_repo = CausesRepository(session)
    await c_repo.create_cause(
        cause_id=cause_id,
        title=f"Cause {cause_id}",
        tagline="Civic cause",
        description="Civic cause description",
        target_amount=Decimal("50000.00"),
        organizer_name="Organiser",
        organizer_type="NGO",
        focus_area="Civic",
        image_url="https://example.test/c.jpg",
        organizer_id=organiser_id,
    )


async def _seed_event(
    session: AsyncSession,
    event_id: str,
    venue_id: str,
    organiser_id: str,
    cause_id: str | None = None,
) -> None:
    events_repo = EventsRepository(session)
    await events_repo.create_event(
        event_id=event_id,
        title=f"Event {event_id}",
        performer_id=f"perf-{event_id}",
        performer_name="Aria",
        performer_handle="@aria",
        performer_bio="Singer",
        art_form="Music",
        sub_genre="Indie",
        date="2026-12-28",
        time_str="19:00",
        date_time_iso="2026-12-28T19:00:00+05:30",
        venue_id=venue_id,
        venue_name="Loft",
        neighborhood="Central",
        city="Bengaluru",
        total_seats=100,
        price_label="₹500",
        image_url="https://example.test/e.jpg",
        description="Live test event",
        cause_id=cause_id,
        cause_name="Civic Cause" if cause_id else None,
        cause_percentage=Decimal("10.00") if cause_id else Decimal("0.00"),
        organiser_id=organiser_id,
        event_model="model_1_commercial",
        ticketing_type="paid_pass",
    )


@pytest.mark.asyncio
async def test_live_crud_fk_constraints_and_jsonb_roundtrip() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    other_org_id = _unique_id("org2")
    venue_id = _unique_id("venue")
    cause_id = _unique_id("cause")
    event_id = _unique_id("evt")
    doc_id = _unique_id("doc")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "org1")
            await _seed_user(session, other_org_id, "org2")
            await _seed_venue(session, venue_id, org_id)
            await _seed_cause(session, cause_id, org_id)
            await _seed_event(session, event_id, venue_id, org_id, cause_id)

        # Missing FK raises RepositoryIntegrityError
        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            with pytest.raises(RepositoryIntegrityError):
                await repo.create_document(
                    document_id=_unique_id("badfk"),
                    organiser_id="nonexistent-organiser",
                    title="Should fail",
                    structured_data_json=_sample_structured_data(),
                    rendered_text="text",
                    validation_report_json=_sample_validation_report(),
                    rag_sources_json=[],
                )

        # Create document linked to cause, event, and venue
        structured = _sample_structured_data("Evening Civic Gathering")
        report = _sample_validation_report(98)
        rag = _sample_rag_sources()
        rendered = "To,\nThe Municipal Commissioner,\n\nSubject: Intimation for Evening Civic Gathering\n"
        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            created = await repo.create_document(
                document_id=doc_id,
                organiser_id=org_id,
                cause_id=cause_id,
                event_id=event_id,
                venue_id=venue_id,
                title="Municipal Intimation - Evening Civic Gathering",
                structured_data_json=structured,
                rendered_text=rendered,
                validation_report_json=report,
                rag_sources_json=rag,
                generation_mode="llm_assisted",
                model_used="gemini-2.5-flash",
                status_history_json=[{"status": "Draft", "by": org_id}],
            )

            assert created.id == doc_id
            assert created.cause_id == cause_id
            assert created.event_id == event_id
            assert created.venue_id == venue_id
            assert created.organiser_id == org_id
            assert created.status == "Draft"
            assert created.version == 1
            assert created.structured_data_json == structured
            assert created.rendered_text == rendered
            assert created.validation_report_json == report
            assert created.rag_sources_json == rag
            assert created.generation_mode == "llm_assisted"
            assert created.model_used == "gemini-2.5-flash"
            assert created.status_history_json == [{"status": "Draft", "by": org_id}]

        # Duplicate ID raises DuplicateEntityError
        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            with pytest.raises(DuplicateEntityError):
                await repo.create_document(
                    document_id=doc_id,
                    organiser_id=org_id,
                    title="Duplicate",
                    structured_data_json={},
                    rendered_text="dup",
                    validation_report_json={},
                    rag_sources_json=[],
                )

        # Ownership isolation checks
        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            assert await repo.get_by_id(doc_id) is not None
            assert await repo.get_for_organiser(document_id=doc_id, organiser_id=org_id) is not None
            assert await repo.get_for_organiser(document_id=doc_id, organiser_id=other_org_id) is None
            assert (
                await repo.update_document(
                    document_id=doc_id,
                    organiser_id=other_org_id,
                    updates=MunicipalDocumentUpdate(title="Hijack"),
                )
                is None
            )
            assert (
                await repo.transition_status(
                    document_id=doc_id,
                    organiser_id=other_org_id,
                    status="Approved",
                )
                is None
            )
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM municipal_intimation_documents WHERE id = :id"),
                {"id": doc_id},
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
                text("DELETE FROM users WHERE id IN (:u1, :u2)"),
                {"u1": org_id, "u2": other_org_id},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_live_updates_version_bump_status_transitions_and_filtering() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    other_org_id = _unique_id("org2")
    doc_1 = _unique_id("doc1")
    doc_2 = _unique_id("doc2")
    cause_id = _unique_id("cause")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "org1")
            await _seed_user(session, other_org_id, "org2")
            await _seed_cause(session, cause_id, org_id)

        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            await repo.create_document(
                document_id=doc_1,
                organiser_id=org_id,
                cause_id=cause_id,
                title="First Letter",
                structured_data_json=_sample_structured_data("First"),
                rendered_text="First body",
                validation_report_json=_sample_validation_report(90),
                rag_sources_json=[],
                generation_mode="deterministic_template",
                model_used="template-v1",
                status_history_json=[{"status": "Draft", "note": "initial"}],
            )

        # Separate transaction so NOW() advances for doc_2
        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            await repo.create_document(
                document_id=doc_2,
                organiser_id=other_org_id,
                title="Second Letter",
                structured_data_json=_sample_structured_data("Second"),
                rendered_text="Second body",
                validation_report_json=_sample_validation_report(85),
                rag_sources_json=[],
                generation_mode="llm_assisted",
                model_used="gemini-2.5-pro",
            )

        # Partial update + bump_version + history_entry + explicit None clearing
        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            updated = await repo.update_document(
                document_id=doc_1,
                organiser_id=org_id,
                updates=MunicipalDocumentUpdate(
                    title="First Letter Revised",
                    rendered_text="First body revised",
                    cause_id=None,
                    model_used=None,
                ),
                bump_version=True,
                history_entry={"action": "edited", "version": 2},
            )
            assert updated is not None
            assert updated.title == "First Letter Revised"
            assert updated.rendered_text == "First body revised"
            assert updated.version == 2
            assert updated.cause_id is None
            assert updated.model_used is None
            assert updated.status_history_json == [
                {"status": "Draft", "note": "initial"},
                {"action": "edited", "version": 2},
            ]

        # Status transitions: Draft -> Reviewed by organiser -> Submitted -> Approved
        reviewed_at = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
        submitted_at = datetime(2026, 12, 11, 12, 30, tzinfo=timezone.utc)

        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            step1 = await repo.transition_status(
                document_id=doc_1,
                organiser_id=org_id,
                status="Reviewed by organiser",
                reviewed_by=org_id,
                reviewed_at=reviewed_at,
                history_entry={"status": "Reviewed by organiser"},
            )
            assert step1 is not None
            assert step1.status == "Reviewed by organiser"
            assert step1.reviewed_by == org_id
            assert step1.reviewed_at == reviewed_at

            step2 = await repo.transition_status(
                document_id=doc_1,
                status="Submitted",
                submitted_at=submitted_at,
                history_entry={"status": "Submitted"},
            )
            assert step2 is not None
            assert step2.status == "Submitted"
            assert step2.submitted_at == submitted_at
            assert step2.reviewed_by == org_id

            step3 = await repo.transition_status(
                document_id=doc_1,
                status="Approved",
                history_entry={"status": "Approved"},
            )
            assert step3 is not None
            assert step3.status == "Approved"
            assert len(step3.status_history_json) == 5

        # Filtering and pagination
        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            org1_docs = await repo.list_documents(organiser_id=org_id)
            assert [d.id for d in org1_docs] == [doc_1]

            approved_docs = await repo.list_documents(
                organiser_id=org_id, status="Approved"
            )
            assert [d.id for d in approved_docs] == [doc_1]

            llm_docs = await repo.list_documents(
                organiser_id=other_org_id, generation_mode="llm_assisted"
            )
            assert [d.id for d in llm_docs] == [doc_2]

            # Ordering: doc_1 was updated most recently
            both = await repo.list_documents(limit=100, offset=0)
            both_ids = [d.id for d in both if d.id in {doc_1, doc_2}]
            assert both_ids == [doc_1, doc_2]
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM municipal_intimation_documents WHERE id IN (:d1, :d2)"),
                {"d1": doc_1, "d2": doc_2},
            )
            await cleanup.execute(
                text("DELETE FROM causes WHERE id = :id"),
                {"id": cause_id},
            )
            await cleanup.execute(
                text("DELETE FROM users WHERE id IN (:u1, :u2)"),
                {"u1": org_id, "u2": other_org_id},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_live_concurrent_versioned_updates_rollback_and_shared_tx() -> None:
    url = _require_live_postgres_url()
    engine = _create_postgres_engine(url)
    factory = _create_postgres_session_factory(engine)

    org_id = _unique_id("org")
    venue_id = _unique_id("venue")
    event_id = _unique_id("evt")
    doc_id = _unique_id("doc")
    outbox_id = _unique_id("outbox")

    try:
        async with _session_scope(factory) as session:
            await _seed_user(session, org_id, "org")
            await _seed_venue(session, venue_id, org_id)

        # Shared transaction: EventsRepository + MunicipalDocumentsRepository + OutboxRepository
        async with _session_scope(factory) as session:
            docs_repo = MunicipalDocumentsRepository(session)
            outbox_repo = OutboxRepository(session)

            await _seed_event(session, event_id, venue_id, org_id)
            await docs_repo.create_document(
                document_id=doc_id,
                organiser_id=org_id,
                event_id=event_id,
                venue_id=venue_id,
                title="Shared Tx Letter",
                structured_data_json=_sample_structured_data("Shared Tx Event"),
                rendered_text="Initial text",
                validation_report_json=_sample_validation_report(),
                rag_sources_json=[],
            )
            await outbox_repo.record_event(
                event_id=outbox_id,
                event_type="municipal_document.created",
                aggregate_type="municipal_intimation_document",
                aggregate_id=doc_id,
                payload={"document_id": doc_id, "event_id": event_id},
            )

        # Rollback verification: changes inside rolled-back transaction are not persisted
        async with factory() as raw_session:
            repo = MunicipalDocumentsRepository(raw_session)
            await repo.update_document(
                document_id=doc_id,
                updates=MunicipalDocumentUpdate(title="Should Roll Back"),
                bump_version=True,
            )
            await raw_session.rollback()

        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            fetched = await repo.get_by_id(doc_id)
            assert fetched is not None
            assert fetched.title == "Shared Tx Letter"
            assert fetched.version == 1

        # Concurrent versioned updates both bump version atomically (1 -> 3)
        async def _bump(tag: str) -> None:
            async with _session_scope(factory) as session:
                repo = MunicipalDocumentsRepository(session)
                await repo.update_document(
                    document_id=doc_id,
                    updates=MunicipalDocumentUpdate(rendered_text=f"Updated by {tag}"),
                    bump_version=True,
                    history_entry={"tag": tag},
                )

        await asyncio.gather(_bump("worker-a"), _bump("worker-b"))

        async with _session_scope(factory) as session:
            repo = MunicipalDocumentsRepository(session)
            after = await repo.get_by_id(doc_id)
            assert after is not None
            assert after.version == 3
            assert len(after.status_history_json) == 2
    finally:
        async with _session_scope(factory) as cleanup:
            await cleanup.execute(
                text("DELETE FROM event_outbox WHERE event_id = :id"),
                {"id": outbox_id},
            )
            await cleanup.execute(
                text("DELETE FROM municipal_intimation_documents WHERE id = :id"),
                {"id": doc_id},
            )
            await cleanup.execute(
                text("DELETE FROM events WHERE id = :id"),
                {"id": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM stage_venues WHERE id = :id"),
                {"id": venue_id},
            )
            await cleanup.execute(
                text("DELETE FROM users WHERE id = :id"),
                {"id": org_id},
            )
        await engine.dispose()
