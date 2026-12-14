"""PostgreSQL repository for Milestone 25 Autonomous Event Journeys & Actions."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def compute_payload_hash(payload: Dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class JourneyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_policy(self, user_id: str) -> Dict[str, Any]:
        row = (
            await self.session.execute(
                text("SELECT * FROM journey_policies WHERE user_id = :uid"),
                {"uid": user_id},
            )
        ).mappings().first()
        if row:
            return dict(row)
        return {
            "user_id": user_id,
            "auto_calendar": True,
            "auto_reminders": True,
            "auto_notes": True,
            "auto_maps": True,
            "require_email_approval": True,
            "auto_update_on_change": True,
            "ask_before_delete": False,
            "preserve_notes_on_cancel": True,
            "default_arrival_buffer_min": 30,
            "default_travel_mode": "driving",
        }

    async def upsert_policy(self, user_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        cur = await self.get_policy(user_id)
        merged = {**cur, **{k: v for k, v in updates.items() if v is not None}, "user_id": user_id}
        await self.session.execute(
            text(
                """
                INSERT INTO journey_policies (
                    user_id, auto_calendar, auto_reminders, auto_notes, auto_maps,
                    require_email_approval, auto_update_on_change, ask_before_delete,
                    preserve_notes_on_cancel, default_arrival_buffer_min, default_travel_mode, updated_at
                )
                VALUES (
                    :user_id, :auto_calendar, :auto_reminders, :auto_notes, :auto_maps,
                    :require_email_approval, :auto_update_on_change, :ask_before_delete,
                    :preserve_notes_on_cancel, :default_arrival_buffer_min, :default_travel_mode, NOW()
                )
                ON CONFLICT (user_id) DO UPDATE SET
                    auto_calendar = EXCLUDED.auto_calendar,
                    auto_reminders = EXCLUDED.auto_reminders,
                    auto_notes = EXCLUDED.auto_notes,
                    auto_maps = EXCLUDED.auto_maps,
                    require_email_approval = EXCLUDED.require_email_approval,
                    auto_update_on_change = EXCLUDED.auto_update_on_change,
                    ask_before_delete = EXCLUDED.ask_before_delete,
                    preserve_notes_on_cancel = EXCLUDED.preserve_notes_on_cancel,
                    default_arrival_buffer_min = EXCLUDED.default_arrival_buffer_min,
                    default_travel_mode = EXCLUDED.default_travel_mode,
                    updated_at = NOW()
                """
            ),
            merged,
        )
        return await self.get_policy(user_id)

    async def get_by_booking(self, booking_id: str) -> Optional[Dict[str, Any]]:
        row = (
            await self.session.execute(
                text("SELECT * FROM event_journeys WHERE booking_id = :bid OR id = :bid LIMIT 1"),
                {"bid": booking_id},
            )
        ).mappings().first()
        return dict(row) if row else None

    async def list_for_user(self, user_id: str) -> List[Dict[str, Any]]:
        rows = (
            await self.session.execute(
                text("SELECT * FROM event_journeys WHERE user_id = :uid ORDER BY created_at DESC"),
                {"uid": user_id},
            )
        ).mappings().all()
        return [dict(r) for r in rows]

    async def list_for_event(self, event_id: str) -> List[Dict[str, Any]]:
        rows = (
            await self.session.execute(
                text("SELECT * FROM event_journeys WHERE event_id = :eid ORDER BY created_at ASC"),
                {"eid": event_id},
            )
        ).mappings().all()
        return [dict(r) for r in rows]

    async def create_journey(self, data: Dict[str, Any]) -> Dict[str, Any]:
        jid = data.get("id") or f"jrn-{uuid.uuid4().hex[:12]}"
        payload = {
            "road_distance_km": None,
            "traffic_duration_min": None,
            "travel_provider": None,
            "travel_calculated_at": None,
            "travel_provenance_status": "UNAVAILABLE",
            "travel_failure_reason": None,
            **data,
            "id": jid,
        }
        await self.session.execute(
            text(
                """
                INSERT INTO event_journeys (
                    id, booking_id, user_id, event_id, booking_code, execution_plan_id,
                    source_outbox_event_id, status, event_title, event_start_iso, event_end_iso,
                    venue_id, venue_name, venue_address, venue_lat, venue_lng,
                    origin_label, origin_lat, origin_lng, travel_mode, travel_duration_min,
                    road_distance_km, traffic_duration_min, travel_provider, travel_calculated_at,
                    travel_provenance_status, travel_failure_reason,
                    arrival_buffer_min, recommended_arrival_iso, departure_iso, maps_url
                )
                VALUES (
                    :id, :booking_id, :user_id, :event_id, :booking_code, :execution_plan_id,
                    :source_outbox_event_id, :status, :event_title, :event_start_iso, :event_end_iso,
                    :venue_id, :venue_name, :venue_address, :venue_lat, :venue_lng,
                    :origin_label, :origin_lat, :origin_lng, :travel_mode, :travel_duration_min,
                    :road_distance_km, :traffic_duration_min, :travel_provider, :travel_calculated_at,
                    :travel_provenance_status, :travel_failure_reason,
                    :arrival_buffer_min, :recommended_arrival_iso, :departure_iso, :maps_url
                )
                ON CONFLICT (booking_id) DO NOTHING
                """
            ),
            payload,
        )
        return (await self.get_by_booking(data["booking_id"])) or {**data, "id": jid}

    async def update_journey(self, journey_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not fields:
            return await self.get_by_booking(journey_id)
        sets = []
        params: Dict[str, Any] = {"jid": journey_id}
        for k, v in fields.items():
            if k in {"reminder_external_ids_json", "email_message_ids_json"}:
                sets.append(f"{k} = CAST(:{k} AS jsonb)")
                params[k] = json.dumps(v)
            else:
                sets.append(f"{k} = :{k}")
                params[k] = v
        sets.append("updated_at = NOW()")
        await self.session.execute(
            text(f"UPDATE event_journeys SET {', '.join(sets)} WHERE id = :jid"),
            params,
        )
        return await self.get_by_booking(journey_id)

    async def list_actions(self, journey_id: str) -> List[Dict[str, Any]]:
        rows = (
            await self.session.execute(
                text("SELECT * FROM journey_actions WHERE journey_id = :jid ORDER BY created_at ASC"),
                {"jid": journey_id},
            )
        ).mappings().all()
        return [dict(r) for r in rows]

    async def get_action(self, action_id: str) -> Optional[Dict[str, Any]]:
        row = (
            await self.session.execute(
                text("SELECT * FROM journey_actions WHERE id = :aid"),
                {"aid": action_id},
            )
        ).mappings().first()
        return dict(row) if row else None

    async def upsert_action(self, data: Dict[str, Any]) -> Dict[str, Any]:
        aid = data.get("id") or f"jact-{uuid.uuid4().hex[:12]}"
        payload = data.get("payload_json") or {}
        phash = compute_payload_hash(payload)
        await self.session.execute(
            text(
                """
                INSERT INTO journey_actions (
                    id, journey_id, booking_id, user_id, target_app, operation_type,
                    specialist_agent, title, preview_summary, idempotency_key,
                    payload_json, payload_hash, requires_location, requires_external_email,
                    requires_os_permission, approved_by_user, status, max_retries
                )
                VALUES (
                    :id, :journey_id, :booking_id, :user_id, :target_app, :operation_type,
                    :specialist_agent, :title, :preview_summary, :idempotency_key,
                    CAST(:payload_json AS jsonb), :payload_hash, :requires_location, :requires_external_email,
                    :requires_os_permission, :approved_by_user, :status, :max_retries
                )
                ON CONFLICT (idempotency_key) DO NOTHING
                """
            ),
            {
                "id": aid,
                "journey_id": data["journey_id"],
                "booking_id": data["booking_id"],
                "user_id": data["user_id"],
                "target_app": data["target_app"],
                "operation_type": data["operation_type"],
                "specialist_agent": data["specialist_agent"],
                "title": data["title"],
                "preview_summary": data["preview_summary"],
                "idempotency_key": data["idempotency_key"],
                "payload_json": json.dumps(payload),
                "payload_hash": phash,
                "requires_location": bool(data.get("requires_location", False)),
                "requires_external_email": bool(data.get("requires_external_email", False)),
                "requires_os_permission": bool(data.get("requires_os_permission", False)),
                "approved_by_user": bool(data.get("approved_by_user", False)),
                "status": data.get("status", "PENDING_APPROVAL"),
                "max_retries": int(data.get("max_retries", 3)),
            },
        )
        row = (
            await self.session.execute(
                text("SELECT * FROM journey_actions WHERE idempotency_key = :ik"),
                {"ik": data["idempotency_key"]},
            )
        ).mappings().first()
        return dict(row) if row else {**data, "id": aid, "payload_hash": phash}

    async def update_action(self, action_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not fields:
            return await self.get_action(action_id)
        sets = []
        params: Dict[str, Any] = {"aid": action_id}
        for k, v in fields.items():
            if k == "payload_json":
                sets.append("payload_json = CAST(:payload_json AS jsonb)")
                params["payload_json"] = json.dumps(v)
            else:
                sets.append(f"{k} = :{k}")
                params[k] = v
        sets.append("updated_at = NOW()")
        await self.session.execute(
            text(f"UPDATE journey_actions SET {', '.join(sets)} WHERE id = :aid"),
            params,
        )
        return await self.get_action(action_id)

    async def create_approval(self, data: Dict[str, Any]) -> Dict[str, Any]:
        app_id = data.get("id") or f"japp-{uuid.uuid4().hex[:12]}"
        action_ids = list(data.get("approved_action_ids_json") or [])
        approval_hash = compute_payload_hash({"action_ids": sorted(action_ids), "scope": data["scope"]})
        await self.session.execute(
            text(
                """
                INSERT INTO journey_approvals (
                    id, journey_id, booking_id, user_id, scope,
                    approved_action_ids_json, approval_hash, decision, approved_at
                )
                VALUES (
                    :id, :journey_id, :booking_id, :user_id, :scope,
                    CAST(:approved_action_ids_json AS jsonb), :approval_hash, :decision, :approved_at
                )
                """
            ),
            {
                "id": app_id,
                "journey_id": data["journey_id"],
                "booking_id": data["booking_id"],
                "user_id": data["user_id"],
                "scope": data["scope"],
                "approved_action_ids_json": json.dumps(action_ids),
                "approval_hash": approval_hash,
                "decision": data["decision"],
                "approved_at": datetime.now(timezone.utc) if data["decision"] in ("approved_all", "approved_selected") else None,
            },
        )
        row = (
            await self.session.execute(
                text("SELECT * FROM journey_approvals WHERE id = :id"),
                {"id": app_id},
            )
        ).mappings().first()
        return dict(row) if row else {**data, "id": app_id}

    async def revoke_approvals(self, journey_id: str, user_id: str) -> None:
        await self.session.execute(
            text(
                """
                UPDATE journey_approvals
                SET decision = 'revoked', revoked_at = NOW()
                WHERE journey_id = :jid AND user_id = :uid AND revoked_at IS NULL
                """
            ),
            {"jid": journey_id, "uid": user_id},
        )

    async def list_approvals(self, journey_id: str) -> List[Dict[str, Any]]:
        rows = (
            await self.session.execute(
                text("SELECT * FROM journey_approvals WHERE journey_id = :jid ORDER BY created_at DESC"),
                {"jid": journey_id},
            )
        ).mappings().all()
        return [dict(r) for r in rows]

    async def add_audit_log(
        self,
        *,
        journey_id: str,
        user_id: str,
        event_type: str,
        actor: str,
        message: str,
        action_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        lid = f"jaud-{uuid.uuid4().hex[:12]}"
        await self.session.execute(
            text(
                """
                INSERT INTO journey_audit_logs (
                    id, journey_id, user_id, action_id, event_type, actor, message, metadata_json
                )
                VALUES (
                    :id, :jid, :uid, :aid, :etype, :actor, :msg, CAST(:meta AS jsonb)
                )
                """
            ),
            {
                "id": lid,
                "jid": journey_id,
                "uid": user_id,
                "aid": action_id,
                "etype": event_type,
                "actor": actor,
                "msg": message,
                "meta": json.dumps(metadata or {}),
            },
        )
        return {"id": lid, "journey_id": journey_id, "event_type": event_type, "message": message}

    async def list_audit_logs(self, journey_id: str) -> List[Dict[str, Any]]:
        rows = (
            await self.session.execute(
                text("SELECT * FROM journey_audit_logs WHERE journey_id = :jid ORDER BY created_at ASC"),
                {"jid": journey_id},
            )
        ).mappings().all()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Per-user Saved Travel Origins (explicit consent + ownership enforced)
    # ------------------------------------------------------------------
    async def list_origins(self, user_id: str) -> List[Dict[str, Any]]:
        rows = (
            await self.session.execute(
                text(
                    "SELECT * FROM user_travel_origins WHERE user_id = :uid "
                    "ORDER BY is_default DESC, updated_at DESC"
                ),
                {"uid": user_id},
            )
        ).mappings().all()
        return [dict(r) for r in rows]

    async def get_origin(self, origin_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        row = (
            await self.session.execute(
                text("SELECT * FROM user_travel_origins WHERE id = :oid AND user_id = :uid LIMIT 1"),
                {"oid": origin_id, "uid": user_id},
            )
        ).mappings().first()
        return dict(row) if row else None

    async def get_default_origin(self, user_id: str) -> Optional[Dict[str, Any]]:
        row = (
            await self.session.execute(
                text(
                    "SELECT * FROM user_travel_origins WHERE user_id = :uid AND consent_granted = true "
                    "ORDER BY is_default DESC, updated_at DESC LIMIT 1"
                ),
                {"uid": user_id},
            )
        ).mappings().first()
        return dict(row) if row else None

    async def upsert_origin(self, user_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        if not data.get("consent_granted"):
            raise ValueError("Explicit consent (consent_granted=True) is required before storing an origin.")
        oid = data.get("id") or f"orig-{uuid.uuid4().hex[:12]}"
        if data.get("is_default"):
            await self.session.execute(
                text("UPDATE user_travel_origins SET is_default = false, updated_at = NOW() WHERE user_id = :uid"),
                {"uid": user_id},
            )
        now = datetime.now(timezone.utc)
        await self.session.execute(
            text(
                """
                INSERT INTO user_travel_origins (
                    id, user_id, origin_type, label, address, lat, lng,
                    is_default, consent_granted, consented_at, updated_at
                )
                VALUES (
                    :id, :uid, :origin_type, :label, :address, :lat, :lng,
                    :is_default, :consent_granted, :consented_at, NOW()
                )
                ON CONFLICT (id) DO UPDATE SET
                    origin_type = EXCLUDED.origin_type,
                    label = EXCLUDED.label,
                    address = EXCLUDED.address,
                    lat = EXCLUDED.lat,
                    lng = EXCLUDED.lng,
                    is_default = EXCLUDED.is_default,
                    consent_granted = EXCLUDED.consent_granted,
                    consented_at = EXCLUDED.consented_at,
                    updated_at = NOW()
                WHERE user_travel_origins.user_id = :uid
                """
            ),
            {
                "id": oid,
                "uid": user_id,
                "origin_type": data.get("origin_type") or "home",
                "label": data["label"],
                "address": data["address"],
                "lat": data.get("lat"),
                "lng": data.get("lng"),
                "is_default": bool(data.get("is_default", False)),
                "consent_granted": True,
                "consented_at": now,
            },
        )
        saved = await self.get_origin(oid, user_id)
        if not saved:
            raise PermissionError("Origin ownership verification failed.")
        return saved

    async def delete_origin(self, origin_id: str, user_id: str) -> bool:
        res = await self.session.execute(
            text("DELETE FROM user_travel_origins WHERE id = :oid AND user_id = :uid"),
            {"oid": origin_id, "uid": user_id},
        )
        return (res.rowcount or 0) > 0
