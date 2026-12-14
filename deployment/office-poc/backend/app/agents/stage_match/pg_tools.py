"""PostgreSQL-backed StageMatch specialist toolset (Task 24D.2).

Replaces legacy SQLite queries with StageVenuesRepository and PerformerProfilesRepository.
Does not fabricate venues or performers; treats missing capacity/availability as unknown.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional
from pydantic import BaseModel, Field

from app.agents.pg_tools_base import (
    SpecialistToolSpec,
    ToolHandlerOutput,
    TrustedToolContext,
    build_adk_function_tools,
)
from app.repositories.performer_profiles import PerformerProfilesRepository
from app.repositories.stage_venues import StageVenueRecord, StageVenuesRepository
from app.schemas.agentic_execution import ToolMetadata


class SearchVenuesInput(BaseModel):
    city: Optional[str] = Field(default=None, max_length=100)
    min_capacity: Optional[int] = Field(default=None, ge=1, le=100000)
    availability_status: Optional[str] = Field(default=None, max_length=50)
    event_category: Optional[str] = Field(default=None, max_length=80)
    search: Optional[str] = Field(default=None, max_length=120)
    include_own_unpublished: bool = False
    limit: int = Field(default=10, ge=1, le=25)


class VenueSummaryItem(BaseModel):
    id: str
    name: str
    venue_type: str
    city: str
    neighborhood: str
    seated_capacity: Optional[int] = None
    standing_capacity: Optional[int] = None
    availability_status: Optional[str] = None
    suitable_categories: List[str] = Field(default_factory=list)
    is_published: bool
    missing_data: List[str] = Field(default_factory=list)


class SearchVenuesOutput(BaseModel):
    venues_found: int = Field(..., ge=0)
    venues: List[VenueSummaryItem] = Field(default_factory=list)


class GetVenueDetailsInput(BaseModel):
    venue_id: str = Field(..., min_length=1, max_length=120)


class VenueDetailOutput(BaseModel):
    id: str
    name: str
    venue_type: str
    city: str
    neighborhood: str
    address: str
    seated_capacity: Optional[int] = None
    standing_capacity: Optional[int] = None
    availability_status: Optional[str] = None
    suitable_categories: List[str] = Field(default_factory=list)
    amenities: List[str] = Field(default_factory=list)
    is_published: bool
    status: str
    missing_data: List[str] = Field(default_factory=list)


class SearchPerformersInput(BaseModel):
    art_form: Optional[str] = Field(default=None, max_length=80)
    verified_only: bool = True
    search: Optional[str] = Field(default=None, max_length=120)
    limit: int = Field(default=10, ge=1, le=25)


class PerformerSummaryItem(BaseModel):
    id: str
    name: str
    handle: str
    art_form: str
    verified: bool
    city: Optional[str] = None


class SearchPerformersOutput(BaseModel):
    performers_found: int = Field(..., ge=0)
    performers: List[PerformerSummaryItem] = Field(default_factory=list)


class GetPerformerDetailsInput(BaseModel):
    profile_id: str = Field(..., min_length=1, max_length=120)


class PerformerDetailOutput(BaseModel):
    id: str
    user_id: str
    name: str
    handle: str
    art_form: str
    bio: Optional[str] = None
    verified: bool


class ScoreVenueMatchInput(BaseModel):
    venue_id: str = Field(..., min_length=1, max_length=120)
    target_city: Optional[str] = Field(default=None, max_length=100)
    expected_attendance: Optional[int] = Field(default=None, ge=1, le=100000)
    event_category: Optional[str] = Field(default=None, max_length=80)


class ScoreVenueMatchOutput(BaseModel):
    venue_id: str
    venue_name: str
    match_score: int = Field(..., ge=0, le=100)
    capacity_fit: Optional[bool] = None
    score_breakdown: Dict[str, int] = Field(default_factory=dict)
    explanation: List[str] = Field(default_factory=list)
    missing_data: List[str] = Field(default_factory=list)


def _venue_missing_data(v: StageVenueRecord) -> List[str]:
    missing: List[str] = []
    if v.seated_capacity is None or v.seated_capacity <= 0:
        missing.append("seated_capacity")
    if not v.availability_status or not v.availability_status.strip():
        missing.append("availability_status")
    if not v.suitable_categories:
        missing.append("suitable_categories")
    return missing


def compute_deterministic_venue_score(
    venue: StageVenueRecord,
    *,
    target_city: Optional[str] = None,
    expected_attendance: Optional[int] = None,
    event_category: Optional[str] = None,
) -> ScoreVenueMatchOutput:
    """Deterministically score a PostgreSQL StageVenueRecord without fabricating missing fields."""
    missing = _venue_missing_data(venue)
    breakdown: Dict[str, int] = {"base_registry": 25}
    explanation: List[str] = ["Registered PostgreSQL venue (+25)."]

    if target_city and venue.city.strip().lower() == target_city.strip().lower():
        breakdown["city_match"] = 25
        explanation.append(f"City matches '{target_city}' (+25).")
    else:
        breakdown["city_match"] = 0

    avail = (venue.availability_status or "").strip().lower()
    if avail == "open_slots":
        breakdown["availability"] = 20
        explanation.append("Venue has open_slots availability (+20).")
    elif not avail:
        breakdown["availability"] = 0
        explanation.append("Availability status unknown (+0).")
    else:
        breakdown["availability"] = 0
        explanation.append(f"Availability status is '{avail}' (+0).")

    if event_category and any(event_category.strip().lower() in c.lower() for c in venue.suitable_categories):
        breakdown["category_match"] = 15
        explanation.append(f"Supports category '{event_category}' (+15).")
    elif not venue.suitable_categories:
        breakdown["category_match"] = 0
        explanation.append("Suitable categories unknown (+0).")
    else:
        breakdown["category_match"] = 0

    cap_fit: Optional[bool] = None
    if expected_attendance is not None:
        if venue.seated_capacity is None or venue.seated_capacity <= 0:
            cap_fit = None
            breakdown["capacity_fit"] = 0
            explanation.append("Seated capacity unknown; cannot confirm attendance fit (+0).")
        elif venue.seated_capacity >= expected_attendance:
            cap_fit = True
            breakdown["capacity_fit"] = 15
            explanation.append(
                f"Seated capacity ({venue.seated_capacity}) fits expected attendance ({expected_attendance}) (+15)."
            )
        else:
            cap_fit = False
            breakdown["capacity_fit"] = 0
            explanation.append(
                f"Seated capacity ({venue.seated_capacity}) is below expected attendance ({expected_attendance}) (+0)."
            )
    else:
        breakdown["capacity_fit"] = 0

    total = min(100, sum(breakdown.values()))
    return ScoreVenueMatchOutput(
        venue_id=venue.id,
        venue_name=venue.name,
        match_score=total,
        capacity_fit=cap_fit,
        score_breakdown=breakdown,
        explanation=explanation,
        missing_data=missing,
    )


def _can_view_venue(venue: StageVenueRecord, ctx: TrustedToolContext) -> bool:
    if venue.is_published and venue.status == "published":
        return True
    if ctx.current_user.role == "admin":
        return True
    return venue.provider_id == ctx.current_user.id


async def _handle_search_venues(ctx: TrustedToolContext, params: SearchVenuesInput) -> ToolHandlerOutput:
    repo = StageVenuesRepository(ctx.session)
    if params.include_own_unpublished:
        venues = await repo.list_venues(
            provider_id=None if ctx.current_user.role == "admin" else ctx.current_user.id,
            city=params.city,
            min_capacity=params.min_capacity,
            availability_status=params.availability_status,
            search=params.search,
            limit=params.limit,
        )
    else:
        venues = await repo.list_venues(
            city=params.city,
            is_published=True,
            min_capacity=params.min_capacity,
            availability_status=params.availability_status,
            search=params.search,
            limit=params.limit,
        )

    if params.event_category:
        cat_l = params.event_category.strip().lower()
        venues = [
            v for v in venues if any(cat_l in c.lower() for c in v.suitable_categories)
        ]

    items = [
        VenueSummaryItem(
            id=v.id,
            name=v.name,
            venue_type=v.venue_type,
            city=v.city,
            neighborhood=v.neighborhood,
            seated_capacity=v.seated_capacity if (v.seated_capacity and v.seated_capacity > 0) else None,
            standing_capacity=v.standing_capacity if (v.standing_capacity and v.standing_capacity > 0) else None,
            availability_status=v.availability_status or None,
            suitable_categories=list(v.suitable_categories),
            is_published=v.is_published,
            missing_data=_venue_missing_data(v),
        )
        for v in venues
    ]
    warnings = []
    if not items:
        warnings.append("No matching PostgreSQL venues found for the requested filters.")
    return ToolHandlerOutput(
        data=SearchVenuesOutput(venues_found=len(items), venues=items),
        sources=["postgresql:stage_venues"],
        warnings=warnings,
    )


async def _handle_get_venue_details(ctx: TrustedToolContext, params: GetVenueDetailsInput) -> ToolHandlerOutput:
    repo = StageVenuesRepository(ctx.session)
    v = await repo.get_by_id(params.venue_id)
    if v is None:
        raise ValueError(f"Venue '{params.venue_id}' not found.")
    if not _can_view_venue(v, ctx):
        raise PermissionError(f"Forbidden: You do not have access to unpublished venue '{params.venue_id}'.")
    return ToolHandlerOutput(
        data=VenueDetailOutput(
            id=v.id,
            name=v.name,
            venue_type=v.venue_type,
            city=v.city,
            neighborhood=v.neighborhood,
            address=v.address,
            seated_capacity=v.seated_capacity if (v.seated_capacity and v.seated_capacity > 0) else None,
            standing_capacity=v.standing_capacity if (v.standing_capacity and v.standing_capacity > 0) else None,
            availability_status=v.availability_status or None,
            suitable_categories=list(v.suitable_categories),
            amenities=list(v.amenities),
            is_published=v.is_published,
            status=v.status,
            missing_data=_venue_missing_data(v),
        ),
        sources=["postgresql:stage_venues"],
    )


async def _handle_search_performers(ctx: TrustedToolContext, params: SearchPerformersInput) -> ToolHandlerOutput:
    repo = PerformerProfilesRepository(ctx.session)
    profiles = await repo.list_profiles(
        art_form=params.art_form,
        verified=True if params.verified_only else None,
        search=params.search,
        limit=params.limit,
    )
    items = [
        PerformerSummaryItem(
            id=p.id,
            name=p.name,
            handle=p.handle,
            art_form=p.art_form,
            verified=p.verified,
        )
        for p in profiles
    ]
    return ToolHandlerOutput(
        data=SearchPerformersOutput(performers_found=len(items), performers=items),
        sources=["postgresql:performer_profiles"],
    )


async def _handle_get_performer_details(ctx: TrustedToolContext, params: GetPerformerDetailsInput) -> ToolHandlerOutput:
    repo = PerformerProfilesRepository(ctx.session)
    p = await repo.get_by_id(params.profile_id)
    if p is None:
        raise ValueError(f"Performer profile '{params.profile_id}' not found.")
    return ToolHandlerOutput(
        data=PerformerDetailOutput(
            id=p.id,
            user_id=p.user_id,
            name=p.name,
            handle=p.handle,
            art_form=p.art_form,
            bio=p.bio,
            verified=p.verified,
        ),
        sources=["postgresql:performer_profiles"],
    )


async def _handle_score_venue_match(ctx: TrustedToolContext, params: ScoreVenueMatchInput) -> ToolHandlerOutput:
    repo = StageVenuesRepository(ctx.session)
    v = await repo.get_by_id(params.venue_id)
    if v is None:
        raise ValueError(f"Venue '{params.venue_id}' not found.")
    if not _can_view_venue(v, ctx):
        raise PermissionError(f"Forbidden: You do not have access to unpublished venue '{params.venue_id}'.")
    scored = compute_deterministic_venue_score(
        v,
        target_city=params.target_city,
        expected_attendance=params.expected_attendance,
        event_category=params.event_category,
    )
    return ToolHandlerOutput(data=scored, sources=["postgresql:stage_venues"])


class AssessVenueSuitabilityInput(BaseModel):
    venue_id: str
    performance_genre: str
    expected_audience: int
    city: Optional[str] = None
    required_equipment: List[str] = Field(default_factory=list)


class AssessVenueSuitabilityOutput(BaseModel):
    venue_id: str
    suitability_score: float
    suitable: bool
    reasons: List[str] = Field(default_factory=list)
    missing_requirements: List[str] = Field(default_factory=list)
    commercial_commitment_made: bool = False


async def _handle_assess_venue_suitability(
    ctx: TrustedToolContext, params: AssessVenueSuitabilityInput
) -> ToolHandlerOutput:
    from app.repositories.provider_operations import ProviderOperationsRepository
    from app.repositories.stage_venues import StageVenuesRepository

    venues_repo = StageVenuesRepository(ctx.session)
    ops_repo = ProviderOperationsRepository(ctx.session)
    venue = await venues_repo.get_by_id(params.venue_id)
    if venue is None or not _can_view_venue(venue, ctx):
        return ToolHandlerOutput(
            data=AssessVenueSuitabilityOutput(
                venue_id=params.venue_id,
                suitability_score=0.0,
                suitable=False,
                reasons=["Venue not found."],
                missing_requirements=["Valid venue_id"],
            ),
            sources=["postgresql:stage_venues"],
        )
    profile = await ops_repo.get_profile(params.venue_id)
    score = 0.0
    reasons: List[str] = []
    missing: List[str] = []

    max_cap = (profile.max_capacity if profile and profile.max_capacity else None) or max(
        venue.seated_capacity, venue.standing_capacity
    )
    if max_cap >= params.expected_audience:
        score += 0.35
        reasons.append(f"Capacity ({max_cap}) accommodates {params.expected_audience} attendees.")
    else:
        missing.append(f"Capacity ({max_cap}) is below expected audience ({params.expected_audience}).")

    cats = (profile.permitted_categories_json if profile else None) or venue.suitable_categories
    if any(params.performance_genre.lower() in c.lower() or c.lower() in params.performance_genre.lower() for c in cats):
        score += 0.30
        reasons.append(f"Genre '{params.performance_genre}' matches venue categories.")
    else:
        missing.append(f"Genre '{params.performance_genre}' is not listed in venue categories ({', '.join(cats)}).")

    if not params.city or params.city.lower() == venue.city.lower():
        score += 0.20
        reasons.append(f"Location matches city '{venue.city}'.")
    else:
        missing.append(f"City mismatch: requested {params.city}, venue in {venue.city}.")

    avail_equip = {str(e.get("name", "")).lower() for e in (profile.available_equipment_json if profile else [])}
    avail_equip.update(a.lower() for a in venue.amenities)
    if not params.required_equipment:
        score += 0.15
    else:
        matched_eq = [eq for eq in params.required_equipment if any(eq.lower() in a or a in eq.lower() for a in avail_equip if a)]
        score += 0.15 * (len(matched_eq) / len(params.required_equipment))
        for eq in params.required_equipment:
            if eq not in matched_eq:
                missing.append(f"Equipment not confirmed at venue: {eq}")

    return ToolHandlerOutput(
        data=AssessVenueSuitabilityOutput(
            venue_id=venue.id,
            suitability_score=round(score, 3),
            suitable=len(missing) == 0,
            reasons=reasons,
            missing_requirements=missing,
            commercial_commitment_made=False,
        ),
        sources=["postgresql:stage_venues", "postgresql:venue_operations_profiles"],
    )


STAGE_MATCH_PG_TOOLS: List[SpecialistToolSpec] = [
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_search_venues",
            specialist_owner="stage_match",
            purpose="Search PostgreSQL stage venues by city, capacity, availability, and category.",
            input_schema_name="SearchVenuesInput",
            output_schema_name="SearchVenuesOutput",
            data_sources=["postgresql:stage_venues"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=SearchVenuesInput,
        output_model=SearchVenuesOutput,
        handler=_handle_search_venues,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_venue_details",
            specialist_owner="stage_match",
            purpose="Retrieve full PostgreSQL venue details respecting publication and ownership rules.",
            input_schema_name="GetVenueDetailsInput",
            output_schema_name="VenueDetailOutput",
            data_sources=["postgresql:stage_venues"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=GetVenueDetailsInput,
        output_model=VenueDetailOutput,
        handler=_handle_get_venue_details,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_search_performers",
            specialist_owner="stage_match",
            purpose="Search PostgreSQL performer profiles by art form, verification, and text.",
            input_schema_name="SearchPerformersInput",
            output_schema_name="SearchPerformersOutput",
            data_sources=["postgresql:performer_profiles"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=SearchPerformersInput,
        output_model=SearchPerformersOutput,
        handler=_handle_search_performers,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_get_performer_details",
            specialist_owner="stage_match",
            purpose="Retrieve a PostgreSQL performer profile by ID.",
            input_schema_name="GetPerformerDetailsInput",
            output_schema_name="PerformerDetailOutput",
            data_sources=["postgresql:performer_profiles"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=GetPerformerDetailsInput,
        output_model=PerformerDetailOutput,
        handler=_handle_get_performer_details,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_score_venue_match",
            specialist_owner="stage_match",
            purpose="Deterministically score a PostgreSQL venue against event requirements with missing-data indicators.",
            input_schema_name="ScoreVenueMatchInput",
            output_schema_name="ScoreVenueMatchOutput",
            data_sources=["postgresql:stage_venues"],
            required_permissions=["organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=ScoreVenueMatchInput,
        output_model=ScoreVenueMatchOutput,
        handler=_handle_score_venue_match,
    ),
    SpecialistToolSpec(
        metadata=ToolMetadata(
            tool_name="pg_assess_venue_suitability",
            specialist_owner="stage_match",
            purpose="Explainably assess venue suitability against genre, capacity, city, and equipment without committing commercial terms.",
            input_schema_name="AssessVenueSuitabilityInput",
            output_schema_name="AssessVenueSuitabilityOutput",
            data_sources=["postgresql:stage_venues", "postgresql:venue_operations_profiles"],
            required_permissions=["provider", "organiser", "admin"],
            action_kind="read_only",
            requires_approval=False,
        ),
        input_model=AssessVenueSuitabilityInput,
        output_model=AssessVenueSuitabilityOutput,
        handler=_handle_assess_venue_suitability,
    ),
]


def get_stage_match_adk_tools(*, ctx_provider: Callable[[], TrustedToolContext]) -> List[Any]:
    return build_adk_function_tools(STAGE_MATCH_PG_TOOLS, ctx_provider=ctx_provider)
