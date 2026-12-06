"""PostgreSQL-backed CivicAssist specialist toolset (Task 24D.2).

Reuses the existing RAG implementation (`retrieve_civic_guidance_rag`), civic helpers,
`CivicCasesRepository`, and `CivicPermissionService`. Never sends external correspondence directly.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional
from pydantic import BaseModel, Field

from app.agents.civic_assist.rag import retrieve_civic_guidance_rag
from app.agents.civic_assist.tools import (
    classify_venue,
    generate_permission_checklist,
    retrieve_permission_guidelines,
)
from app.agents.pg_tools_base import (
    SpecialistToolSpec,
    ToolHandlerOutput,
    TrustedToolContext,
    build_adk_function_tools,
)
from app.repositories.civic_cases import VALID_CASE_TRANSITIONS, CivicCasesRepository
from app.schemas.agentic_execution import ToolMetadata
from app.services.pg_civic_permission_service import CivicPermissionService


class SearchCivicGuidanceInput(BaseModel):
    query: str = Field(..., min_length=2, max_length=300)
    city: Optional[str] = Field(default=None, max_length=100)
    venue_type: Optional[str] = Field(default=None, max_length=100)
    max_evidence_items: int = Field(default=3, ge=1, le=6)


class SearchCivicGuidanceOutput(BaseModel):
    classification: Optional[Dict[str, Any]] = None
    guidelines: Optional[Dict[str, Any]] = None
    retrieved_evidence: List[Dict[str, Any]] = Field(default_factory=list)
    retrieval_mode: str
    general_recommendations: List[str] = Field(default_factory=list)
    missing_information: List[str] = Field(default_factory=list)
    legal_disclaimer: str


class ListCivicCasesInput(BaseModel):
    event_id: Optional[str] = Field(default=None, max_length=120)
    limit: int = Field(default=20, ge=1, le=50)


class CivicCaseSummaryItem(BaseModel):
    id: str
    title: str
    city: str
    status: str
    event_id: Optional[str] = None
    authority_name: Optional[str] = None


class ListCivicCasesOutput(BaseModel):
    cases_found: int = Field(..., ge=0)
    cases: List[CivicCaseSummaryItem] = Field(default_factory=list)


class GetCivicCaseStatusInput(BaseModel):
    case_id: str = Field(..., min_length=1, max_length=120)


class CivicCaseStatusOutput(BaseModel):
    id: str
    user_id: str
    title: str
    city: str
    status: str
    permitted_next_statuses: List[str] = Field(default_factory=list)
    checklist_items: List[Dict[str, Any]] = Field(default_factory=list)
    source_citations: List[Dict[str, Any]] = Field(default_factory=list)
    unknown_requirements: List[str] = Field(default_factory=list)
    activities_count: int = Field(..., ge=0)


class PrepareCivicChecklistInput(BaseModel):
    city: str = Field(..., min_length=2, max_length=100)
    venue_name: Optional[str] = Field(default=None, max_length=200)
    venue_type: str = Field(default="Acoustic Hall", max_length=100)
    expected_audience: Optional[int] = Field(default=None, ge=0, le=100000)
    event_id: Optional[str] = Field(default=None, max_length=120)
    title: Optional[str] = Field(default=None, max_length=160)


class PrepareCivicChecklistOutput(BaseModel):
    civic_case_id: str
    case_status: str
    classification: Dict[str, Any]
    checklist: Dict[str, Any]
    missing_inputs: List[str] = Field(default_factory=list)
    external_correspondence_sent: bool = False


async def _handle_search_civic_guidance(
    ctx: TrustedToolContext, params: SearchCivicGuidanceInput
) -> ToolHandlerOutput:
    rag = retrieve_civic_guidance_rag(
        query=params.query,
        city=params.city,
        venue_type=params.venue_type,
        max_evidence_items=params.max_evidence_items,
    )
    classification = classify_venue(venue_type=params.venue_type) if params.venue_type else None
    guidelines = (
        retrieve_permission_guidelines(classification["classified_category"])
        if classification
        else None
    )
    return ToolHandlerOutput(
        data=SearchCivicGuidanceOutput(
            classification=classification,
            guidelines=guidelines,
            retrieved_evidence=list(rag.get("retrieved_evidence") or []),
            retrieval_mode=str(rag.get("retrieval_mode") or "chromadb_semantic"),
            general_recommendations=list(rag.get("general_recommendations") or []),
            missing_information=list(rag.get("missing_information") or []),
            legal_disclaimer=str(
                rag.get("legal_disclaimer")
                or "Sample guidance only; organisers must verify statutory rules with local authorities."
            ),
        ),
        sources=["rag:civic_guidance_corpus"],
    )


async def _handle_list_civic_cases(ctx: TrustedToolContext, params: ListCivicCasesInput) -> ToolHandlerOutput:
    repo = CivicCasesRepository(ctx.session)
    cases = await repo.list_cases_for_user(
        user_id=ctx.current_user.id,
        event_id=params.event_id,
        limit=params.limit,
    )
    items = [
        CivicCaseSummaryItem(
            id=c.id,
            title=c.title,
            city=c.city,
            status=c.status,
            event_id=c.event_id,
            authority_name=c.authority_name,
        )
        for c in cases
    ]
    return ToolHandlerOutput(
        data=ListCivicCasesOutput(cases_found=len(items), cases=items),
        sources=["postgresql:civic_permission_cases"],
    )


async def _handle_get_civic_case_status(
    ctx: TrustedToolContext, params: GetCivicCaseStatusInput
) -> ToolHandlerOutput:
    repo = CivicCasesRepository(ctx.session)
    c = await repo.get_case(params.case_id)
    if c is None:
        raise ValueError(f"Civic permission case '{params.case_id}' not found.")
    if ctx.current_user.role != "admin" and c.user_id != ctx.current_user.id:
        raise PermissionError("Forbidden: You do not own this civic permission case.")
    activities = await repo.list_activities(c.id)
    permitted = sorted(VALID_CASE_TRANSITIONS.get(c.status, frozenset()))
    return ToolHandlerOutput(
        data=CivicCaseStatusOutput(
            id=c.id,
            user_id=c.user_id,
            title=c.title,
            city=c.city,
            status=c.status,
            permitted_next_statuses=permitted,
            checklist_items=list(c.checklist_items),
            source_citations=list(c.source_citations),
            unknown_requirements=list(c.unknown_requirements),
            activities_count=len(activities),
        ),
        sources=["postgresql:civic_permission_cases", "postgresql:civic_permission_case_activities"],
    )


async def _handle_prepare_civic_checklist(
    ctx: TrustedToolContext, params: PrepareCivicChecklistInput
) -> ToolHandlerOutput:
    missing: List[str] = []
    if not params.venue_name:
        missing.append("venue_name")
    if params.expected_audience is None:
        missing.append("expected_audience")

    classification = classify_venue(venue_type=params.venue_type, is_public_space=False)
    checklist = generate_permission_checklist(
        venue_name=params.venue_name or "Unspecified Venue (Organiser Confirmation Required)",
        venue_type=params.venue_type,
        expected_audience=params.expected_audience or 0,
        uses_amplified_sound=True,
    )
    civic_svc = CivicPermissionService(ctx.session, email_provider=ctx.email_provider)
    idem = f"tool_civic:{ctx.task_id or ctx.current_user.id}:{params.city}:{params.venue_type}"
    c_case = await civic_svc.create_case_from_assessment(
        current_user=ctx.current_user,
        event_id=params.event_id,
        task_id=ctx.task_id,
        city=params.city,
        venue_type=params.venue_type,
        title=params.title or f"Civic Permissions ({params.city})",
        idempotency_key=idem,
    )
    return ToolHandlerOutput(
        data=PrepareCivicChecklistOutput(
            civic_case_id=c_case.id,
            case_status=c_case.status,
            classification=classification,
            checklist=checklist,
            missing_inputs=missing,
            external_correspondence_sent=False,
        ),
        sources=["postgresql:civic_permission_cases", "rag:civic_guidance_corpus"],
    )


CIVIC_ASSIST_PG_TOOLS: List[SpecialistToolSpec] = [
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_search_civic_guidance",
            specialist_owner="civic_assist",
            purpose="Search source-attributed civic guidance and venue classification without fabricating legal clearance.",
            input_schema_name="SearchCivicGuidanceInput",
            output_schema_name="SearchCivicGuidanceOutput",
            data_sources=["rag:civic_guidance_corpus"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=SearchCivicGuidanceInput,
        output_model=SearchCivicGuidanceOutput,
        handler=_handle_search_civic_guidance,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_list_civic_cases",
            specialist_owner="civic_assist",
            purpose="List civic permission cases owned by the authenticated user.",
            input_schema_name="ListCivicCasesInput",
            output_schema_name="ListCivicCasesOutput",
            data_sources=["postgresql:civic_permission_cases"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=ListCivicCasesInput,
        output_model=ListCivicCasesOutput,
        handler=_handle_list_civic_cases,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_civic_case_status",
            specialist_owner="civic_assist",
            purpose="Retrieve civic permission case status, citations, unknowns, and permitted transitions.",
            input_schema_name="GetCivicCaseStatusInput",
            output_schema_name="CivicCaseStatusOutput",
            data_sources=["postgresql:civic_permission_cases", "postgresql:civic_permission_case_activities"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=GetCivicCaseStatusInput,
        output_model=CivicCaseStatusOutput,
        handler=_handle_get_civic_case_status,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_prepare_civic_checklist_and_case",
            specialist_owner="civic_assist",
            purpose="Prepare a compliance checklist and persist/retrieve a civic permission case without sending external correspondence.",
            input_schema_name="PrepareCivicChecklistInput",
            output_schema_name="PrepareCivicChecklistOutput",
            data_sources=["postgresql:civic_permission_cases", "rag:civic_guidance_corpus"],
            required_permissions=["organiser", "admin"],
            action_kind="proposed_action",
            requires_approval=False,
        ),
        input_model=PrepareCivicChecklistInput,
        output_model=PrepareCivicChecklistOutput,
        handler=_handle_prepare_civic_checklist,
    ),
]


def get_civic_assist_adk_tools(*, ctx_provider: Callable[[], TrustedToolContext]) -> List[Any]:
    return build_adk_function_tools(CIVIC_ASSIST_PG_TOOLS, ctx_provider=ctx_provider)
