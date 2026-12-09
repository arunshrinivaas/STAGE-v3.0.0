"""PostgreSQL repository for Autonomous Performer Operations (Task 27.3)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from app.repositories.base import BaseAsyncRepository


ApplicationWorkflowStatus = Literal[
    "DISCOVERED",
    "ELIGIBILITY_CHECK",
    "NEEDS_INFORMATION",
    "DRAFT_PREPARED",
    "AWAITING_APPROVAL",
    "SUBMITTED",
    "UNDER_REVIEW",
    "SHORTLISTED",
    "ACCEPTED",
    "REJECTED",
    "WITHDRAWN",
    "EXPIRED",
]

MatchReviewStatus = Literal["NEW", "REVIEWED", "DISMISSED", "APPLIED"]
CommitmentType = Literal["PROVISIONAL_COMMITMENT", "CONFIRMED_BOOKING", "REHEARSAL", "BLOCKED"]
CommitmentStatus = Literal["ACTIVE", "CANCELLED"]


class PerformerCalendarConflictError(Exception):
    """Raised when a performer calendar commitment overlaps an existing active commitment."""


def _coerce_list(v: Any) -> list[Any]:
    if v is None:
        return []
    if isinstance(v, str):
        parsed = json.loads(v) if v.strip() else []
        return parsed if isinstance(parsed, list) else []
    return v if isinstance(v, list) else []


def _coerce_dict(v: Any) -> dict[str, Any]:
    if v is None:
        return {}
    if isinstance(v, str):
        return json.loads(v) if v.strip() else {}
    return v if isinstance(v, dict) else {}


class PerformerOperationsProfileRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    performer_profile_id: str | None = None
    stage_name: str | None = None
    categories_json: list[str] = Field(default_factory=list)
    genres_json: list[str] = Field(default_factory=list)
    styles_json: list[str] = Field(default_factory=list)
    experience_level: str | None = None
    years_experience: int | None = None
    city: str | None = None
    service_area: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    coords_verified: bool = False
    languages_json: list[str] = Field(default_factory=list)
    formats_json: list[str] = Field(default_factory=list)
    is_group: bool = False
    group_members_json: list[dict[str, Any]] = Field(default_factory=list)
    equipment_requirements_json: list[str] = Field(default_factory=list)
    technical_rider: str | None = None
    preferred_venue_categories_json: list[str] = Field(default_factory=list)
    preferred_event_categories_json: list[str] = Field(default_factory=list)
    min_compensation: Decimal | None = None
    compensation_currency: str = "₹"
    availability_prefs_json: dict[str, Any] = Field(default_factory=dict)
    travel_prefs_json: dict[str, Any] = Field(default_factory=dict)
    career_objectives: str | None = None
    monitoring_enabled: bool = True
    autonomy_policy_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime

    @field_validator(
        "categories_json",
        "genres_json",
        "styles_json",
        "languages_json",
        "formats_json",
        "equipment_requirements_json",
        "preferred_venue_categories_json",
        "preferred_event_categories_json",
        mode="before",
    )
    @classmethod
    def _v_list_str(cls, v: Any) -> list[str]:
        return [str(x) for x in _coerce_list(v)]

    @field_validator("group_members_json", mode="before")
    @classmethod
    def _v_list_dict(cls, v: Any) -> list[dict[str, Any]]:
        return [x for x in _coerce_list(v) if isinstance(x, dict)]

    @field_validator("availability_prefs_json", "travel_prefs_json", "autonomy_policy_json", mode="before")
    @classmethod
    def _v_dict(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class PerformerPortfolioAssetRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    asset_type: str
    title: str
    description: str | None = None
    url_or_ref: str | None = None
    tags_json: list[str] = Field(default_factory=list)
    is_private: bool = False
    version: int = 1
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime

    @field_validator("tags_json", mode="before")
    @classmethod
    def _v_tags(cls, v: Any) -> list[str]:
        return [str(x) for x in _coerce_list(v)]

    @field_validator("metadata_json", mode="before")
    @classmethod
    def _v_meta(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


class PerformerOpportunityMatchRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    event_id: str
    match_score: float
    eligible: bool = False
    matching_factors_json: list[str] = Field(default_factory=list)
    missing_requirements_json: list[str] = Field(default_factory=list)
    conflicts_json: list[str] = Field(default_factory=list)
    recommended_action: str | None = None
    review_status: MatchReviewStatus = "NEW"
    notified_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("matching_factors_json", "missing_requirements_json", "conflicts_json", mode="before")
    @classmethod
    def _v_lists(cls, v: Any) -> list[str]:
        return [str(x) for x in _coerce_list(v)]


class PerformerApplicationWorkflowRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    event_id: str
    talent_application_id: str | None = None
    status: ApplicationWorkflowStatus = "DISCOVERED"
    eligibility_report_json: dict[str, Any] = Field(default_factory=dict)
    missing_information_json: list[str] = Field(default_factory=list)
    selected_asset_ids_json: list[str] = Field(default_factory=list)
    draft_statement: str | None = None
    draft_technical_requirements: str | None = None
    approval_id: str | None = None
    comms_message_ids_json: list[str] = Field(default_factory=list)
    last_status_note: str | None = None
    idempotency_key: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("eligibility_report_json", mode="before")
    @classmethod
    def _v_elig(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)

    @field_validator("missing_information_json", "selected_asset_ids_json", "comms_message_ids_json", mode="before")
    @classmethod
    def _v_lists(cls, v: Any) -> list[str]:
        return [str(x) for x in _coerce_list(v)]


class PerformerCalendarCommitmentRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    event_id: str | None = None
    application_workflow_id: str | None = None
    commitment_type: CommitmentType
    title: str
    start_utc: datetime
    end_utc: datetime
    venue_name: str | None = None
    travel_minutes: int | None = None
    travel_verified: bool = False
    status: CommitmentStatus = "ACTIVE"
    calendar_schedule_id: str | None = None
    reminder_id: str | None = None
    created_at: datetime
    updated_at: datetime


class PerformerOperationsRepository(BaseAsyncRepository):
    """PostgreSQL repository for performer profiles, portfolio, matches, application workflows & calendar."""

    async def get_profile(self, user_id: str) -> PerformerOperationsProfileRecord | None:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM performer_operations_profiles WHERE user_id = :uid LIMIT 1"),
            {"uid": user_id},
            operation="performer_ops.get_profile",
        )
        return PerformerOperationsProfileRecord.model_validate(row) if row is not None else None

    async def upsert_profile(
        self,
        *,
        user_id: str,
        fields: dict[str, Any],
    ) -> PerformerOperationsProfileRecord:
        existing = await self.get_profile(user_id)
        merged = existing.model_dump() if existing else {}
        merged.update({k: v for k, v in fields.items() if v is not None})

        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO performer_operations_profiles (
                    user_id, performer_profile_id, stage_name,
                    categories_json, genres_json, styles_json,
                    experience_level, years_experience, city, service_area,
                    latitude, longitude, coords_verified,
                    languages_json, formats_json, is_group, group_members_json,
                    equipment_requirements_json, technical_rider,
                    preferred_venue_categories_json, preferred_event_categories_json,
                    min_compensation, compensation_currency,
                    availability_prefs_json, travel_prefs_json,
                    career_objectives, monitoring_enabled, autonomy_policy_json
                )
                VALUES (
                    :uid, :ppid, :sname,
                    CAST(:cats AS jsonb), CAST(:genres AS jsonb), CAST(:styles AS jsonb),
                    :explevel, :yrsexp, :city, :sarea,
                    :lat, :lon, :cver,
                    CAST(:langs AS jsonb), CAST(:fmts AS jsonb), :isgrp, CAST(:gmem AS jsonb),
                    CAST(:equip AS jsonb), :rider,
                    CAST(:pvcats AS jsonb), CAST(:pecats AS jsonb),
                    :mcomp, :ccur,
                    CAST(:aprefs AS jsonb), CAST(:tprefs AS jsonb),
                    :cobj, :mon, CAST(:apolicy AS jsonb)
                )
                ON CONFLICT (user_id) DO UPDATE SET
                    performer_profile_id = EXCLUDED.performer_profile_id,
                    stage_name = EXCLUDED.stage_name,
                    categories_json = EXCLUDED.categories_json,
                    genres_json = EXCLUDED.genres_json,
                    styles_json = EXCLUDED.styles_json,
                    experience_level = EXCLUDED.experience_level,
                    years_experience = EXCLUDED.years_experience,
                    city = EXCLUDED.city,
                    service_area = EXCLUDED.service_area,
                    latitude = EXCLUDED.latitude,
                    longitude = EXCLUDED.longitude,
                    coords_verified = EXCLUDED.coords_verified,
                    languages_json = EXCLUDED.languages_json,
                    formats_json = EXCLUDED.formats_json,
                    is_group = EXCLUDED.is_group,
                    group_members_json = EXCLUDED.group_members_json,
                    equipment_requirements_json = EXCLUDED.equipment_requirements_json,
                    technical_rider = EXCLUDED.technical_rider,
                    preferred_venue_categories_json = EXCLUDED.preferred_venue_categories_json,
                    preferred_event_categories_json = EXCLUDED.preferred_event_categories_json,
                    min_compensation = EXCLUDED.min_compensation,
                    compensation_currency = EXCLUDED.compensation_currency,
                    availability_prefs_json = EXCLUDED.availability_prefs_json,
                    travel_prefs_json = EXCLUDED.travel_prefs_json,
                    career_objectives = EXCLUDED.career_objectives,
                    monitoring_enabled = EXCLUDED.monitoring_enabled,
                    autonomy_policy_json = EXCLUDED.autonomy_policy_json,
                    updated_at = NOW()
                RETURNING *
                """
            ),
            {
                "uid": user_id,
                "ppid": merged.get("performer_profile_id"),
                "sname": merged.get("stage_name"),
                "cats": json.dumps(merged.get("categories_json") or []),
                "genres": json.dumps(merged.get("genres_json") or []),
                "styles": json.dumps(merged.get("styles_json") or []),
                "explevel": merged.get("experience_level"),
                "yrsexp": merged.get("years_experience"),
                "city": merged.get("city"),
                "sarea": merged.get("service_area"),
                "lat": merged.get("latitude"),
                "lon": merged.get("longitude"),
                "cver": bool(merged.get("coords_verified", False)),
                "langs": json.dumps(merged.get("languages_json") or []),
                "fmts": json.dumps(merged.get("formats_json") or []),
                "isgrp": bool(merged.get("is_group", False)),
                "gmem": json.dumps(merged.get("group_members_json") or []),
                "equip": json.dumps(merged.get("equipment_requirements_json") or []),
                "rider": merged.get("technical_rider"),
                "pvcats": json.dumps(merged.get("preferred_venue_categories_json") or []),
                "pecats": json.dumps(merged.get("preferred_event_categories_json") or []),
                "mcomp": merged.get("min_compensation"),
                "ccur": merged.get("compensation_currency") or "₹",
                "aprefs": json.dumps(merged.get("availability_prefs_json") or {}),
                "tprefs": json.dumps(merged.get("travel_prefs_json") or {}),
                "cobj": merged.get("career_objectives"),
                "mon": bool(merged.get("monitoring_enabled", True)),
                "apolicy": json.dumps(merged.get("autonomy_policy_json") or {}),
            },
            operation="performer_ops.upsert_profile",
        )
        return PerformerOperationsProfileRecord.model_validate(row)

    # --- Portfolio Assets ---
    async def create_asset(
        self,
        *,
        user_id: str,
        asset_type: str,
        title: str,
        description: str | None = None,
        url_or_ref: str | None = None,
        tags: list[str] | None = None,
        is_private: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> PerformerPortfolioAssetRecord:
        aid = f"passet-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO performer_portfolio_assets (
                    id, user_id, asset_type, title, description, url_or_ref,
                    tags_json, is_private, version, metadata_json
                )
                VALUES (
                    :id, :uid, :atype, :title, :desc, :url,
                    CAST(:tags AS jsonb), :priv, 1, CAST(:meta AS jsonb)
                )
                RETURNING *
                """
            ),
            {
                "id": aid,
                "uid": user_id,
                "atype": asset_type,
                "title": title,
                "desc": description,
                "url": url_or_ref,
                "tags": json.dumps(tags or []),
                "priv": is_private,
                "meta": json.dumps(metadata or {}, default=str),
            },
            operation="performer_ops.create_asset",
        )
        return PerformerPortfolioAssetRecord.model_validate(row)

    async def get_asset(self, asset_id: str) -> PerformerPortfolioAssetRecord | None:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM performer_portfolio_assets WHERE id = :id LIMIT 1"),
            {"id": asset_id},
            operation="performer_ops.get_asset",
        )
        return PerformerPortfolioAssetRecord.model_validate(row) if row is not None else None

    async def list_assets(self, user_id: str) -> list[PerformerPortfolioAssetRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM performer_portfolio_assets WHERE user_id = :uid ORDER BY created_at DESC"),
            {"uid": user_id},
            operation="performer_ops.list_assets",
        )
        return [PerformerPortfolioAssetRecord.model_validate(r) for r in rows]

    # --- Opportunity Matches (Idempotent per user + event) ---
    async def upsert_match(
        self,
        *,
        user_id: str,
        event_id: str,
        match_score: float,
        eligible: bool,
        matching_factors: list[str],
        missing_requirements: list[str],
        conflicts: list[str],
        recommended_action: str,
    ) -> tuple[PerformerOpportunityMatchRecord, bool]:
        existing = await self._fetch_one_mapping(
            text("SELECT * FROM performer_opportunity_matches WHERE user_id = :uid AND event_id = :eid LIMIT 1"),
            {"uid": user_id, "eid": event_id},
            operation="performer_ops.get_match",
        )
        is_new = existing is None
        mid = existing["id"] if existing else f"pmatch-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO performer_opportunity_matches (
                    id, user_id, event_id, match_score, eligible,
                    matching_factors_json, missing_requirements_json, conflicts_json,
                    recommended_action, review_status
                )
                VALUES (
                    :id, :uid, :eid, :score, :elig,
                    CAST(:factors AS jsonb), CAST(:missing AS jsonb), CAST(:conflicts AS jsonb),
                    :action, 'NEW'
                )
                ON CONFLICT (user_id, event_id) DO UPDATE SET
                    match_score = EXCLUDED.match_score,
                    eligible = EXCLUDED.eligible,
                    matching_factors_json = EXCLUDED.matching_factors_json,
                    missing_requirements_json = EXCLUDED.missing_requirements_json,
                    conflicts_json = EXCLUDED.conflicts_json,
                    recommended_action = EXCLUDED.recommended_action,
                    updated_at = NOW()
                RETURNING *
                """
            ),
            {
                "id": mid,
                "uid": user_id,
                "eid": event_id,
                "score": match_score,
                "elig": eligible,
                "factors": json.dumps(matching_factors),
                "missing": json.dumps(missing_requirements),
                "conflicts": json.dumps(conflicts),
                "action": recommended_action,
            },
            operation="performer_ops.upsert_match",
        )
        return PerformerOpportunityMatchRecord.model_validate(row), is_new

    async def list_matches(self, user_id: str) -> list[PerformerOpportunityMatchRecord]:
        rows = await self._fetch_all_mappings(
            text(
                "SELECT * FROM performer_opportunity_matches WHERE user_id = :uid ORDER BY match_score DESC, created_at DESC"
            ),
            {"uid": user_id},
            operation="performer_ops.list_matches",
        )
        return [PerformerOpportunityMatchRecord.model_validate(r) for r in rows]

    async def mark_match_notified(self, match_id: str) -> PerformerOpportunityMatchRecord:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE performer_opportunity_matches
                SET notified_at = COALESCE(notified_at, NOW()), updated_at = NOW()
                WHERE id = :id
                RETURNING *
                """
            ),
            {"id": match_id},
            operation="performer_ops.mark_match_notified",
        )
        return PerformerOpportunityMatchRecord.model_validate(row)

    # --- Application Workflows (Duplicate-safe per user + event) ---
    async def get_workflow_by_event(self, user_id: str, event_id: str) -> PerformerApplicationWorkflowRecord | None:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM performer_application_workflows WHERE user_id = :uid AND event_id = :eid LIMIT 1"),
            {"uid": user_id, "eid": event_id},
            operation="performer_ops.get_workflow_by_event",
        )
        return PerformerApplicationWorkflowRecord.model_validate(row) if row is not None else None

    async def get_workflow(self, workflow_id: str) -> PerformerApplicationWorkflowRecord | None:
        row = await self._fetch_one_mapping(
            text("SELECT * FROM performer_application_workflows WHERE id = :id LIMIT 1"),
            {"id": workflow_id},
            operation="performer_ops.get_workflow",
        )
        return PerformerApplicationWorkflowRecord.model_validate(row) if row is not None else None

    async def list_workflows(self, user_id: str) -> list[PerformerApplicationWorkflowRecord]:
        rows = await self._fetch_all_mappings(
            text("SELECT * FROM performer_application_workflows WHERE user_id = :uid ORDER BY created_at DESC"),
            {"uid": user_id},
            operation="performer_ops.list_workflows",
        )
        return [PerformerApplicationWorkflowRecord.model_validate(r) for r in rows]

    async def create_or_get_workflow(
        self,
        *,
        user_id: str,
        event_id: str,
        status: ApplicationWorkflowStatus = "DRAFT_PREPARED",
        eligibility_report: dict[str, Any] | None = None,
        missing_information: list[str] | None = None,
        selected_asset_ids: list[str] | None = None,
        draft_statement: str | None = None,
        draft_technical_requirements: str | None = None,
        last_status_note: str | None = None,
        idempotency_key: str | None = None,
    ) -> PerformerApplicationWorkflowRecord:
        existing = await self.get_workflow_by_event(user_id, event_id)
        if existing is not None:
            return existing

        wid = f"pawf-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO performer_application_workflows (
                    id, user_id, event_id, status, eligibility_report_json,
                    missing_information_json, selected_asset_ids_json,
                    draft_statement, draft_technical_requirements,
                    last_status_note, idempotency_key
                )
                VALUES (
                    :id, :uid, :eid, :status, CAST(:elig AS jsonb),
                    CAST(:missing AS jsonb), CAST(:assets AS jsonb),
                    :stmt, :tech, :note, :idem
                )
                RETURNING *
                """
            ),
            {
                "id": wid,
                "uid": user_id,
                "eid": event_id,
                "status": status,
                "elig": json.dumps(eligibility_report or {}, default=str),
                "missing": json.dumps(missing_information or []),
                "assets": json.dumps(selected_asset_ids or []),
                "stmt": draft_statement,
                "tech": draft_technical_requirements,
                "note": last_status_note,
                "idem": idempotency_key,
            },
            operation="performer_ops.create_workflow",
        )
        return PerformerApplicationWorkflowRecord.model_validate(row)

    async def update_workflow(
        self,
        *,
        workflow_id: str,
        status: ApplicationWorkflowStatus | None = None,
        talent_application_id: str | None = None,
        approval_id: str | None = None,
        comms_message_ids: list[str] | None = None,
        last_status_note: str | None = None,
    ) -> PerformerApplicationWorkflowRecord:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE performer_application_workflows
                SET status = COALESCE(CAST(:status AS text), status),
                    talent_application_id = COALESCE(CAST(:taid AS text), talent_application_id),
                    approval_id = COALESCE(CAST(:aid AS text), approval_id),
                    comms_message_ids_json = COALESCE(CAST(:cids AS jsonb), comms_message_ids_json),
                    last_status_note = COALESCE(CAST(:note AS text), last_status_note),
                    updated_at = NOW()
                WHERE id = :id
                RETURNING *
                """
            ),
            {
                "id": workflow_id,
                "status": status,
                "taid": talent_application_id,
                "aid": approval_id,
                "cids": json.dumps(comms_message_ids) if comms_message_ids is not None else None,
                "note": last_status_note,
            },
            operation="performer_ops.update_workflow",
        )
        return PerformerApplicationWorkflowRecord.model_validate(row)

    # --- Calendar Commitments (Concurrency & Overlap Checked) ---
    async def create_commitment_atomic(
        self,
        *,
        user_id: str,
        commitment_type: CommitmentType,
        title: str,
        start_utc: datetime,
        end_utc: datetime,
        event_id: str | None = None,
        application_workflow_id: str | None = None,
        venue_name: str | None = None,
        travel_minutes: int | None = None,
        travel_verified: bool = False,
        reminder_id: str | None = None,
    ) -> PerformerCalendarCommitmentRecord:
        if end_utc <= start_utc:
            raise ValueError("end_utc must be after start_utc.")

        await self.session.execute(
            text("SELECT id FROM users WHERE id = :uid FOR UPDATE"),
            {"uid": user_id},
        )
        conflicts = await self._fetch_all_mappings(
            text(
                """
                SELECT id, title, start_utc, end_utc
                FROM performer_calendar_commitments
                WHERE user_id = :uid
                  AND status = 'ACTIVE'
                  AND start_utc < :end_utc
                  AND end_utc > :start_utc
                LIMIT 3
                """
            ),
            {"uid": user_id, "start_utc": start_utc, "end_utc": end_utc},
            operation="performer_ops.check_calendar_conflicts",
        )
        if conflicts:
            c0 = conflicts[0]
            raise PerformerCalendarConflictError(
                f"Performer calendar conflict with '{c0['title']}' ({c0['start_utc']} - {c0['end_utc']})."
            )

        cid = f"pcal-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                """
                INSERT INTO performer_calendar_commitments (
                    id, user_id, event_id, application_workflow_id, commitment_type,
                    title, start_utc, end_utc, venue_name, travel_minutes, travel_verified,
                    status, reminder_id
                )
                VALUES (
                    :id, :uid, :eid, :awid, :ctype,
                    :title, :st, :et, :vname, :tmin, :tver,
                    'ACTIVE', :rid
                )
                RETURNING *
                """
            ),
            {
                "id": cid,
                "uid": user_id,
                "eid": event_id,
                "awid": application_workflow_id,
                "ctype": commitment_type,
                "title": title,
                "st": start_utc,
                "et": end_utc,
                "vname": venue_name,
                "tmin": travel_minutes,
                "tver": travel_verified,
                "rid": reminder_id,
            },
            operation="performer_ops.create_commitment_atomic",
        )
        return PerformerCalendarCommitmentRecord.model_validate(row)

    async def list_commitments(self, user_id: str, *, active_only: bool = True) -> list[PerformerCalendarCommitmentRecord]:
        sql = "SELECT * FROM performer_calendar_commitments WHERE user_id = :uid"
        if active_only:
            sql += " AND status = 'ACTIVE'"
        sql += " ORDER BY start_utc ASC"
        rows = await self._fetch_all_mappings(text(sql), {"uid": user_id}, operation="performer_ops.list_commitments")
        return [PerformerCalendarCommitmentRecord.model_validate(r) for r in rows]

    async def cancel_commitment(self, commitment_id: str) -> PerformerCalendarCommitmentRecord | None:
        row = await self._fetch_one_mapping(
            text(
                """
                UPDATE performer_calendar_commitments
                SET status = 'CANCELLED', updated_at = NOW()
                WHERE id = :id
                RETURNING *
                """
            ),
            {"id": commitment_id},
            operation="performer_ops.cancel_commitment",
        )
        return PerformerCalendarCommitmentRecord.model_validate(row) if row is not None else None
