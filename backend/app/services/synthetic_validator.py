"""Read-only Synthetic Data & Cross-Entity Integrity Validator (Task 23A.2).

Strictly read-only: performs only SELECT queries against PostgreSQL and never
modifies, inserts, updates, or deletes any database records.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.event import validate_event_discriminators

Severity = Literal["Critical", "High", "Medium", "Low"]


@dataclass
class IntegrityFinding:
    entity_type: str
    record_id: str
    required_relationship: str
    actual_relationship: str
    validation_result: Literal["FAIL", "WARN"]
    severity: Severity
    recommended_correction: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


async def validate_postgres_integrity(
    session: AsyncSession,
    *,
    synthetic_only: bool = False,
) -> Dict[str, Any]:
    """Run read-only cross-entity integrity checks on PostgreSQL data."""
    findings: List[IntegrityFinding] = []
    scanned: Dict[str, int] = {}

    def _add(
        entity_type: str,
        record_id: str,
        required_rel: str,
        actual_rel: str,
        severity: Severity,
        correction: str,
        result: Literal["FAIL", "WARN"] = "FAIL",
    ) -> None:
        findings.append(
            IntegrityFinding(
                entity_type=entity_type,
                record_id=record_id,
                required_relationship=required_rel,
                actual_relationship=actual_rel,
                validation_result=result,
                severity=severity,
                recommended_correction=correction,
            )
        )

    # Load core reference IDs
    user_rows = (
        await session.execute(text("SELECT id, email, role FROM users"))
    ).mappings().all()
    users_by_id = {r["id"]: r for r in user_rows}
    scanned["users"] = len(users_by_id)

    perf_rows = (
        await session.execute(text("SELECT id, user_id, name FROM performer_profiles"))
    ).mappings().all()
    perf_by_id = {r["id"]: r for r in perf_rows}
    perf_by_uid = {r["user_id"]: r for r in perf_rows if r["user_id"]}
    scanned["performer_profiles"] = len(perf_rows)

    for u in user_rows:
        if u["role"] == "performer" and u["id"] not in perf_by_uid:
            if not synthetic_only and not str(u["id"]).startswith("usr-aarav"):
                continue
            _add(
                "user",
                u["id"],
                "Performer user must have a performer_profiles record",
                "Missing performer_profiles row",
                "High",
                f"Create performer_profiles record for user {u['id']}.",
            )

    venue_rows = (
        await session.execute(
            text(
                "SELECT id, name, provider_id, seated_capacity, standing_capacity "
                "FROM stage_venues"
            )
        )
    ).mappings().all()
    venues_by_id = {r["id"]: r for r in venue_rows}
    scanned["stage_venues"] = len(venues_by_id)

    for v in venue_rows:
        if synthetic_only and not str(v["id"]).startswith("venue-0"):
            continue
        if not v["provider_id"] or v["provider_id"] not in users_by_id:
            _add(
                "stage_venue",
                v["id"],
                "stage_venues.provider_id must reference an existing user",
                f"provider_id={v['provider_id']!r}",
                "High",
                f"Assign valid provider_id for venue {v['id']}.",
            )
        if int(v["seated_capacity"] or 0) <= 0 and int(v["standing_capacity"] or 0) <= 0:
            _add(
                "stage_venue",
                v["id"],
                "Venue must have positive seated or standing capacity",
                f"seated={v['seated_capacity']}, standing={v['standing_capacity']}",
                "Medium",
                f"Set valid positive capacity for venue {v['id']}.",
            )

    cause_rows = (
        await session.execute(
            text(
                "SELECT id, title, organizer_id, target_amount, current_amount, organizer_verified "
                "FROM causes"
            )
        )
    ).mappings().all()
    causes_by_id = {r["id"]: r for r in cause_rows}
    scanned["causes"] = len(causes_by_id)

    for c in cause_rows:
        if synthetic_only and not str(c["id"]).startswith("cause-0"):
            continue
        if c["organizer_id"] and c["organizer_id"] not in users_by_id:
            _add(
                "cause",
                c["id"],
                "causes.organizer_id must reference an existing user",
                f"organizer_id={c['organizer_id']!r}",
                "High",
                f"Assign valid organizer_id for cause {c['id']}.",
            )

    # Published VenueView layouts per venue
    pub_layouts = (
        await session.execute(
            text(
                "SELECT id, venue_id, status FROM venue_layout_versions "
                "WHERE LOWER(status) = 'published'"
            )
        )
    ).mappings().all()
    pub_layout_by_venue: Dict[str, str] = {}
    for lay in pub_layouts:
        pub_layout_by_venue[lay["venue_id"]] = lay["id"]

    # Events audit
    event_rows = (
        await session.execute(
            text(
                "SELECT id, title, event_model, ticketing_type, venue_id, cause_id, "
                "cause_percentage, organiser_id, performer_id, status, total_seats, "
                "available_seats, venue_layout_version_id "
                "FROM events"
            )
        )
    ).mappings().all()
    events_by_id = {r["id"]: r for r in event_rows}
    scanned["events"] = len(events_by_id)

    for ev in event_rows:
        eid = ev["id"]
        if str(eid).startswith("evt-val-"):
            continue
        if synthetic_only and not str(eid).startswith("evt-0"):
            continue
        ok, err = validate_event_discriminators(ev["event_model"], ev["ticketing_type"])
        if not ok:
            _add(
                "event",
                eid,
                "Valid (event_model, ticketing_type) canonical discriminator",
                f"({ev['event_model']!r}, {ev['ticketing_type']!r}): {err}",
                "Critical",
                f"Update event {eid} to valid canonical event_model and ticketing_type.",
            )
        if ev["event_model"] == "model_1_commercial":
            pct = float(ev["cause_percentage"] or 0.0)
            if abs(pct - 70.0) > 0.01:
                _add(
                    "event",
                    eid,
                    "Model 1 commercial event must have 70% cause share (70/15/15)",
                    f"cause_percentage={pct}",
                    "High",
                    f"Set cause_percentage=70.0 (70/15/15 split) on event {eid}.",
                )
        if ev["event_model"] == "model_3_cause_driven":
            pct = float(ev["cause_percentage"] or 0.0)
            if abs(pct - 100.0) > 0.01:
                _add(
                    "event",
                    eid,
                    "Model 3 cause-driven event must allocate 100% of voluntary donations to cause",
                    f"cause_percentage={pct}",
                    "High",
                    f"Set cause_percentage=100.0 on event {eid}.",
                )
        if ev["venue_id"] and ev["venue_id"] not in venues_by_id:
            _add(
                "event",
                eid,
                "events.venue_id must reference an existing stage_venues row",
                f"venue_id={ev['venue_id']!r}",
                "Critical",
                f"Link event {eid} to an existing venue.",
            )
        if ev["cause_id"] and ev["cause_id"] not in causes_by_id:
            _add(
                "event",
                eid,
                "events.cause_id must reference an existing cause",
                f"cause_id={ev['cause_id']!r}",
                "High",
                f"Link event {eid} to a valid cause.",
            )
        if ev["organiser_id"] and ev["organiser_id"] not in users_by_id:
            _add(
                "event",
                eid,
                "events.organiser_id must reference an existing user",
                f"organiser_id={ev['organiser_id']!r}",
                "High",
                f"Assign valid organiser_id on event {eid}.",
            )
        if ev["performer_id"] and ev["performer_id"] not in perf_by_id and ev["performer_id"] not in users_by_id:
            _add(
                "event",
                eid,
                "events.performer_id must reference a valid performer/user",
                f"performer_id={ev['performer_id']!r}",
                "Medium",
                f"Link event {eid} to an existing performer.",
            )
        total_s = int(ev["total_seats"] or 0)
        avail_s = int(ev["available_seats"] or 0)
        if total_s <= 0 or avail_s < 0 or avail_s > total_s:
            _add(
                "event",
                eid,
                "0 <= available_seats <= total_seats and total_seats > 0",
                f"available={avail_s}, total={total_s}",
                "High",
                f"Repair seat counts for event {eid}.",
            )
        if ev["venue_layout_version_id"]:
            inv_cnt = (
                await session.execute(
                    text(
                        "SELECT COUNT(*) FROM event_seat_inventory WHERE event_id = :eid"
                    ),
                    {"eid": eid},
                )
            ).scalar_one()
            sec_cnt = (
                await session.execute(
                    text(
                        "SELECT COUNT(*) FROM event_inventory_sections WHERE event_id = :eid"
                    ),
                    {"eid": eid},
                )
            ).scalar_one()
            if inv_cnt == 0 and sec_cnt == 0:
                _add(
                    "event",
                    eid,
                    "Event with venue_layout_version_id must have initialized inventory",
                    "0 seat_inventory and 0 inventory_sections rows",
                    "Critical",
                    f"Initialize VenueView event inventory for event {eid}.",
                )

    # Bookings & Digital Passes consistency
    booking_rows = (
        await session.execute(
            text(
                "SELECT id, event_id, user_id, ticket_count, status, attendee_email "
                "FROM bookings"
            )
        )
    ).mappings().all()
    scanned["bookings"] = len(booking_rows)

    pass_counts_rows = (
        await session.execute(
            text("SELECT booking_id, COUNT(*) AS cnt FROM digital_passes GROUP BY booking_id")
        )
    ).mappings().all()
    pass_count_by_booking = {r["booking_id"]: int(r["cnt"]) for r in pass_counts_rows}

    for b in booking_rows:
        if b["event_id"] not in events_by_id:
            _add(
                "booking",
                b["id"],
                "bookings.event_id must reference an existing event",
                f"event_id={b['event_id']!r}",
                "Critical",
                f"Archive or remove orphaned booking {b['id']}.",
            )
        if b["user_id"] and b["user_id"] not in users_by_id:
            _add(
                "booking",
                b["id"],
                "bookings.user_id must reference an existing user",
                f"user_id={b['user_id']!r}",
                "High",
                f"Repair user_id on booking {b['id']}.",
            )
        if b["status"] == "confirmed":
            expected_passes = int(b["ticket_count"] or 0)
            actual_passes = pass_count_by_booking.get(b["id"], 0)
            if actual_passes != expected_passes:
                _add(
                    "booking",
                    b["id"],
                    f"Confirmed booking must have {expected_passes} digital passes",
                    f"actual_passes={actual_passes}",
                    "High",
                    f"Reconcile digital_passes for booking {b['id']}.",
                )

    # Contributions & Financial Settlements consistency
    contrib_rows = (
        await session.execute(
            text(
                "SELECT id, cause_id, event_id, gross_proceeds, impact_amount "
                "FROM contributions"
            )
        )
    ).mappings().all()
    scanned["contributions"] = len(contrib_rows)

    settlement_rows = (
        await session.execute(
            text(
                "SELECT id, contribution_id, campaign_id, event_id, gross_amount, "
                "performer_share, venue_share, cause_share, platform_fee "
                "FROM financial_settlements"
            )
        )
    ).mappings().all()
    scanned["financial_settlements"] = len(settlement_rows)
    sett_by_contrib = {r["contribution_id"]: r for r in settlement_rows}

    for ct in contrib_rows:
        if ct["cause_id"] not in causes_by_id:
            _add(
                "contribution",
                ct["id"],
                "contributions.cause_id must reference an existing cause",
                f"cause_id={ct['cause_id']!r}",
                "High",
                f"Reconcile cause_id for contribution {ct['id']}.",
            )
        if ct["event_id"] and ct["event_id"] not in events_by_id:
            _add(
                "contribution",
                ct["id"],
                "contributions.event_id must reference an existing event",
                f"event_id={ct['event_id']!r}",
                "High",
                f"Reconcile event_id for contribution {ct['id']}.",
            )
        sett = sett_by_contrib.get(ct["id"])
        if sett is None:
            _add(
                "contribution",
                ct["id"],
                "Every contribution must have a corresponding financial_settlements record",
                "Missing financial_settlements row",
                "High",
                f"Generate settlement record for contribution {ct['id']}.",
            )
        else:
            total_alloc = (
                Decimal(str(sett["performer_share"] or 0))
                + Decimal(str(sett["venue_share"] or 0))
                + Decimal(str(sett["cause_share"] or 0))
                + Decimal(str(sett["platform_fee"] or 0))
            )
            gross = Decimal(str(sett["gross_amount"] or 0))
            if abs(total_alloc - gross) > Decimal("0.02"):
                _add(
                    "financial_settlement",
                    sett["id"],
                    f"Settlement allocations must sum to gross_amount ({gross})",
                    f"sum={total_alloc}",
                    "Critical",
                    f"Recalculate decimal allocations for settlement {sett['id']}.",
                )

    # Model 2 events must never have financial_settlements
    for s in settlement_rows:
        ev = events_by_id.get(s["event_id"])
        if ev and ev["event_model"] == "model_2_open_talent":
            _add(
                "financial_settlement",
                s["id"],
                "Model 2 (Open Talent) events must not have financial settlements",
                f"settlement exists on model_2_open_talent event {ev['id']}",
                "Critical",
                f"Investigate and reverse invalid Model 2 settlement {s['id']}.",
            )

    # Cause current_amount reconciliation against contributions
    contrib_sums = (
        await session.execute(
            text(
                "SELECT cause_id, COALESCE(SUM(impact_amount), 0) AS total_impact "
                "FROM contributions GROUP BY cause_id"
            )
        )
    ).mappings().all()
    sum_by_cause = {r["cause_id"]: float(r["total_impact"] or 0) for r in contrib_sums}
    for cid, c in causes_by_id.items():
        if synthetic_only and not str(cid).startswith("cause-0"):
            continue
        actual_sum = sum_by_cause.get(cid, 0.0)
        stored_amt = float(c["current_amount"] or 0.0)
        if abs(stored_amt - actual_sum) > 0.05:
            _add(
                "cause",
                cid,
                f"causes.current_amount must match SUM(contributions.impact_amount) ({actual_sum:.2f})",
                f"current_amount={stored_amt:.2f}",
                "High",
                f"Reconcile current_amount of cause {cid} to {actual_sum:.2f} from persisted contributions.",
            )

    # Notifications reference check
    notif_rows = (
        await session.execute(
            text("SELECT id, recipient_id, source_entity_id, source_entity_type FROM notifications")
        )
    ).mappings().all()
    scanned["notifications"] = len(notif_rows)
    for n in notif_rows:
        etype = (n["source_entity_type"] or "").lower()
        eid_ref = n["source_entity_id"]
        if etype == "event" and eid_ref and eid_ref not in events_by_id:
            _add(
                "notification",
                n["id"],
                "notifications.source_entity_id (event) must reference an existing event",
                f"source_entity_id={eid_ref!r}",
                "Medium",
                f"Archive or clear stale event reference on notification {n['id']}.",
            )
        if etype == "venue" and eid_ref and eid_ref not in venues_by_id:
            _add(
                "notification",
                n["id"],
                "notifications.source_entity_id (venue) must reference an existing venue",
                f"source_entity_id={eid_ref!r}",
                "Medium",
                f"Archive or clear stale venue reference on notification {n['id']}.",
            )

    # Agentic tasks ownership & steps check
    agentic_rows = (
        await session.execute(
            text("SELECT id, user_id, title, status FROM agentic_tasks")
        )
    ).mappings().all()
    scanned["agentic_tasks"] = len(agentic_rows)
    for at in agentic_rows:
        if at["user_id"] and at["user_id"] not in users_by_id:
            _add(
                "agentic_task",
                at["id"],
                "agentic_tasks.user_id must reference an existing user",
                f"user_id={at['user_id']!r}",
                "High",
                f"Assign valid owner or archive orphaned task {at['id']}.",
            )

    counts = {"Critical": 0, "High": 0, "Medium": 0, "Low": 0}
    for f in findings:
        counts[f.severity] += 1

    return {
        "read_only": True,
        "synthetic_only": synthetic_only,
        "summary": {
            "total_findings": len(findings),
            "critical": counts["Critical"],
            "high": counts["High"],
            "medium": counts["Medium"],
            "low": counts["Low"],
            "entities_scanned": scanned,
        },
        "findings": [f.to_dict() for f in findings],
    }
