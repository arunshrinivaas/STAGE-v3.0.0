"""PostgreSQL-native Agentic Operating Core API router under ``/api/v3/agentic`` (Task 21A)."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.agentic import (
    AgenticApprovalRecord,
    AgenticAuditLogRecord,
    AgenticPolicyRecord,
    AgenticRepository,
    AgenticStepRecord,
    AgenticTaskRecord,
    AgenticTaskStatus,
    ApprovalStatus,
    AutonomyLevel,
)
from app.repositories.agentic_comms import (
    CommunicationAccountPublicRecord,
    CommunicationContactRecord,
    CommunicationFollowupRecord,
    CommunicationMessageRecord,
)
from app.repositories.agentic_schedules import (
    AgenticScheduleItemRecord,
    AgenticScheduleRecord,
    AgenticSchedulesRepository,
)
from app.repositories.civic_cases import (
    CivicCaseActivityRecord,
    CivicCaseStatus,
    CivicPermissionCaseRecord,
)
from app.repositories.exceptions import RepositoryError
from app.repositories.users import UserRecord
from app.services.pg_agentic_orchestrator import (
    AgenticOrchestratorService,
    dispatch_task_background,
)
from app.services.pg_agentic_policy import PolicyEngineService
from app.services.pg_auth import get_pg_current_user, get_pg_db_required, require_pg_role
from app.services.pg_civic_permission_service import CivicPermissionService
from app.services.pg_comms_engine import AutonomousCommsService
from app.services.pg_scheduling_engine import AutonomousSchedulingService

router = APIRouter(prefix="/api/v3/agentic", tags=["v3-agentic"])
_require_agentic_operator = require_pg_role(["organiser", "admin"])


class AgenticTaskCreateRequest(BaseModel):
    objective: str = Field(..., min_length=3, max_length=2000)
    title: Optional[str] = Field(None, max_length=120)
    instructions: Optional[str] = Field(None, max_length=2000)
    idempotencyKey: Optional[str] = Field(None, alias="idempotencyKey")
    context: Optional[Dict[str, Any]] = None
    runAsync: bool = Field(True, alias="runAsync")

    model_config = {"populate_by_name": True}


class AgenticTaskDetailResponse(BaseModel):
    task: AgenticTaskRecord
    steps: List[AgenticStepRecord]
    approvals: List[AgenticApprovalRecord]
    activity: List[AgenticAuditLogRecord]


class AgenticApprovalDecisionRequest(BaseModel):
    approved: bool
    decisionNote: Optional[str] = Field(None, alias="decisionNote", max_length=500)

    model_config = {"populate_by_name": True}


class AgenticPolicyCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    description: str = Field(..., min_length=2, max_length=500)
    actionCategory: str = Field(..., alias="actionCategory")
    autonomyLevel: AutonomyLevel = Field("REQUIRE_APPROVAL", alias="autonomyLevel")
    requiresApproval: bool = Field(True, alias="requiresApproval")
    scope: str = "global"
    conditions: Optional[Dict[str, Any]] = None
    enabled: bool = True

    model_config = {"populate_by_name": True}


class AgenticPolicyUpdateRequest(BaseModel):
    autonomyLevel: Optional[AutonomyLevel] = Field(None, alias="autonomyLevel")
    requiresApproval: Optional[bool] = Field(None, alias="requiresApproval")
    enabled: Optional[bool] = None
    conditions: Optional[Dict[str, Any]] = None

    model_config = {"populate_by_name": True}


async def _load_owned_task(
    repo: AgenticRepository, task_id: str, current_user: UserRecord
) -> AgenticTaskRecord:
    task = await repo.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Agentic task not found.")
    if current_user.role != "admin" and task.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Forbidden: You do not own this task.")
    return task


@router.post("/tasks", response_model=AgenticTaskDetailResponse, status_code=201)
async def create_agentic_task_v3(
    payload: AgenticTaskCreateRequest,
    background_tasks: BackgroundTasks,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> AgenticTaskDetailResponse:
    try:
        svc = AgenticOrchestratorService(session)
        task, steps = await svc.create_and_plan_task(
            current_user=current_user,
            objective=payload.objective,
            title=payload.title,
            instructions=payload.instructions,
            idempotency_key=payload.idempotencyKey,
            context=payload.context,
        )
        if not payload.runAsync and task.status == "READY":
            import uuid
            lease_worker = f"sync:{current_user.id}:{task.id}:{uuid.uuid4().hex[:8]}"
            claimed = await svc.repo.claim_runnable_task(
                worker_id=lease_worker,
                lease_seconds=60,
                task_id=task.id,
            )
            if claimed is not None:
                task = await svc.run_task_cycle(
                    task_id=task.id,
                    actor_id=current_user.id,
                    worker_id=lease_worker,
                    lease_seconds=60,
                )
            steps = await svc.repo.list_steps(task.id)
        elif payload.runAsync and task.status == "READY":
            background_tasks.add_task(dispatch_task_background, task.id)

        approvals = await svc.repo.list_approvals_for_task(task_id=task.id)
        activity = await svc.repo.list_audit_logs(task.id)
        return AgenticTaskDetailResponse(
            task=task, steps=steps, approvals=approvals, activity=activity
        )
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL agentic service is unavailable.")


@router.get("/tasks", response_model=List[AgenticTaskRecord])
async def list_agentic_tasks_v3(
    status: Optional[AgenticTaskStatus] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[AgenticTaskRecord]:
    try:
        return await AgenticRepository(session).list_tasks_for_user(
            user_id=current_user.id, status=status, limit=limit, offset=offset
        )
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL agentic service is unavailable.")


@router.get("/tasks/{task_id}", response_model=AgenticTaskDetailResponse)
async def get_agentic_task_v3(
    task_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> AgenticTaskDetailResponse:
    try:
        repo = AgenticRepository(session)
        task = await _load_owned_task(repo, task_id, current_user)
        steps = await repo.list_steps(task.id)
        approvals = await repo.list_approvals_for_task(task_id=task.id)
        if current_user.role != "admin":
            approvals = [a for a in approvals if a.user_id == current_user.id]
        activity = await repo.list_audit_logs(task.id)
        return AgenticTaskDetailResponse(
            task=task, steps=steps, approvals=approvals, activity=activity
        )
    except RepositoryError:
        raise HTTPException(status_code=503, detail="PostgreSQL agentic service is unavailable.")


@router.get("/tasks/{task_id}/steps", response_model=List[AgenticStepRecord])
async def get_agentic_task_steps_v3(
    task_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[AgenticStepRecord]:
    repo = AgenticRepository(session)
    await _load_owned_task(repo, task_id, current_user)
    return await repo.list_steps(task_id)


@router.get("/tasks/{task_id}/activity", response_model=List[AgenticAuditLogRecord])
async def get_agentic_task_activity_v3(
    task_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[AgenticAuditLogRecord]:
    repo = AgenticRepository(session)
    await _load_owned_task(repo, task_id, current_user)
    return await repo.list_audit_logs(task_id)


@router.post("/tasks/{task_id}/pause", response_model=AgenticTaskRecord)
async def pause_agentic_task_v3(
    task_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> AgenticTaskRecord:
    return await AgenticOrchestratorService(session).pause_task(
        task_id=task_id, current_user=current_user
    )


@router.post("/tasks/{task_id}/resume", response_model=AgenticTaskRecord)
async def resume_agentic_task_v3(
    task_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> AgenticTaskRecord:
    return await AgenticOrchestratorService(session).resume_task(
        task_id=task_id, current_user=current_user
    )


@router.post("/tasks/{task_id}/cancel", response_model=AgenticTaskRecord)
async def cancel_agentic_task_v3(
    task_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> AgenticTaskRecord:
    return await AgenticOrchestratorService(session).cancel_task(
        task_id=task_id, current_user=current_user
    )


@router.get("/approvals", response_model=List[AgenticApprovalRecord])
async def list_agentic_approvals_v3(
    status: Optional[ApprovalStatus] = Query(None),
    task_id: Optional[str] = Query(None),
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[AgenticApprovalRecord]:
    return await AgenticRepository(session).list_approvals_for_user(
        user_id=current_user.id, status=status, task_id=task_id
    )


@router.post("/approvals/{approval_id}/decision")
async def decide_agentic_approval_v3(
    approval_id: str,
    payload: AgenticApprovalDecisionRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    approval, task = await AgenticOrchestratorService(session).decide_approval(
        approval_id=approval_id,
        approved=payload.approved,
        decision_note=payload.decisionNote,
        current_user=current_user,
    )
    return {
        "approval": approval.model_dump(mode="json"),
        "task": task.model_dump(mode="json"),
    }


@router.get("/policies", response_model=List[AgenticPolicyRecord])
async def list_agentic_policies_v3(
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[AgenticPolicyRecord]:
    return await PolicyEngineService(session).get_or_create_default_policies(current_user.id)


@router.post("/policies", response_model=AgenticPolicyRecord, status_code=201)
async def create_agentic_policy_v3(
    payload: AgenticPolicyCreateRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> AgenticPolicyRecord:
    return await AgenticRepository(session).create_policy(
        user_id=current_user.id,
        name=payload.name,
        description=payload.description,
        action_category=payload.actionCategory,
        autonomy_level=payload.autonomyLevel,
        requires_approval=payload.requiresApproval,
        scope=payload.scope,
        conditions_json=payload.conditions or {},
        enabled=payload.enabled,
    )


@router.patch("/policies/{policy_id}", response_model=AgenticPolicyRecord)
async def update_agentic_policy_v3(
    policy_id: str,
    payload: AgenticPolicyUpdateRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> AgenticPolicyRecord:
    updated = await AgenticRepository(session).update_policy(
        policy_id=policy_id,
        user_id=current_user.id,
        autonomy_level=payload.autonomyLevel,
        requires_approval=payload.requiresApproval,
        enabled=payload.enabled,
        conditions_json=payload.conditions,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Policy not found.")
    return updated


class ScheduleRecalculateRequest(BaseModel):
    anchorIso: str = Field(..., min_length=8)


class ScheduleBundleResponse(BaseModel):
    schedule: AgenticScheduleRecord
    items: List[AgenticScheduleItemRecord]


class SchedulingWorkspaceResponse(BaseModel):
    integrationStatus: Dict[str, Any]
    schedules: List[ScheduleBundleResponse]


@router.get("/schedules", response_model=SchedulingWorkspaceResponse)
async def list_agentic_schedules_v3(
    task_id: Optional[str] = Query(None),
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> SchedulingWorkspaceResponse:
    svc = AutonomousSchedulingService(session)
    schedules = await svc.sched_repo.list_schedules_for_user(
        user_id=current_user.id, task_id=task_id
    )
    bundles: List[ScheduleBundleResponse] = []
    for sched in schedules:
        items = await svc.sched_repo.list_items(sched.id)
        bundles.append(ScheduleBundleResponse(schedule=sched, items=items))
    return SchedulingWorkspaceResponse(
        integrationStatus=svc.get_integration_status(current_user.id),
        schedules=bundles,
    )


@router.post("/schedules/{schedule_id}/recalculate", response_model=ScheduleBundleResponse)
async def recalculate_agentic_schedule_v3(
    schedule_id: str,
    payload: ScheduleRecalculateRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> ScheduleBundleResponse:
    svc = AutonomousSchedulingService(session)
    sched, items = await svc.recalculate_schedule_dates(
        schedule_id=schedule_id,
        new_anchor_iso=payload.anchorIso,
        current_user=current_user,
    )
    return ScheduleBundleResponse(schedule=sched, items=items)


@router.post("/schedule-items/{item_id}/sync", response_model=AgenticScheduleItemRecord)
async def sync_agentic_schedule_item_v3(
    item_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> AgenticScheduleItemRecord:
    svc = AutonomousSchedulingService(session)
    return await svc.sync_schedule_item(item_id=item_id, current_user=current_user)


@router.post("/schedule-items/{item_id}/cancel", response_model=AgenticScheduleItemRecord)
async def cancel_agentic_schedule_item_v3(
    item_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> AgenticScheduleItemRecord:
    svc = AutonomousSchedulingService(session)
    return await svc.cancel_schedule_item(item_id=item_id, current_user=current_user)


class CommsWorkspaceResponse(BaseModel):
    accounts: List[CommunicationAccountPublicRecord]
    contacts: List[CommunicationContactRecord]
    messages: List[CommunicationMessageRecord]
    followups: List[CommunicationFollowupRecord]


class GmailOAuthStartRequest(BaseModel):
    redirectUri: str = Field(..., min_length=5)


class GmailOAuthCallbackRequest(BaseModel):
    code: str = Field(..., min_length=2)
    redirectUri: str = Field(..., min_length=5)
    state: str = Field(..., min_length=8)


class CommsAttachmentInput(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    mime_type: Optional[str] = None
    content_base64: str = Field(..., min_length=1)


class CommsDraftRequest(BaseModel):
    recipientType: str = Field(..., min_length=2)
    recipientName: str = Field(..., min_length=1)
    recipientEmail: Optional[str] = None
    subject: str = Field(..., min_length=1)
    bodyText: str = Field(..., min_length=1)
    taskId: Optional[str] = None
    actionCategory: str = "external_email_send"
    attachments: List[CommsAttachmentInput] = Field(default_factory=list)


class InboundReplyRequest(BaseModel):
    senderEmail: str = Field(..., min_length=3)
    subject: str = Field(..., min_length=1)
    bodyText: str = Field(..., min_length=1)
    providerMessageId: Optional[str] = None


@router.get("/comms", response_model=CommsWorkspaceResponse)
async def list_agentic_comms_v3(
    task_id: Optional[str] = Query(None),
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CommsWorkspaceResponse:
    svc = AutonomousCommsService(session)
    return CommsWorkspaceResponse(
        accounts=await svc.comms_repo.list_accounts_for_user(current_user.id),
        contacts=await svc.comms_repo.list_contacts_for_user(current_user.id),
        messages=await svc.comms_repo.list_messages_for_user(user_id=current_user.id, task_id=task_id),
        followups=await svc.comms_repo.list_followups_for_user(current_user.id),
    )


@router.get("/comms/accounts", response_model=List[CommunicationAccountPublicRecord])
async def list_my_comms_accounts_v3(
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[CommunicationAccountPublicRecord]:
    svc = AutonomousCommsService(session)
    return await svc.comms_repo.list_accounts_for_user(current_user.id)


@router.post("/comms/oauth/gmail/start")
async def start_gmail_oauth_v3(
    payload: GmailOAuthStartRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, str]:
    svc = AutonomousCommsService(session)
    return await svc.start_gmail_oauth(user_id=current_user.id, redirect_uri=payload.redirectUri)


@router.post("/comms/oauth/gmail/callback", response_model=CommunicationAccountPublicRecord)
async def complete_gmail_oauth_v3(
    payload: GmailOAuthCallbackRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CommunicationAccountPublicRecord:
    svc = AutonomousCommsService(session)
    return await svc.complete_gmail_oauth(
        user_id=current_user.id,
        code=payload.code,
        redirect_uri=payload.redirectUri,
        state=payload.state,
        require_state=True,
    )


@router.post("/comms/accounts/{account_id}/sync-inbox")
async def sync_gmail_inbox_v3(
    account_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = AutonomousCommsService(session)
    return await svc.sync_incoming_gmail(current_user=current_user, account_id=account_id)


class CivicAssessRequest(BaseModel):
    eventId: Optional[str] = None
    city: Optional[str] = None
    venueType: Optional[str] = None
    expectedAttendance: Optional[int] = None
    eventDate: Optional[str] = None
    usesAmplifiedSound: bool = True
    title: Optional[str] = None
    authorityEmail: Optional[str] = None
    eventType: Optional[str] = None
    eventModel: Optional[str] = None
    indoorOutdoor: Optional[str] = None
    performanceCategory: Optional[str] = None
    eventTime: Optional[str] = None
    durationHours: Optional[float] = None
    hasTemporaryStructures: bool = False
    hasFoodOrFundraising: bool = False
    submissionChannel: Optional[str] = None


class CivicDocumentPrepareRequest(BaseModel):
    documentTitle: Optional[str] = None
    applicationData: Dict[str, Any] = Field(default_factory=dict)


class CivicCaseSubmitRequest(BaseModel):
    channel: str = "manual"
    approvalId: Optional[str] = None
    subject: Optional[str] = None
    body: Optional[str] = None
    portalFlags: Dict[str, Any] = Field(default_factory=dict)
    dispatchImmediately: bool = False
    idempotencyKey: Optional[str] = None


class CivicCaseReminderRequest(BaseModel):
    title: str
    targetDate: str
    targetTime: str = "09:00"
    advanceHours: int = 24


class CivicCaseTransitionRequest(BaseModel):
    newStatus: CivicCaseStatus
    note: Optional[str] = None
    approvalEvidence: Optional[Dict[str, Any]] = None


class CivicCaseDetailResponse(BaseModel):
    case: CivicPermissionCaseRecord
    activities: List[CivicCaseActivityRecord]


@router.post("/civic-cases/assess")
async def assess_civic_permissions_v3(
    payload: CivicAssessRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = CivicPermissionService(session)
    return await svc.assess_event_permissions(
        current_user=current_user,
        event_id=payload.eventId,
        city=payload.city,
        venue_type=payload.venueType,
        expected_attendance=payload.expectedAttendance,
        event_date=payload.eventDate,
        uses_amplified_sound=payload.usesAmplifiedSound,
        title=payload.title,
        event_type=payload.eventType,
        event_model=payload.eventModel,
        indoor_outdoor=payload.indoorOutdoor,
        performance_category=payload.performanceCategory,
        event_time=payload.eventTime,
        duration_hours=payload.durationHours,
        has_temporary_structures=payload.hasTemporaryStructures,
        has_food_or_fundraising=payload.hasFoodOrFundraising,
    )


@router.get("/civic-authorities")
async def list_civic_authorities_v3(
    jurisdiction: Optional[str] = Query(None),
    city: Optional[str] = Query(None),
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    from app.repositories.civic_authorities import CivicAuthoritiesRepository

    repo = CivicAuthoritiesRepository(session)
    rows = await repo.list_authorities(jurisdiction=jurisdiction or city)
    return [r.model_dump(mode="json") for r in rows]


@router.post("/civic-cases", response_model=CivicPermissionCaseRecord, status_code=201)
async def create_civic_case_v3(
    payload: CivicAssessRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CivicPermissionCaseRecord:
    svc = CivicPermissionService(session)
    return await svc.create_case_from_assessment(
        current_user=current_user,
        event_id=payload.eventId,
        city=payload.city,
        venue_type=payload.venueType,
        expected_attendance=payload.expectedAttendance,
        event_date=payload.eventDate,
        authority_email=payload.authorityEmail,
        title=payload.title,
        uses_amplified_sound=payload.usesAmplifiedSound,
        event_type=payload.eventType,
        event_model=payload.eventModel,
        indoor_outdoor=payload.indoorOutdoor,
        performance_category=payload.performanceCategory,
        event_time=payload.eventTime,
        duration_hours=payload.durationHours,
        has_temporary_structures=payload.hasTemporaryStructures,
        has_food_or_fundraising=payload.hasFoodOrFundraising,
        submission_channel=payload.submissionChannel,
    )


@router.get("/civic-cases", response_model=List[CivicPermissionCaseRecord])
async def list_civic_cases_v3(
    event_id: Optional[str] = Query(None),
    status: Optional[CivicCaseStatus] = Query(None),
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[CivicPermissionCaseRecord]:
    svc = CivicPermissionService(session)
    return await svc.cases_repo.list_cases_for_user(
        user_id=current_user.id, event_id=event_id, status=status
    )


@router.get("/civic-cases/{case_id}", response_model=CivicCaseDetailResponse)
async def get_civic_case_v3(
    case_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CivicCaseDetailResponse:
    svc = CivicPermissionService(session)
    case = await svc.cases_repo.get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Civic permission case not found.")
    if current_user.role != "admin" and case.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Forbidden: You do not own this civic case.")
    acts = await svc.cases_repo.list_activities(case_id)
    return CivicCaseDetailResponse(case=case, activities=acts)


@router.post("/civic-cases/{case_id}/transition", response_model=CivicPermissionCaseRecord)
async def transition_civic_case_v3(
    case_id: str,
    payload: CivicCaseTransitionRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CivicPermissionCaseRecord:
    svc = CivicPermissionService(session)
    return await svc.transition_case(
        case_id=case_id,
        new_status=payload.newStatus,
        current_user=current_user,
        note=payload.note,
        approval_evidence=payload.approvalEvidence,
    )


@router.post("/civic-cases/{case_id}/correspondence")
async def prepare_civic_correspondence_v3(
    case_id: str,
    recipient_email: Optional[str] = Query(None),
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = CivicPermissionService(session)
    return await svc.prepare_authority_correspondence(
        case_id=case_id, current_user=current_user, recipient_email=recipient_email
    )


@router.post("/civic-cases/{case_id}/documents")
async def prepare_civic_document_v3(
    case_id: str,
    payload: CivicDocumentPrepareRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = CivicPermissionService(session)
    res = await svc.prepare_application_document(
        case_id=case_id,
        current_user=current_user,
        document_title=payload.documentTitle,
        application_data=payload.applicationData,
    )
    return {
        "case": res["case"].model_dump(mode="json"),
        "document": res["document"].model_dump(mode="json"),
        "validation_report": res["validation_report"],
    }


@router.get("/civic-cases/{case_id}/documents")
async def list_civic_documents_v3(
    case_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    svc = CivicPermissionService(session)
    docs = await svc.list_case_documents(case_id=case_id, current_user=current_user)
    return [d.model_dump(mode="json") for d in docs]


@router.post("/civic-cases/{case_id}/submit")
async def submit_civic_case_v3(
    case_id: str,
    payload: CivicCaseSubmitRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = CivicPermissionService(session)
    res = await svc.submit_permission_case(
        case_id=case_id,
        current_user=current_user,
        channel=payload.channel,
        approval_id=payload.approvalId,
        subject=payload.subject,
        body=payload.body,
        portal_flags=payload.portalFlags,
        dispatch_immediately=payload.dispatchImmediately,
        idempotency_key=payload.idempotencyKey,
    )
    return {
        "case": res["case"].model_dump(mode="json"),
        "submission_result": res["submission_result"],
    }


@router.post("/civic-cases/{case_id}/reminders")
async def schedule_civic_reminder_v3(
    case_id: str,
    payload: CivicCaseReminderRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    svc = CivicPermissionService(session)
    res = await svc.schedule_case_followup_reminder(
        case_id=case_id,
        current_user=current_user,
        title=payload.title,
        target_date=payload.targetDate,
        target_time=payload.targetTime,
        advance_hours=payload.advanceHours,
    )
    return {
        "case": res["case"].model_dump(mode="json"),
        "reminder_id": res["reminder_id"],
        "timezone": res["timezone"],
        "utc_iso": res["utc_iso"],
        "local_iso": res["local_iso"],
    }


@router.delete("/comms/accounts/{account_id}", response_model=CommunicationAccountPublicRecord)
async def revoke_comms_account_v3(
    account_id: str,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CommunicationAccountPublicRecord:
    svc = AutonomousCommsService(session)
    return await svc.revoke_account(account_id=account_id, current_user=current_user)


@router.post("/comms/messages", response_model=CommunicationMessageRecord, status_code=201)
async def prepare_comms_draft_v3(
    payload: CommsDraftRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CommunicationMessageRecord:
    svc = AutonomousCommsService(session)
    return await svc.prepare_draft(
        current_user=current_user,
        recipient_type=payload.recipientType,
        recipient_name=payload.recipientName,
        recipient_email=payload.recipientEmail,
        subject=payload.subject,
        body_text=payload.bodyText,
        task_id=payload.taskId,
        attachments=[a.model_dump() for a in payload.attachments],
        action_category=payload.actionCategory,
    )


@router.delete(
    "/comms/messages/{message_id}/attachments/{attachment_id}",
    response_model=CommunicationMessageRecord,
)
async def remove_comms_attachment_v3(
    message_id: str,
    attachment_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CommunicationMessageRecord:
    svc = AutonomousCommsService(session)
    return await svc.remove_attachment(
        message_id=message_id,
        attachment_id=attachment_id,
        current_user=current_user,
    )


@router.post("/comms/messages/{message_id}/send", response_model=CommunicationMessageRecord)
async def send_comms_message_v3(
    message_id: str,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CommunicationMessageRecord:
    svc = AutonomousCommsService(session)
    return await svc.dispatch_message(message_id=message_id, current_user=current_user)


@router.post("/comms/threads/{thread_id}/reply-inbound", response_model=CommunicationMessageRecord)
async def process_inbound_reply_v3(
    thread_id: str,
    payload: InboundReplyRequest,
    current_user: UserRecord = Depends(_require_agentic_operator),
    session: AsyncSession = Depends(get_pg_db_required),
) -> CommunicationMessageRecord:
    svc = AutonomousCommsService(session)
    return await svc.process_incoming_reply(
        thread_id=thread_id,
        sender_email=payload.senderEmail,
        subject=payload.subject,
        body_text=payload.bodyText,
        provider_message_id=payload.providerMessageId,
        current_user=current_user,
    )


class DelegationCreateRequest(BaseModel):
    target_user_id: str = Field(..., min_length=1, max_length=80)
    specialist_agent: str = Field(..., min_length=1, max_length=64)
    permitted_actions: List[str] = Field(..., min_length=1)
    expires_in_minutes: int = Field(default=60, ge=1, le=43200)
    resource_type: Optional[str] = Field(default=None, max_length=64)
    resource_id: Optional[str] = Field(default=None, max_length=120)
    objective_scope: Optional[str] = Field(default=None, max_length=255)


class DelegationActionRequest(BaseModel):
    note: Optional[str] = Field(default=None, max_length=500)


@router.post("/delegations", status_code=201)
async def request_delegation_v3(
    payload: DelegationCreateRequest,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    from app.services.pg_delegation_service import DelegationService

    dlg = await DelegationService(session).request_delegation(
        requesting_user=current_user,
        target_user_id=payload.target_user_id,
        specialist_agent=payload.specialist_agent,
        permitted_actions=payload.permitted_actions,
        expires_in_minutes=payload.expires_in_minutes,
        resource_type=payload.resource_type,
        resource_id=payload.resource_id,
        objective_scope=payload.objective_scope,
    )
    await session.commit()
    return dlg.model_dump(mode="json")


@router.get("/delegations")
async def list_delegations_v3(
    status: Optional[str] = Query(None),
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> List[Dict[str, Any]]:
    from app.repositories.delegations import PrincipalDelegationRepository

    rows = await PrincipalDelegationRepository(session).list_delegations_for_user(
        current_user.id, status=status
    )
    return [r.model_dump(mode="json") for r in rows]


@router.post("/delegations/{delegation_id}/approve")
async def approve_delegation_v3(
    delegation_id: str,
    payload: Optional[DelegationActionRequest] = None,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    from app.services.pg_delegation_service import DelegationService

    dlg = await DelegationService(session).grant_delegation(
        delegation_id=delegation_id,
        granting_user=current_user,
        consent_note=payload.note if payload else None,
    )
    await session.commit()
    return dlg.model_dump(mode="json")


@router.post("/delegations/{delegation_id}/revoke")
async def revoke_delegation_v3(
    delegation_id: str,
    payload: Optional[DelegationActionRequest] = None,
    current_user: UserRecord = Depends(get_pg_current_user),
    session: AsyncSession = Depends(get_pg_db_required),
) -> Dict[str, Any]:
    from app.services.pg_delegation_service import DelegationService

    dlg = await DelegationService(session).revoke_delegation(
        delegation_id=delegation_id,
        actor_user=current_user,
        reason=payload.note if payload else None,
    )
    await session.commit()
    return dlg.model_dump(mode="json")
