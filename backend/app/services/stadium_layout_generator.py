"""Deterministic Large-Capacity Stadium & Concert Ground Layout Generator (Task 2).

Generates reproducible 2,000-5,000 capacity VenueView layouts with concentric
curved stadium bowls, radial aisles, tiered elevations, and 1:1 PostgreSQL
seat/zone inventory reconciliation.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.users import UserRecord
from app.services.pg_venueview_service import VenueViewService


@dataclass(frozen=True)
class LargeEventSpec:
    event_id: str
    venue_id: str
    title: str
    venue_name: str
    venue_type: str
    city: str
    event_model: str
    target_capacity: int
    reserved_seats: int
    standing_capacity: int
    is_free: bool
    cause_id: Optional[str] = None
    cause_name: Optional[str] = None


LARGE_CAPACITY_EVENT_SPECS: Tuple[LargeEventSpec, ...] = (
    LargeEventSpec(
        event_id="evt-grand-arena-5000",
        venue_id="ven-grand-arena-5000",
        title="STAGE Grand Live Arena",
        venue_name="STAGE National Outdoor Stadium",
        venue_type="outdoor_stadium",
        city="Chennai",
        event_model="model_1_commercial",
        target_capacity=5000,
        reserved_seats=5000,
        standing_capacity=0,
        is_free=False,
        cause_id="cause-1",
        cause_name="Clean Water & Coastal Resilience",
    ),
    LargeEventSpec(
        event_id="evt-music-festival-4000",
        venue_id="ven-music-festival-4000",
        title="STAGE Music Festival",
        venue_name="Chennai Harbour Concert Ground",
        venue_type="outdoor_concert_ground",
        city="Chennai",
        event_model="model_1_commercial",
        target_capacity=4000,
        reserved_seats=2500,
        standing_capacity=1500,
        is_free=False,
        cause_id="cause-1",
        cause_name="Clean Water & Coastal Resilience",
    ),
    LargeEventSpec(
        event_id="evt-open-air-3000",
        venue_id="ven-open-air-3000",
        title="STAGE Open-Air Amphitheatre Gala",
        venue_name="Breezeway Open-Air Amphitheatre Bowl",
        venue_type="outdoor_amphitheatre",
        city="Bengaluru",
        event_model="model_1_commercial",
        target_capacity=3000,
        reserved_seats=3000,
        standing_capacity=0,
        is_free=False,
        cause_id="cause-1",
        cause_name="Clean Water & Coastal Resilience",
    ),
    LargeEventSpec(
        event_id="evt-community-mega-2000",
        venue_id="ven-community-mega-2000",
        title="STAGE Community Mega Performance",
        venue_name="Civic Commons Open-Air Performance Ground",
        venue_type="open_air_performance_ground",
        city="Hyderabad",
        event_model="model_3_cause_driven",
        target_capacity=2000,
        reserved_seats=2000,
        standing_capacity=0,
        is_free=True,
        cause_id="cause-1",
        cause_name="Clean Water & Coastal Resilience",
    ),
    LargeEventSpec(
        event_id="evt-indoor-concert-2000",
        venue_id="ven-indoor-concert-2000",
        title="STAGE Symphony Hall Concert",
        venue_name="Grand Acoustic Concert Auditorium",
        venue_type="indoor_concert_hall",
        city="Mumbai",
        event_model="model_1_commercial",
        target_capacity=2000,
        reserved_seats=2000,
        standing_capacity=0,
        is_free=False,
        cause_id="cause-1",
        cause_name="Clean Water & Coastal Resilience",
    ),
    LargeEventSpec(
        event_id="evt-indoor-arena-3000",
        venue_id="ven-indoor-arena-3000",
        title="STAGE Indoor Performance Showcase",
        venue_name="Metropolitan Indoor Performance Arena",
        venue_type="indoor_theatre",
        city="Delhi",
        event_model="model_2_open_talent",
        target_capacity=3000,
        reserved_seats=3000,
        standing_capacity=0,
        is_free=True,
    ),
)


def generate_deterministic_stadium_plan(spec: LargeEventSpec) -> Dict[str, Any]:
    """Generate exact, deterministic concentric stadium/concert seating coordinates.

    Guarantees:
    - Exact seat count == spec.reserved_seats
    - Exact standing zone capacity == spec.standing_capacity
    - Total capacity == spec.target_capacity
    - Unique seat_code for every seat
    - Grounded elevations (y_m >= 0) with radial aisles and stage sightline yaw_deg
    """
    stage_x, stage_z = 0.0, -24.0
    tiers = [
        {
            "code": "LOWER",
            "name": "Lower Bowl",
            "level_name": "Lower Bowl",
            "level_index": 0,
            "base_y": 0.4,
            "row_rise": 0.28,
            "r_start": 26.0,
            "row_step": 1.15,
            "tier_label": "vip" if not spec.is_free else "standard",
            "price": Decimal("1800.00") if not spec.is_free else Decimal("0.00"),
            "share": 0.28,
        },
        {
            "code": "MID",
            "name": "Middle Tier",
            "level_name": "Middle Tier",
            "level_index": 1,
            "base_y": 4.8,
            "row_rise": 0.34,
            "r_start": 40.0,
            "row_step": 1.2,
            "tier_label": "premium" if not spec.is_free else "standard",
            "price": Decimal("1200.00") if not spec.is_free else Decimal("0.00"),
            "share": 0.36,
        },
        {
            "code": "UPPER",
            "name": "Upper Grandstand",
            "level_name": "Upper Tier",
            "level_index": 2,
            "base_y": 9.8,
            "row_rise": 0.38,
            "r_start": 56.0,
            "row_step": 1.25,
            "tier_label": "economy" if not spec.is_free else "standard",
            "price": Decimal("700.00") if not spec.is_free else Decimal("0.00"),
            "share": 0.36,
        },
    ]

    # Exact seat allocation per tier summing to spec.reserved_seats
    tier_targets: List[int] = []
    allocated = 0
    for idx, t in enumerate(tiers):
        if idx == len(tiers) - 1:
            cnt = max(0, spec.reserved_seats - allocated)
        else:
            cnt = int(round(spec.reserved_seats * t["share"]))
            allocated += cnt
        tier_targets.append(cnt)

    # Standing zones (when spec.standing_capacity > 0, e.g. STAGE Music Festival)
    zones: List[Dict[str, Any]] = []
    if spec.standing_capacity > 0:
        pit_cap = int(round(spec.standing_capacity * 0.4))
        lawn_cap = spec.standing_capacity - pit_cap
        zones.append(
            {
                "section_code": "PIT",
                "section_name": "Front Stage Standing Pit",
                "name": "Front Stage Standing Pit",
                "zone_type": "standing",
                "capacity": pit_cap,
                "price": Decimal("1500.00") if not spec.is_free else Decimal("0.00"),
                "x": 0.0,
                "y": 0.0,
                "z": -10.0,
                "width_m": 26.0,
                "depth_m": 10.0,
            }
        )
        zones.append(
            {
                "section_code": "GA",
                "section_name": "Festival Lawn General Admission",
                "name": "Festival Lawn GA",
                "zone_type": "standing",
                "capacity": lawn_cap,
                "price": Decimal("900.00") if not spec.is_free else Decimal("0.00"),
                "x": 0.0,
                "y": 0.0,
                "z": 3.0,
                "width_m": 32.0,
                "depth_m": 14.0,
            }
        )

    sections: List[Dict[str, Any]] = []
    seats: List[Dict[str, Any]] = []
    arc_span_rad = math.radians(160.0) if spec.venue_type == "outdoor_stadium" else math.radians(115.0)
    seat_pitch_m = 0.88

    for t_idx, tier in enumerate(tiers):
        target_cnt = tier_targets[t_idx]
        if target_cnt <= 0:
            continue

        sec_seats: List[Dict[str, Any]] = []
        row_idx = 0
        # If standing pit exists, raise lower bowl base_y to 2.2m to guarantee clear sightlines
        effective_base_y = max(tier["base_y"], 2.2) if (spec.standing_capacity > 0 and t_idx == 0) else tier["base_y"]

        while len(sec_seats) < target_cnt:
            radius = tier["r_start"] + row_idx * tier["row_step"]
            y_m = round(effective_base_y + row_idx * tier["row_rise"], 3)
            arc_len = radius * arc_span_rad
            # Leave 3 radial aisles by skipping slots every 20 seats
            raw_slots = max(12, int(arc_len / seat_pitch_m))
            row_label = f"{tier['code'][0]}{row_idx + 1}"
            seat_num = 1
            for s_idx in range(raw_slots):
                if len(sec_seats) >= target_cnt:
                    break
                # Radial aisle gaps at 25%, 50%, 75% of arc
                frac = (s_idx + 0.5) / raw_slots
                if abs(frac - 0.25) < 0.018 or abs(frac - 0.5) < 0.022 or abs(frac - 0.75) < 0.018:
                    continue
                ang = -arc_span_rad / 2 + frac * arc_span_rad
                x_m = round(math.sin(ang) * radius, 3)
                z_m = round(stage_z + math.cos(ang) * radius, 3)
                dx = stage_x - x_m
                dz = stage_z - z_m
                yaw_deg = round(math.degrees(math.atan2(dx, -dz)), 2)
                seat_code = f"{tier['code']}-{row_label}-{seat_num}"
                sec_seats.append(
                    {
                        "section_code": tier["code"],
                        "row_label": row_label,
                        "row_order": row_idx,
                        "seat_number": seat_num,
                        "seat_label": str(seat_num),
                        "seat_code": seat_code,
                        "x_m": x_m,
                        "y_m": y_m,
                        "z_m": z_m,
                        "yaw_deg": yaw_deg,
                        "is_accessible": row_idx == 0 and (seat_num == 1 or seat_num == 2),
                    }
                )
                seat_num += 1
            row_idx += 1

        sections.append(
            {
                "code": tier["code"],
                "name": tier["name"],
                "level_name": tier["level_name"],
                "level_index": tier["level_index"],
                "elevation_m": effective_base_y,
                "pricing_tier": tier["tier_label"],
                "default_price": tier["price"],
                "capacity": len(sec_seats),
                "admission_type": "reserved_seating",
            }
        )
        seats.extend(sec_seats)

    return {
        "spec": spec,
        "bounds": {"width_m": 140.0, "depth_m": 150.0, "height_m": 28.0},
        "stage": {"x_m": stage_x, "y_m": 0.0, "z_m": stage_z, "width_m": 26.0, "depth_m": 10.0, "height_m": 1.6},
        "sections": sections,
        "zones": zones,
        "seats": seats,
        "total_reserved": len(seats),
        "total_standing": sum(z["capacity"] for z in zones),
        "total_capacity": len(seats) + sum(z["capacity"] for z in zones),
    }


def generate_deterministic_indoor_auditorium_plan(spec: LargeEventSpec) -> Dict[str, Any]:
    """Generate exact, deterministic enclosed indoor auditorium seating with tiered balconies.

    Uses rectangular/gently-curved auditorium rows (Main Orchestra, Dress Circle Mezzanine,
    Upper Balcony) inside acoustic walls rather than an outdoor concentric stadium bowl.
    """
    is_3k = spec.target_capacity >= 2800
    bounds_w = 64.0 if is_3k else 56.0
    bounds_d = 76.0 if is_3k else 68.0
    stage_x, stage_z = 0.0, -(bounds_d * 0.34)
    seat_pitch_m = 0.88
    usable_half_w = (bounds_w * 0.5) - 4.0

    tiers = [
        {
            "code": "ORCH",
            "name": "Main Orchestra",
            "level_name": "Main Orchestra",
            "level_index": 0,
            "base_y": 0.25,
            "row_rise": 0.22,
            "z_start": stage_z + 9.5,
            "row_step": 1.12,
            "tier_label": "vip" if not spec.is_free else "standard",
            "price": Decimal("1800.00") if not spec.is_free else Decimal("0.00"),
            "share": 0.44,
        },
        {
            "code": "MEZZ",
            "name": "Dress Circle Mezzanine",
            "level_name": "Dress Circle",
            "level_index": 1,
            "base_y": 5.2,
            "row_rise": 0.30,
            "z_start": stage_z + 18.0,
            "row_step": 1.18,
            "tier_label": "premium" if not spec.is_free else "standard",
            "price": Decimal("1200.00") if not spec.is_free else Decimal("0.00"),
            "share": 0.30,
        },
        {
            "code": "BALC",
            "name": "Upper Balcony",
            "level_name": "Upper Balcony",
            "level_index": 2,
            "base_y": 10.2,
            "row_rise": 0.34,
            "z_start": stage_z + 25.5,
            "row_step": 1.22,
            "tier_label": "economy" if not spec.is_free else "standard",
            "price": Decimal("700.00") if not spec.is_free else Decimal("0.00"),
            "share": 0.26,
        },
    ]

    tier_targets: List[int] = []
    allocated = 0
    for idx, t in enumerate(tiers):
        if idx == len(tiers) - 1:
            cnt = max(0, spec.reserved_seats - allocated)
        else:
            cnt = int(round(spec.reserved_seats * t["share"]))
            allocated += cnt
        tier_targets.append(cnt)

    sections: List[Dict[str, Any]] = []
    seats: List[Dict[str, Any]] = []

    for tier, target_cnt in zip(tiers, tier_targets):
        sec_seats: List[Dict[str, Any]] = []
        row_idx = 0
        cols_per_row = int((usable_half_w * 2) / seat_pitch_m)

        while len(sec_seats) < target_cnt:
            z_base = tier["z_start"] + row_idx * tier["row_step"]
            y_m = round(tier["base_y"] + row_idx * tier["row_rise"], 3)
            row_label = f"{tier['code'][0]}{row_idx + 1}"
            seat_num = 1
            for s_idx in range(cols_per_row):
                if len(sec_seats) >= target_cnt:
                    break
                frac = (s_idx + 0.5) / cols_per_row
                # Central aisle (50%) and side aisles (22%, 78%)
                if abs(frac - 0.5) < 0.025 or abs(frac - 0.22) < 0.02 or abs(frac - 0.78) < 0.02:
                    continue
                x_m = round(-usable_half_w + frac * (usable_half_w * 2), 3)
                # Subtle auditorium row curve toward outer edges
                curve_z = ((x_m / usable_half_w) ** 2) * 1.4
                z_m = round(z_base - curve_z, 3)
                dx = stage_x - x_m
                dz = stage_z - z_m
                yaw_deg = round(math.degrees(math.atan2(dx, -dz)), 2)
                seat_code = f"{tier['code']}-{row_label}-{seat_num}"
                sec_seats.append(
                    {
                        "section_code": tier["code"],
                        "row_label": row_label,
                        "row_order": row_idx,
                        "seat_number": seat_num,
                        "seat_label": str(seat_num),
                        "seat_code": seat_code,
                        "x_m": x_m,
                        "y_m": y_m,
                        "z_m": z_m,
                        "yaw_deg": yaw_deg,
                        "is_accessible": row_idx == 0 and (seat_num == 1 or seat_num == 2),
                    }
                )
                seat_num += 1
            row_idx += 1

        sections.append(
            {
                "code": tier["code"],
                "name": tier["name"],
                "level_name": tier["level_name"],
                "level_index": tier["level_index"],
                "elevation_m": tier["base_y"],
                "pricing_tier": tier["tier_label"],
                "default_price": tier["price"],
                "capacity": len(sec_seats),
                "admission_type": "reserved_seating",
            }
        )
        seats.extend(sec_seats)

    return {
        "spec": spec,
        "bounds": {"width_m": bounds_w, "depth_m": bounds_d, "height_m": 22.0 if not is_3k else 24.0},
        "stage": {"x_m": stage_x, "y_m": 0.0, "z_m": stage_z, "width_m": 22.0, "depth_m": 9.0, "height_m": 1.35},
        "sections": sections,
        "zones": [],
        "seats": seats,
        "total_reserved": len(seats),
        "total_standing": 0,
        "total_capacity": len(seats),
    }


def generate_deterministic_plan(spec: LargeEventSpec) -> Dict[str, Any]:
    """Dispatch to the appropriate outdoor stadium or indoor auditorium layout generator."""
    vtype = (spec.venue_type or "").lower()
    if any(k in vtype for k in ("indoor", "cinema", "theatre", "theater", "concert_hall", "auditorium")):
        return generate_deterministic_indoor_auditorium_plan(spec)
    return generate_deterministic_stadium_plan(spec)


async def seed_large_capacity_venueview_events(
    session: AsyncSession,
    *,
    vv_service: VenueViewService,
    org_actor: UserRecord,
    provider_actor: UserRecord,
) -> List[Dict[str, Any]]:
    """Idempotently seed the 4 large-capacity (2,000-5,000) events, venues, and published layouts."""
    results: List[Dict[str, Any]] = []
    for spec in LARGE_CAPACITY_EVENT_SPECS:
        # Ensure venue exists
        await session.execute(
            text(
                """
                INSERT INTO stage_venues (
                    id, name, venue_type, address, neighborhood, city,
                    capacity, price_per_hour, available_slots, amenities,
                    provider_id, provider_name, status
                )
                VALUES (
                    :vid, :name, :vtype, 'STAGE Arena Grounds', 'Central District', :city,
                    :cap, 50000.00, '["Evening","Full Day"]'::jsonb, '["Parking","Accessible Entry","Restrooms"]'::jsonb,
                    :pid, :pname, 'verified'
                )
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {
                "vid": spec.venue_id,
                "name": spec.venue_name,
                "vtype": spec.venue_type,
                "city": spec.city,
                "cap": spec.target_capacity,
                "pid": provider_actor.id,
                "pname": provider_actor.name,
            },
        )

        # Ensure event exists
        desc = (
            f"{spec.title} — {spec.target_capacity:,}-capacity live event.\n"
            '<!-- STAGE_META:{"performer_percentage": 15, "venue_percentage": 15} -->'
            if spec.event_model == "model_1_commercial"
            else f"{spec.title} — {spec.target_capacity:,}-capacity community & open-access event."
        )
        await session.execute(
            text(
                """
                INSERT INTO events (
                    id, title, art_form, date, time, venue_name, city,
                    description, performer_id, performer_name, organiser_id, organiser_name,
                    cause_id, cause_name, cause_percentage, event_model, ticketing_type,
                    price_label, total_capacity, available_seats, status, is_published, venue_id
                )
                VALUES (
                    :eid, :title, 'Live Concert', '2026-12-28', '18:30', :vname, :city,
                    :desc, :oid, :oname, :oid, :oname,
                    :cid, :cname, :cpct, :emodel, :ttype,
                    :plabel, :cap, :cap, 'published', true, :vid
                )
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {
                "eid": spec.event_id,
                "title": spec.title,
                "vname": spec.venue_name,
                "city": spec.city,
                "desc": desc,
                "oid": org_actor.id,
                "oname": org_actor.name,
                "cid": spec.cause_id,
                "cname": spec.cause_name,
                "cpct": Decimal("70.00") if spec.event_model == "model_1_commercial" else Decimal("0.00"),
                "emodel": spec.event_model,
                "ttype": "paid" if not spec.is_free else "free_rsvp",
                "plabel": "₹700–₹1,800" if not spec.is_free else "Free RSVP",
                "cap": spec.target_capacity,
                "vid": spec.venue_id,
            },
        )

        # Check if layout already published
        pub = await vv_service.repo.get_latest_published_layout(spec.venue_id)
        if pub is None:
            plan = generate_deterministic_plan(spec)
            is_indoor = any(
                k in (spec.venue_type or "").lower()
                for k in ("indoor", "cinema", "theatre", "theater", "concert_hall", "auditorium")
            )
            draft = await vv_service.create_layout_draft(
                venue_id=spec.venue_id,
                name=f"{spec.venue_name} ({spec.target_capacity:,})",
                bounds_json=plan["bounds"],
                current_user=provider_actor,
            )
            await vv_service.add_spatial_feature(
                layout_id=draft.id,
                feature_type="stage",
                name="Main Auditorium Stage" if is_indoor else "Main Stadium Stage",
                x_m=plan["stage"]["x_m"],
                y_m=plan["stage"]["y_m"],
                z_m=plan["stage"]["z_m"],
                dimensions_json={
                    "width_m": plan["stage"]["width_m"],
                    "depth_m": plan["stage"]["depth_m"],
                    "height_m": plan["stage"]["height_m"],
                },
                current_user=provider_actor,
            )

            level_ids: Dict[int, str] = {}
            for sec in plan["sections"]:
                lvl_idx = int(sec["level_index"])
                if lvl_idx not in level_ids:
                    lvl = await vv_service.add_level(
                        layout_id=draft.id,
                        name=sec["level_name"],
                        level_index=lvl_idx,
                        elevation_m=float(sec["elevation_m"]),
                        current_user=provider_actor,
                    )
                    level_ids[lvl_idx] = lvl.id

                sec_rec = await vv_service.add_section(
                    layout_id=draft.id,
                    level_id=level_ids[lvl_idx],
                    name=sec["name"],
                    code=sec["code"],
                    admission_type="reserved_seating",
                    capacity=int(sec["capacity"]),
                    pricing_tier=sec["pricing_tier"],
                    default_price=sec["default_price"],
                    current_user=provider_actor,
                )

                sec_seats = [s for s in plan["seats"] if s["section_code"] == sec["code"]]
                rows_seen: Dict[str, str] = {}
                bulk_payload: List[Dict[str, Any]] = []
                for s in sec_seats:
                    rl = s["row_label"]
                    if rl not in rows_seen:
                        r_rec = await vv_service.add_row(
                            layout_id=draft.id,
                            section_id=sec_rec.id,
                            row_label=rl,
                            row_order=int(s["row_order"]),
                            elevation_m=float(s["y_m"]),
                            current_user=provider_actor,
                        )
                        rows_seen[rl] = r_rec.id
                    bulk_payload.append(
                        {
                            "row_id": rows_seen[rl],
                            "seat_label": s["seat_label"],
                            "seat_code": s["seat_code"],
                            "x_m": s["x_m"],
                            "y_m": s["y_m"],
                            "z_m": s["z_m"],
                            "yaw_deg": s["yaw_deg"],
                            "is_accessible": s["is_accessible"],
                        }
                    )
                # Bulk insert in chunks of 500
                for i in range(0, len(bulk_payload), 500):
                    await vv_service.bulk_add_seats(
                        layout_id=draft.id,
                        section_id=sec_rec.id,
                        seats=bulk_payload[i : i + 500],
                        current_user=provider_actor,
                    )

            for z in plan["zones"]:
                z_sec = await vv_service.add_section(
                    layout_id=draft.id,
                    level_id=level_ids.get(0),
                    name=z["section_name"],
                    code=z["section_code"],
                    admission_type="general_admission",
                    capacity=int(z["capacity"]),
                    pricing_tier="standing",
                    default_price=z["price"],
                    current_user=provider_actor,
                )
                await vv_service.add_zone(
                    layout_id=draft.id,
                    section_id=z_sec.id,
                    name=z["name"],
                    zone_type=z["zone_type"],
                    capacity=int(z["capacity"]),
                    position_json={"x": z["x"], "y": z["y"], "z": z["z"]},
                    dimensions_json={"width_m": z["width_m"], "depth_m": z["depth_m"]},
                    current_user=provider_actor,
                )

            pub = await vv_service.publish_layout(layout_id=draft.id, current_user=provider_actor)

        ev_row = (
            await session.execute(
                text("SELECT venue_layout_version_id FROM events WHERE id = :eid"),
                {"eid": spec.event_id},
            )
        ).mappings().first()
        if ev_row and ev_row["venue_layout_version_id"] != pub.id:
            await vv_service.associate_layout_and_initialize_inventory(
                event_id=spec.event_id,
                layout_id=pub.id,
                current_user=org_actor,
            )

        results.append(
            {
                "event_id": spec.event_id,
                "title": spec.title,
                "target_capacity": spec.target_capacity,
                "layout_id": pub.id,
            }
        )
    return results
