"""PostgreSQL repository for Civic Authority & Jurisdiction Registry (Task 27.1)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from app.repositories.base import BaseAsyncRepository

VerificationStatus = Literal["VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "STALE"]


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


class CivicAuthorityRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    authority_name: str
    department: str | None = None
    jurisdiction: str
    geographic_coverage: str | None = None
    permission_categories_json: list[str] = Field(default_factory=list)
    official_website: str | None = None
    verified_application_url: str | None = None
    official_contact_json: dict[str, Any] = Field(default_factory=dict)
    supported_submission_channels_json: list[str] = Field(default_factory=lambda: ["manual"])
    verification_source: str | None = None
    last_verified_at: datetime | None = None
    verification_status: VerificationStatus = "UNVERIFIED"
    created_at: datetime
    updated_at: datetime

    @field_validator("permission_categories_json", "supported_submission_channels_json", mode="before")
    @classmethod
    def _v_list(cls, v: Any) -> list[str]:
        return [str(x) for x in _coerce_list(v)]

    @field_validator("official_contact_json", mode="before")
    @classmethod
    def _v_dict(cls, v: Any) -> dict[str, Any]:
        return _coerce_dict(v)


_AUTH_COLS = """
    id, authority_name, department, jurisdiction, geographic_coverage,
    permission_categories_json, official_website, verified_application_url,
    official_contact_json, supported_submission_channels_json,
    verification_source, last_verified_at, verification_status,
    created_at, updated_at
"""


class CivicAuthoritiesRepository(BaseAsyncRepository):
    """Stores verified/unverified authority records without inventing contact details."""

    async def upsert_authority(
        self,
        *,
        authority_id: str | None = None,
        authority_name: str,
        department: str | None = None,
        jurisdiction: str,
        geographic_coverage: str | None = None,
        permission_categories: list[str] | None = None,
        official_website: str | None = None,
        verified_application_url: str | None = None,
        official_contact: dict[str, Any] | None = None,
        supported_submission_channels: list[str] | None = None,
        verification_source: str | None = None,
        last_verified_at: datetime | None = None,
        verification_status: VerificationStatus = "UNVERIFIED",
    ) -> CivicAuthorityRecord:
        aid = authority_id or f"cauth-{uuid.uuid4().hex[:12]}"
        row = await self._fetch_one_mapping(
            text(
                f"""
                INSERT INTO civic_authorities (
                    id, authority_name, department, jurisdiction, geographic_coverage,
                    permission_categories_json, official_website, verified_application_url,
                    official_contact_json, supported_submission_channels_json,
                    verification_source, last_verified_at, verification_status
                )
                VALUES (
                    :id, :name, :dept, :jur, :geo,
                    CAST(:cats AS jsonb), :web, :app_url,
                    CAST(:contact AS jsonb), CAST(:channels AS jsonb),
                    :vsrc, :lva, :vstat
                )
                ON CONFLICT (id) DO UPDATE SET
                    authority_name = EXCLUDED.authority_name,
                    department = EXCLUDED.department,
                    jurisdiction = EXCLUDED.jurisdiction,
                    geographic_coverage = EXCLUDED.geographic_coverage,
                    permission_categories_json = EXCLUDED.permission_categories_json,
                    official_website = EXCLUDED.official_website,
                    verified_application_url = EXCLUDED.verified_application_url,
                    official_contact_json = EXCLUDED.official_contact_json,
                    supported_submission_channels_json = EXCLUDED.supported_submission_channels_json,
                    verification_source = EXCLUDED.verification_source,
                    last_verified_at = EXCLUDED.last_verified_at,
                    verification_status = EXCLUDED.verification_status,
                    updated_at = NOW()
                RETURNING {_AUTH_COLS}
                """
            ),
            {
                "id": aid,
                "name": authority_name,
                "dept": department,
                "jur": jurisdiction,
                "geo": geographic_coverage,
                "cats": json.dumps(permission_categories or []),
                "web": official_website,
                "app_url": verified_application_url,
                "contact": json.dumps(official_contact or {}),
                "channels": json.dumps(supported_submission_channels or ["manual"]),
                "vsrc": verification_source,
                "lva": last_verified_at,
                "vstat": verification_status,
            },
            operation="civic_authorities.upsert_authority",
        )
        assert row is not None
        return CivicAuthorityRecord.model_validate(row)

    async def get_by_id(self, authority_id: str) -> CivicAuthorityRecord | None:
        row = await self._fetch_one_mapping(
            text(f"SELECT {_AUTH_COLS} FROM civic_authorities WHERE id = :id LIMIT 1"),
            {"id": authority_id},
            operation="civic_authorities.get_by_id",
        )
        return CivicAuthorityRecord.model_validate(row) if row is not None else None

    async def list_authorities(
        self,
        *,
        jurisdiction: str | None = None,
        limit: int = 50,
    ) -> list[CivicAuthorityRecord]:
        rows = await self._fetch_all_mappings(
            text(
                f"""
                SELECT {_AUTH_COLS}
                FROM civic_authorities
                WHERE (CAST(:jur AS text) IS NULL OR LOWER(jurisdiction) = LOWER(CAST(:jur AS text)))
                ORDER BY verification_status ASC, authority_name ASC
                LIMIT :limit
                """
            ),
            {"jur": jurisdiction, "limit": limit},
            operation="civic_authorities.list_authorities",
        )
        return [CivicAuthorityRecord.model_validate(r) for r in rows]

    async def find_best_for_jurisdiction(
        self,
        *,
        jurisdiction: str | None,
        authority_name: str | None = None,
    ) -> CivicAuthorityRecord | None:
        if authority_name:
            row = await self._fetch_one_mapping(
                text(
                    f"""
                    SELECT {_AUTH_COLS}
                    FROM civic_authorities
                    WHERE LOWER(authority_name) = LOWER(:name)
                    LIMIT 1
                    """
                ),
                {"name": authority_name},
                operation="civic_authorities.find_by_name",
            )
            if row is not None:
                return CivicAuthorityRecord.model_validate(row)
        if jurisdiction:
            row = await self._fetch_one_mapping(
                text(
                    f"""
                    SELECT {_AUTH_COLS}
                    FROM civic_authorities
                    WHERE LOWER(jurisdiction) = LOWER(:jur)
                    ORDER BY CASE verification_status WHEN 'VERIFIED' THEN 0 WHEN 'PARTIALLY_VERIFIED' THEN 1 ELSE 2 END
                    LIMIT 1
                    """
                ),
                {"jur": jurisdiction},
                operation="civic_authorities.find_by_jurisdiction",
            )
            if row is not None:
                return CivicAuthorityRecord.model_validate(row)
        return None
