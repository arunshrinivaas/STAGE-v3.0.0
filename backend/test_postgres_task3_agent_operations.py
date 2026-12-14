"""Task 3 regression tests for Autonomous Agent Operations Center."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.repositories.agentic import AgenticApprovalRecord, AgenticAuditLogRecord, AgenticStepRecord, AgenticTaskRecord
from app.repositories.users import UserRecord
from app.routers.v3_operations import router as operations_router
from app.services import pg_agent_operations as ops_mod
from app.services.pg_agent_operations import AgentOperationsService
from app.services.pg_auth import get_pg_current_user, get_pg_db_required


def _make_user(uid: str = "org-1", role: str = "organiser") -> UserRecord:
    return UserRecord(
        id=uid,
        name=f"User {uid}",
        email=f"{uid}@example.com",
        role=role,
        is_active=True,
        created_at=datetime.now(timezone.utc),
    )


def _mock_repo_with_memory():
    tasks: dict[str, AgenticTaskRecord] = {}
    steps: dict[str, AgenticStepRecord] = {}
    approvals: dict[str, AgenticApprovalRecord] = {}
    audits: list[AgenticAuditLogRecord] = []

    repo = MagicMock()

    async def create_task(**kwargs):
        tid = f"task-{len(tasks) + 1}"
        rec = AgenticTaskRecord(
            id=tid,
            user_id=kwargs["user_id"],
            title=kwargs["title"],
            objective=kwargs["objective"],
            instructions=kwargs.get("instructions"),
            idempotency_key=kwargs.get("idempotency_key"),
            status="SUBMITTED",
            context_json=kwargs.get("context_json") or {},
            execution_mode=kwargs.get("execution_mode") or "deterministic_data_mode",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        tasks[tid] = rec
        return rec

    async def transition_task(*, task_id, new_status, **kwargs):
        rec = tasks[task_id]
        updates = {"status": new_status, "updated_at": datetime.now(timezone.utc)}
        for k in ("plan_summary", "result_summary", "error_message"):
            if k in kwargs and kwargs[k] is not None:
                updates[k] = kwargs[k]
        tasks[task_id] = rec.model_copy(update=updates)
        return tasks[task_id]

    async def get_task(task_id):
        return tasks.get(task_id)

    async def get_task_by_idempotency(*, user_id, idempotency_key):
        for t in tasks.values():
            if t.user_id == user_id and t.idempotency_key == idempotency_key:
                return t
        return None

    async def list_tasks_for_user(*, user_id, limit=25):
        return [t for t in tasks.values() if t.user_id == user_id][:limit]

    async def create_step(**kwargs):
        sid = f"step-{len(steps) + 1}"
        rec = AgenticStepRecord(
            id=sid,
            task_id=kwargs["task_id"],
            step_order=kwargs["step_order"],
            title=kwargs["title"],
            description=kwargs.get("description"),
            specialist_agent=kwargs.get("specialist_agent"),
            action_category=kwargs.get("action_category") or "general",
            tool_name=kwargs.get("tool_name"),
            status="PENDING",
            requires_approval=bool(kwargs.get("requires_approval", False)),
            depends_on_step_ids=list(kwargs.get("depends_on_step_ids") or []),
            input_payload=kwargs.get("input_payload"),
            created_at=datetime.now(timezone.utc),
        )
        steps[sid] = rec
        return rec

    async def update_step(*, step_id, **kwargs):
        rec = steps[step_id]
        updates = {k: v for k, v in kwargs.items() if v is not None}
        steps[step_id] = rec.model_copy(update=updates)
        return steps[step_id]

    async def list_steps(task_id):
        return sorted([s for s in steps.values() if s.task_id == task_id], key=lambda s: s.step_order)

    async def create_approval(**kwargs):
        aid = f"appr-{len(approvals) + 1}"
        rec = AgenticApprovalRecord(
            id=aid,
            task_id=kwargs["task_id"],
            step_id=kwargs["step_id"],
            user_id=kwargs["user_id"],
            action_category=kwargs["action_category"],
            specialist_agent=kwargs["specialist_agent"],
            title=kwargs["title"],
            reason=kwargs["reason"],
            consequence=kwargs["consequence"],
            proposed_payload=kwargs.get("proposed_payload") or {},
            status="PENDING",
            created_at=datetime.now(timezone.utc),
        )
        approvals[aid] = rec
        return rec

    async def get_approval(approval_id):
        return approvals.get(approval_id)

    async def decide_approval(*, approval_id, status, decided_by, decision_note=None):
        rec = approvals[approval_id]
        approvals[approval_id] = rec.model_copy(
            update={
                "status": status,
                "decided_by": decided_by,
                "decision_note": decision_note,
                "decided_at": datetime.now(timezone.utc),
            }
        )
        return approvals[approval_id]

    async def list_approvals_for_task(*, task_id):
        return [a for a in approvals.values() if a.task_id == task_id]

    async def list_approvals_for_user(*, user_id, status=None, limit=50):
        res = [a for a in approvals.values() if a.user_id == user_id]
        if status:
            res = [a for a in res if a.status == status]
        return res[:limit]

    async def append_audit_log(**kwargs):
        rec = AgenticAuditLogRecord(
            id=f"aud-{len(audits) + 1}",
            task_id=kwargs["task_id"],
            step_id=kwargs.get("step_id"),
            approval_id=kwargs.get("approval_id"),
            actor_id=kwargs["actor_id"],
            actor_type=kwargs["actor_type"],
            event_type=kwargs["event_type"],
            message=kwargs["message"],
            metadata_json=kwargs.get("metadata_json") or {},
            created_at=datetime.now(timezone.utc),
        )
        audits.append(rec)
        return rec

    async def list_audit_logs(task_id, limit=100):
        return [a for a in audits if a.task_id == task_id][:limit]

    repo.create_task = AsyncMock(side_effect=create_task)
    repo.get_task_by_idempotency = AsyncMock(side_effect=get_task_by_idempotency)
    repo.transition_task = AsyncMock(side_effect=transition_task)
    repo.get_task = AsyncMock(side_effect=get_task)
    repo.list_tasks_for_user = AsyncMock(side_effect=list_tasks_for_user)
    repo.create_step = AsyncMock(side_effect=create_step)
    repo.update_step = AsyncMock(side_effect=update_step)
    repo.list_steps = AsyncMock(side_effect=list_steps)
    repo.create_approval = AsyncMock(side_effect=create_approval)
    repo.get_approval = AsyncMock(side_effect=get_approval)
    repo.decide_approval = AsyncMock(side_effect=decide_approval)
    repo.list_approvals_for_task = AsyncMock(side_effect=list_approvals_for_task)
    repo.list_approvals_for_user = AsyncMock(side_effect=list_approvals_for_user)
    repo.append_audit_log = AsyncMock(side_effect=append_audit_log)
    repo.list_audit_logs = AsyncMock(side_effect=list_audit_logs)
    return repo, tasks, steps, approvals, audits


@pytest.mark.asyncio
async def test_overview_reports_active_vs_future_ready_and_deterministic_mode():
    session = MagicMock()
    svc = AgentOperationsService(session)
    repo, _, _, _, _ = _mock_repo_with_memory()
    svc.repo = repo

    with patch.object(ops_mod, "is_valid_gemini_api_key", return_value=False), \
         patch.object(ops_mod, "settings", SimpleNamespace(gemini_api_key="", google_oauth_client_id="", google_oauth_client_secret="")), \
         patch("platform.system", return_value="Linux"):
        overview = await svc.get_overview(user_id="org-1")

    active = [a for a in overview["agents"] if a["status"] == "ACTIVE"]
    future = [a for a in overview["agents"] if a["status"] == "FUTURE_READY"]
    assert {a["agent_id"] for a in active} == {
        "event_operations_agent",
        "performer_curation_agent",
        "civic_compliance_agent",
    }
    assert {a["agent_id"] for a in future} == {
        "audience_demand_agent",
        "financial_impact_auditor",
    }
    assert overview["capabilities"]["execution_mode"] == "deterministic_data_mode"
    assert overview["capabilities"]["macos_ucg"]["available"] is False
    assert overview["metrics"]["active_agents"] == 3
    assert overview["metrics"]["future_ready_agents"] == 2


@pytest.mark.asyncio
async def test_run_event_operations_full_readiness_with_concurrent_specialists_and_approvals():
    session = MagicMock()

    async def _exec(stmt, params=None):
        sql = str(stmt)
        res = MagicMock()
        m = res.mappings.return_value
        if "FROM events WHERE id = :eid" in sql:
            m.first.return_value = {
                "id": "evt-ready",
                "title": "Monsoon Raga Night",
                "art_form": "classical_music",
                "date": "2026-12-28",
                "time": "19:30",
                "venue_name": "Kalakshetra Auditorium",
                "city": "Chennai",
                "event_model": "model_1_commercial",
                "total_seats": 400,
                "available_seats": 320,
                "status": "scheduled",
                "venue_id": "venue-1",
                "venue_layout_version_id": "layout-1",
                "performer_id": "perf-1",
                "performer_name": "Ananya Trio",
                "cause_id": "cause-1",
                "cause_name": "Arts Education",
                "description": "Indoor concert",
            }
        elif "FROM stage_venues" in sql:
            m.first.return_value = {
                "id": "venue-1",
                "name": "Kalakshetra Auditorium",
                "address": "Thiruvanmiyur, Chennai",
                "city": "Chennai",
                "seated_capacity": 400,
                "standing_capacity": 0,
                "suitable_categories": '["classical_music", "Music"]',
                "availability_status": "open_slots",
                "is_published": True,
                "venue_type": "indoor_auditorium",
            }
        elif "FROM venue_layout_versions" in sql:
            m.first.return_value = {"id": "layout-1", "name": "Main Layout", "status": "PUBLISHED", "validated_capacity": 400}
        elif "FROM bookings" in sql:
            m.first.return_value = {"booking_count": 12, "tickets_booked": 80}
        elif "FROM performer_talent_applications" in sql:
            m.all.return_value = [
                {
                    "id": "app-1",
                    "performer_id": "perf-1",
                    "performer_name": "Ananya Trio",
                    "art_form": "classical_music",
                    "statement": "Full acoustic ensemble with soundcheck rider ready.",
                    "sample_work_url": "https://example.com/sample",
                    "technical_requirements": "2 vocal mics, 2 DI boxes",
                    "status": "submitted",
                }
            ]
        elif "FROM performer_profiles" in sql:
            m.all.return_value = [
                {
                    "id": "prof-1",
                    "user_id": "perf-1",
                    "name": "Ananya Trio",
                    "art_form": "classical_music",
                    "bio": "Ensemble",
                }
            ]
        elif "FROM events WHERE date = :dt" in sql:
            m.all.return_value = []
        else:
            m.first.return_value = None
            m.all.return_value = []
        return res

    session.execute = AsyncMock(side_effect=_exec)
    svc = AgentOperationsService(session)
    repo, _, _, _, _ = _mock_repo_with_memory()
    svc.repo = repo

    with patch.object(ops_mod, "is_valid_gemini_api_key", return_value=False), \
         patch.object(ops_mod, "settings", SimpleNamespace(gemini_api_key="", google_oauth_client_id="", google_oauth_client_secret="")), \
         patch("app.agents.stage_match.tools.get_db", side_effect=AssertionError("SQLite fallback must not be called")), \
         patch.object(
             ops_mod,
             "retrieve_civic_guidance_rag",
             return_value={
                 "retrieval_mode": "chromadb_semantic",
                 "retrieved_evidence": [
                     {
                         "chunk_id": "DOC-1",
                         "document_title": "Municipal Noise & Safety",
                         "heading": "Fire Exit",
                         "excerpt": "Indoor auditorium requires fire exit clearance.",
                         "source_file": "municipal_events.md",
                         "citation": "[DOC-1] Municipal Noise & Safety",
                     }
                 ],
                 "missing_information": [],
                 "insufficient_evidence": False,
                 "document_status": "UNVERIFIED_SAMPLE_GUIDANCE_FOR_SIMULATION_ONLY",
                 "legal_disclaimer": "Informational assessment only.",
             },
         ):
        detail = await svc.run_event_operations(
            event_id="evt-ready",
            run_type="readiness_assessment",
            current_user=_make_user("org-1", "organiser"),
        )

    assert detail["task"]["status"] == "COMPLETED"
    assert len(detail["steps"]) == 5
    step_by_cat = {s["action_category"]: s for s in detail["steps"]}
    # Wave 2 specialists all depend on context step
    ctx_id = step_by_cat["read_context"]["id"]
    assert step_by_cat["event_operations_assessment"]["depends_on_step_ids"] == [ctx_id]
    assert step_by_cat["performer_curation"]["depends_on_step_ids"] == [ctx_id]
    assert step_by_cat["civic_compliance"]["depends_on_step_ids"] == [ctx_id]
    assert set(step_by_cat["readiness_synthesis"]["depends_on_step_ids"]) == {
        step_by_cat["event_operations_assessment"]["id"],
        step_by_cat["performer_curation"]["id"],
        step_by_cat["civic_compliance"]["id"],
    }

    ops_assess = step_by_cat["event_operations_assessment"]["output_payload"]
    synth = step_by_cat["readiness_synthesis"]["output_payload"]
    curation = step_by_cat["performer_curation"]["output_payload"]
    civic = step_by_cat["civic_compliance"]["output_payload"]
    assert ops_assess["operational_readiness_score"] == 25
    assert synth["verdict"] == "GO"
    assert synth["readiness_score"] >= 80
    assert set(synth["breakdown"].keys()) == {
        "operational_readiness",
        "performer_readiness",
        "compliance_evidence_sufficiency",
        "execution_integration_completeness",
    }
    assert curation["stagematch_used"] is True
    assert curation["evidence_references"]["stagematch_used"] is True
    assert curation["ranked_candidates"][0]["stagematch_dimensions"] is not None
    assert len(civic["compliance_findings"]) == 1
    assert civic["compliance_findings"][0]["source_document"] == "municipal_events.md"
    assert len(detail["approvals"]) >= 1
    assert all(a["status"] == "PENDING" for a in detail["approvals"])
    assert any(a["event_type"] == "approval.requested" for a in detail["timeline"])


@pytest.mark.asyncio
async def test_run_event_operations_flags_missing_venue_layout_and_applications_as_no_go_or_conditional():
    session = MagicMock()

    async def _exec(stmt, params=None):
        sql = str(stmt)
        res = MagicMock()
        m = res.mappings.return_value
        if "FROM events WHERE id = :eid" in sql:
            m.first.return_value = {
                "id": "evt-gap",
                "title": "Unconfigured Pop-Up",
                "art_form": "indie_rock",
                "date": "2026-12-30",
                "time": "20:00",
                "venue_name": "Unknown Lot",
                "city": "Pune",
                "event_model": "model_2_open_talent",
                "total_seats": 0,
                "available_seats": 0,
                "status": "draft",
                "venue_id": None,
                "venue_layout_version_id": None,
                "performer_id": None,
                "performer_name": None,
                "cause_id": None,
                "cause_name": None,
                "description": "",
            }
        elif "FROM bookings" in sql:
            m.first.return_value = {"booking_count": 0, "tickets_booked": 0}
        else:
            m.first.return_value = None
            m.all.return_value = []
        return res

    session.execute = AsyncMock(side_effect=_exec)
    svc = AgentOperationsService(session)
    repo, _, _, _, _ = _mock_repo_with_memory()
    svc.repo = repo

    with patch.object(ops_mod, "is_valid_gemini_api_key", return_value=False), \
         patch.object(ops_mod, "settings", SimpleNamespace(gemini_api_key="", google_oauth_client_id="", google_oauth_client_secret="")), \
         patch.object(
             ops_mod,
             "retrieve_civic_guidance_rag",
             return_value={
                 "retrieval_mode": "chromadb_semantic",
                 "retrieved_evidence": [],
                 "missing_information": ["No local noise ordinance document indexed."],
                 "insufficient_evidence": True,
             },
         ):
        detail = await svc.run_event_operations(
            event_id="evt-gap",
            run_type="readiness_assessment",
            current_user=_make_user("org-1", "organiser"),
        )

    curation = [s for s in detail["steps"] if s["action_category"] == "performer_curation"][0]["output_payload"]
    civic = [s for s in detail["steps"] if s["action_category"] == "civic_compliance"][0]["output_payload"]
    synth = [s for s in detail["steps"] if s["action_category"] == "readiness_synthesis"][0]["output_payload"]
    assert curation["source_type"] == "NO_APPLICATIONS_FOUND"
    assert curation["ranked_candidates"] == []
    assert civic["insufficient_evidence"] is True
    assert civic["risk_level"] == "HIGH"
    assert synth["verdict"] in ("CONDITIONAL", "NO-GO")
    assert synth["readiness_score"] < 80
    assert len(synth["gaps"]) >= 3
    assert len(synth["findings"]) >= 3
    assert all("finding_id" in f and "severity" in f and "requires_approval" in f for f in synth["findings"])
    assert len(civic["unknowns"]) >= 1
    assert len(synth["corrective_actions"]) >= 1


@pytest.mark.asyncio
async def test_decide_approval_enforces_ownership_single_use_and_audit():
    session = MagicMock()
    svc = AgentOperationsService(session)
    repo, tasks, _, approvals, audits = _mock_repo_with_memory()
    svc.repo = repo

    task = await repo.create_task(user_id="org-1", title="Test", objective="Obj")
    appr = await repo.create_approval(
        task_id=task.id,
        step_id="step-1",
        user_id="org-1",
        action_category="performer_lineup_proposal",
        specialist_agent="performer_curation_agent",
        title="Approve Candidate",
        reason="Recommended candidate for lineup.",
        consequence="Shortlists candidate.",
    )

    with pytest.raises(HTTPException) as exc_forbidden:
        await svc.decide_approval(
            approval_id=appr.id,
            approved=True,
            decision_note="Unauthorized",
            current_user=_make_user("org-2", "organiser"),
        )
    assert exc_forbidden.value.status_code == 403

    decided = await svc.decide_approval(
        approval_id=appr.id,
        approved=True,
        decision_note="Shortlist approved",
        current_user=_make_user("org-1", "organiser"),
    )
    assert decided["status"] == "APPROVED"
    assert any(a.event_type == "approval.approved" for a in audits)

    with pytest.raises(HTTPException) as exc_replay:
        await svc.decide_approval(
            approval_id=appr.id,
            approved=False,
            decision_note="Replay",
            current_user=_make_user("org-1", "organiser"),
        )
    assert exc_replay.value.status_code == 409


def test_v3_operations_router_rejects_audience_and_performer_roles():
    app = FastAPI()
    app.include_router(operations_router)

    async def _fake_db():
        yield MagicMock()

    app.dependency_overrides[get_pg_db_required] = _fake_db

    for role in ("audience", "performer"):
        app.dependency_overrides[get_pg_current_user] = lambda r=role: _make_user(f"u-{r}", r)
        client = TestClient(app)
        resp = client.get("/api/v3/operations/overview")
        assert resp.status_code == 403


@pytest.mark.asyncio
async def test_0016_schema_compat_overview_succeeds_and_run_fails_with_structured_409():
    session = MagicMock()

    async def _exec(stmt, params=None):
        sql = str(stmt)
        res = MagicMock()
        m = res.mappings.return_value
        if "FROM information_schema.columns" in sql:
            m.all.return_value = [
                {"table_name": "agentic_approvals", "column_name": "id"},
                {"table_name": "agentic_task_steps", "column_name": "id"},
            ]
        elif "FROM agentic_approvals" in sql:
            m.all.return_value = []
        else:
            m.all.return_value = []
        return res

    session.execute = AsyncMock(side_effect=_exec)
    svc = AgentOperationsService(session)
    repo, _, _, _, _ = _mock_repo_with_memory()
    repo.list_approvals_for_user = AsyncMock(side_effect=ops_mod.RepositoryQueryError("column expires_at does not exist"))
    svc.repo = repo

    with patch.object(ops_mod, "is_valid_gemini_api_key", return_value=False), \
         patch.object(ops_mod, "settings", SimpleNamespace(gemini_api_key="", google_oauth_client_id="", google_oauth_client_secret="")):
        overview = await svc.get_overview(user_id="org-1")
    assert overview["capabilities"]["schema_compatibility"]["revision_compatible_with_0023"] is False
    assert overview["capabilities"]["schema_compatibility"]["mode"] == "compat_0016"

    with pytest.raises(HTTPException) as exc:
        await svc.run_event_operations(
            event_id="evt-01",
            run_type="readiness_assessment",
            current_user=_make_user("org-1", "organiser"),
        )
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "SCHEMA_MIGRATION_REQUIRED"


@pytest.mark.asyncio
async def test_list_events_for_operations_maps_total_seats_and_handles_db_error():
    session = MagicMock()
    res = MagicMock()
    res.mappings.return_value.all.return_value = [
        {
            "id": "evt-01",
            "title": "Echoes of the Ghats",
            "art_form": "Music",
            "date": "Sat, Nov 28",
            "time": "7:30 PM",
            "venue_name": "The Vault Amphitheater",
            "city": "Kolkata",
            "event_model": "model_1_commercial",
            "total_seats": 30,
            "available_seats": 19,
            "status": "scheduled",
            "venue_id": "venue-01",
            "venue_layout_version_id": "vlay-1",
        }
    ]
    session.execute = AsyncMock(return_value=res)
    svc = AgentOperationsService(session)
    events = await svc.list_events_for_operations()
    assert len(events) == 1
    assert events[0]["total_capacity"] == 30
    assert events[0]["is_published"] is True

    session.execute = AsyncMock(side_effect=ops_mod.SQLAlchemyError("db offline"))
    with pytest.raises(HTTPException) as exc:
        await svc.list_events_for_operations()
    assert exc.value.status_code == 503
    assert exc.value.detail["code"] == "OPERATIONS_EVENTS_QUERY_ERROR"


@pytest.mark.asyncio
async def test_unexecuted_specialist_and_stagematch_failure_block_go_verdict():
    import asyncio
    session = MagicMock()
    svc = AgentOperationsService(session)
    repo, tasks, steps, approvals, audits = _mock_repo_with_memory()
    svc.repo = repo

    task = await repo.create_task(user_id="org-1", title="T", objective="O")
    step = await repo.create_step(
        task_id=task.id,
        step_order=5,
        title="Synth",
        description="Synth",
        specialist_agent="event_operations_agent",
        action_category="readiness_synthesis",
    )

    with patch.object(ops_mod, "is_valid_gemini_api_key", return_value=False), \
         patch.object(ops_mod, "settings", SimpleNamespace(gemini_api_key="", google_oauth_client_id="", google_oauth_client_secret="")):
        synth = await svc._execute_readiness_synthesis(
            task_id=task.id,
            step_id=step.id,
            ctx_data={
                "event": {"id": "evt-1", "status": "scheduled", "total_seats": 100},
                "venue": {"id": "v-1"},
                "published_layout": {"id": "l-1"},
                "bookings_summary": {"confirmed_bookings": 1, "tickets_booked": 2},
            },
            ops_res=None,  # Missing Event Operations specialist!
            curation_res={
                "specialist": "performer_curation_agent",
                "source_type": "formal_applications",
                "stagematch_used": False,
                "stagematch_error": "StageMatch scoring failed",
                "ranked_candidates": [{"match_score": 85}],
                "recommended_lineup": [{"name": "A"}],
                "evidence_references": {"stagematch_used": False},
            },
            civic_res={
                "specialist": "civic_compliance_agent",
                "unknowns": [],
                "insufficient_evidence": False,
                "evidence_references": {"rag_sources_count": 2},
            },
            run_type="readiness_assessment",
            user_id="org-1",
            db_lock=asyncio.Lock(),
        )

    assert synth["verdict"] != "GO"
    assert synth["breakdown"]["operational_readiness"]["score"] == 0
    fids = {f["finding_id"] for f in synth["findings"]}
    assert "FND-OPS-UNEXECUTED" in fids
    assert "FND-STAGEMATCH-INCOMPLETE" in fids


@pytest.mark.asyncio
async def test_async_start_returns_prompt_task_id_and_enforces_idempotency():
    session = MagicMock()
    svc = AgentOperationsService(session)
    repo, tasks, steps, approvals, audits = _mock_repo_with_memory()
    svc.repo = repo

    with patch.object(ops_mod, "is_valid_gemini_api_key", return_value=False), \
         patch.object(ops_mod, "settings", SimpleNamespace(gemini_api_key="", google_oauth_client_id="", google_oauth_client_secret="")):
        d1, step_ids1, dedup1 = await svc.start_event_operations_async(
            event_id="evt-1",
            run_type="readiness_assessment",
            current_user=_make_user("org-1", "organiser"),
            idempotency_key="idem-key-1",
        )
        d2, step_ids2, dedup2 = await svc.start_event_operations_async(
            event_id="evt-1",
            run_type="readiness_assessment",
            current_user=_make_user("org-1", "organiser"),
            idempotency_key="idem-key-1",
        )

    assert dedup1 is False
    assert dedup2 is True
    assert d1["task"]["id"] == d2["task"]["id"]
    assert d1["task"]["status"] == "READY"
    assert d1["task"]["is_active"] is True
    assert len(tasks) == 1
    assert len(d1["steps"]) == 5
    assert step_ids2 == {}


@pytest.mark.asyncio
async def test_task3_7_corrective_actions_plan_execute_verify_and_reassess():
    session = MagicMock()

    async def _exec(stmt, params=None):
        sql = str(stmt)
        res = MagicMock()
        m = res.mappings.return_value
        if "FROM events WHERE id = :eid" in sql:
            eid = (params or {}).get("eid")
            if eid == "evt-conflict":
                m.first.return_value = {"id": "evt-conflict", "date": "2026-12-28", "status": "scheduled"}
            else:
                m.first.return_value = {
                    "id": "evt-ready",
                    "title": "Monsoon Raga Night",
                    "art_form": "classical_music",
                    "date": "2026-12-28",
                    "time": "19:30",
                    "venue_name": "Kalakshetra Auditorium",
                    "city": "Chennai",
                    "event_model": "model_1_commercial",
                    "total_seats": 400,
                    "available_seats": 320,
                    "status": "scheduled",
                    "venue_id": "venue-1",
                    "venue_layout_version_id": "layout-1",
                    "performer_id": None,
                    "performer_name": None,
                    "cause_id": None,
                    "cause_percentage": 0.0,
                    "description": "Indoor concert",
                }
        elif "FROM stage_venues" in sql:
            m.first.return_value = {
                "id": "venue-1",
                "name": "Kalakshetra Auditorium",
                "address": "Thiruvanmiyur, Chennai",
                "city": "Chennai",
                "seated_capacity": 400,
                "standing_capacity": 0,
                "suitable_categories": '["classical_music", "Music"]',
                "availability_status": "open_slots",
                "is_published": True,
                "venue_type": "indoor_auditorium",
            }
        elif "FROM venue_layout_versions" in sql:
            m.first.return_value = {"id": "layout-1", "name": "Main Layout", "status": "PUBLISHED", "validated_capacity": 400}
        elif "FROM bookings" in sql:
            m.first.return_value = {"booking_count": 12, "tickets_booked": 80}
        elif "FROM performer_talent_applications WHERE id = :aid" in sql:
            aid = (params or {}).get("aid")
            if aid == "app-2":
                m.first.return_value = {
                    "id": "app-2",
                    "performer_id": "perf-2",
                    "performer_name": "Rohan Das Acoustic",
                    "status": "submitted",
                    "statement": "Short.",
                    "technical_requirements": "",
                    "sample_work_url": "https://example.com/rohan",
                }
            else:
                m.first.return_value = {
                    "id": "app-3",
                    "performer_id": "perf-3",
                    "performer_name": "Kabir Folk Collective",
                    "status": "submitted",
                    "statement": "Full folk ensemble with acoustic instruments ready.",
                    "technical_requirements": "4 mics",
                    "sample_work_url": "https://example.com/kabir",
                }
        elif "FROM performer_talent_applications" in sql:
            m.all.return_value = [
                {
                    "id": "app-1",
                    "performer_id": "perf-1",
                    "performer_name": "Ananya Trio",
                    "art_form": "classical_music",
                    "statement": "Full acoustic ensemble with soundcheck rider ready.",
                    "sample_work_url": "https://example.com/sample",
                    "technical_requirements": "2 vocal mics, 2 DI boxes",
                    "status": "submitted",
                },
                {
                    "id": "app-2",
                    "performer_id": "perf-2",
                    "performer_name": "Rohan Das Acoustic",
                    "art_form": "classical_music",
                    "statement": "Short.",
                    "sample_work_url": "https://example.com/rohan",
                    "technical_requirements": "",
                    "status": "submitted",
                },
                {
                    "id": "app-3",
                    "performer_id": "perf-3",
                    "performer_name": "Kabir Folk Collective",
                    "art_form": "classical_music",
                    "statement": "Full folk ensemble with acoustic instruments ready.",
                    "sample_work_url": "https://example.com/kabir",
                    "technical_requirements": "4 mics",
                    "status": "submitted",
                },
            ]
        elif "FROM performer_profiles" in sql:
            m.all.return_value = [
                {"id": "prof-1", "user_id": "perf-1", "name": "Ananya Trio", "art_form": "classical_music", "bio": "Ensemble"},
                {"id": "prof-2", "user_id": "perf-2", "name": "Rohan Das Acoustic", "art_form": "classical_music", "bio": "Solo"},
                {"id": "prof-3", "user_id": "perf-3", "name": "Kabir Folk Collective", "art_form": "classical_music", "bio": "Folk"},
            ]
        elif "FROM events WHERE date = :dt" in sql:
            m.all.return_value = [{"id": "evt-conflict", "performer_id": "perf-3", "title": "Concurrent Evening Set"}]
        else:
            m.first.return_value = None
            m.all.return_value = []
        return res

    session.execute = AsyncMock(side_effect=_exec)
    svc = AgentOperationsService(session)
    repo, _, _, approvals, audits = _mock_repo_with_memory()
    svc.repo = repo

    user = _make_user("org-1", "organiser")
    other = _make_user("org-2", "organiser")

    with patch.object(ops_mod, "is_valid_gemini_api_key", return_value=False), \
         patch.object(ops_mod, "settings", SimpleNamespace(gemini_api_key="", google_oauth_client_id="", google_oauth_client_secret="")), \
         patch.object(
             ops_mod,
             "retrieve_civic_guidance_rag",
             return_value={
                 "retrieval_mode": "chromadb_semantic",
                 "retrieved_evidence": [{"chunk_id": "c1", "citation": "doc#1", "source_file": "municipal.md", "heading": "Sound", "excerpt": "Curfew 10 PM."}],
                 "missing_information": [],
                 "insufficient_evidence": False,
             },
         ):
        detail = await svc.run_event_operations(event_id="evt-ready", run_type="readiness_assessment", current_user=user)
        tid = detail["task"]["id"]

        # Ownership check on plan
        with pytest.raises(Exception) as exc_info:
            await svc.plan_corrective_actions(task_id=tid, current_user=other)
        assert getattr(exc_info.value, "status_code", None) == 403

        # Plan generation + idempotency
        p1 = await svc.plan_corrective_actions(task_id=tid, current_user=user, idempotency_key="ca-idem-1")
        p2 = await svc.plan_corrective_actions(task_id=tid, current_user=user, idempotency_key="ca-idem-1")
        assert p1["deduplicated"] is False
        assert p2["deduplicated"] is True
        assert len(p1["corrective_actions"]) == len(p2["corrective_actions"])

        actions_by_op = {a["required_operation"]: a for a in p1["corrective_actions"]}
        assert "create_performer_info_request" in actions_by_op
        assert "record_schedule_conflict_resolution" in actions_by_op
        assert "create_event_config_checklist" in actions_by_op
        assert "update_event_cause_allocation" in actions_by_op
        assert "shortlist_performer_candidate" in actions_by_op

        assert actions_by_op["create_performer_info_request"]["responsible_agent"] == "performer_curation_agent"
        assert actions_by_op["create_event_config_checklist"]["responsible_agent"] == "event_operations_agent"

        # Execute safe Scenario A action -> verified COMPLETED + before/after + reassessment
        exec_a = await svc.execute_corrective_action(
            task_id=tid,
            action_id=actions_by_op["create_performer_info_request"]["action_id"],
            current_user=user,
        )
        assert exec_a["action"]["status"] == "COMPLETED"
        assert exec_a["action"]["verification_result"]["verified"] is True
        assert exec_a["action"]["before_state"]["candidate_classification"] == "NEEDS_MORE_INFO"
        assert exec_a["action"]["after_state"]["candidate_classification"] == "NEEDS_MORE_INFO"
        assert exec_a["action"]["after_state"]["requested_info_received"] is False
        assert exec_a["action"]["audit_reference"] is not None
        assert exec_a["reassessment"] is not None
        assert any("NEEDS_MORE_INFO" in w for w in exec_a["reassessment"]["unresolved_warnings"])

        # Idempotent re-execution does not duplicate
        exec_a_dup = await svc.execute_corrective_action(
            task_id=tid,
            action_id=actions_by_op["create_performer_info_request"]["action_id"],
            current_user=user,
        )
        assert exec_a_dup["deduplicated"] is True

        # Failed postcondition verification -> VERIFICATION_FAILED (never COMPLETED)
        exec_b_fail = await svc.execute_corrective_action(
            task_id=tid,
            action_id=actions_by_op["record_schedule_conflict_resolution"]["action_id"],
            current_user=user,
            simulate_verification_failure=True,
        )
        assert exec_b_fail["action"]["status"] == "VERIFICATION_FAILED"
        assert exec_b_fail["action"]["verification_result"]["verified"] is False

        # Approval-gated action stays AWAITING_APPROVAL / blocked
        exec_gated = await svc.execute_corrective_action(
            task_id=tid,
            action_id=actions_by_op["update_event_cause_allocation"]["action_id"],
            current_user=user,
        )
        assert exec_gated["blocked"] is True
        assert exec_gated["action"]["status"] == "AWAITING_APPROVAL"
        assert any(a.event_type == "corrective_action.blocked" for a in audits)
        assert any(a.event_type == "readiness.reassessed" for a in audits)
