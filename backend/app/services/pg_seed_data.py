"""Idempotent PostgreSQL synthetic dataset & VenueView layout seeder/repair (Task 23A).

Never truncates, drops, or overwrites user-created records. Uses ON CONFLICT /
existence checks so it is safe to run repeatedly against ``stage_v3_mig_test``.
"""
from __future__ import annotations

import json
import logging
import math
import os
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.users import UserRepository
from app.services.pg_venueview_service import VenueViewService
from app.services.stadium_layout_generator import seed_large_capacity_venueview_events

logger = logging.getLogger(__name__)


def is_synthetic_seeding_allowed() -> bool:
    """Restrict synthetic seeding strictly to explicit dev/test environments."""
    env = (
        os.getenv("STAGE_ENV")
        or os.getenv("ENVIRONMENT")
        or os.getenv("APP_ENV")
        or "development"
    ).strip().lower()
    if env in {"prod", "production"}:
        return False
    if os.getenv("STAGE_ALLOW_SYNTHETIC_SEED", "").strip().lower() == "false":
        return False
    return env in {"development", "dev", "test", "testing", "local"}


async def seed_postgres_synthetic_data(session: AsyncSession) -> Dict[str, Any]:
    """Ensure valid Model 1/2/3 synthetic events, venues, causes, and VenueView layout exist."""
    if not is_synthetic_seeding_allowed():
        logger.info("Synthetic seeding skipped in production/disallowed environment.")
        return {"seeded": False, "skipped_reason": "environment_restricted"}
    users_repo = UserRepository(session)
    provider = await users_repo.get_by_id("usr-heritage")
    organiser = await users_repo.get_by_id("usr-delta")
    admin = await users_repo.get_by_id("usr-admin")
    actor = provider or admin
    org_actor = organiser or admin

    # 1. Stage Venues (idempotent upsert for synthetic IDs venue-01..venue-04)
    venues = [
        (
            "venue-01",
            "The Vault Amphitheater",
            "Historic Brick Amphitheater",
            "14 River Heritage Way",
            "South Waterfront",
            "Kolkata",
            140,
            200,
            "140 seated · 200 total",
            ["Music", "Theatre", "Spoken Word"],
            ["Natural Stone Acoustics", "Tuning Green Room", "DMX Lighting Rig", "PA Soundboard"],
            "Open for Weekend Dusk & Evening slots",
            "open_slots",
            "Heritage Arts Trust",
            "Non-profit cultural steward",
            "70% cause / 15% performer / 15% venue",
            "https://images.unsplash.com/photo-1524368535928-5b5e00ddc76b?w=900&auto=format&fit=crop&q=85",
        ),
        (
            "venue-02",
            "The Heritage Mill Loft",
            "Daylit Industrial Warehouse",
            "Compound 10, Cotton Mills Estate",
            "Textile Mills District",
            "Mumbai",
            90,
            150,
            "90 seated / sprung floor",
            ["Dance", "Theatre", "Street Performance"],
            ["Sprung Harlequin Dance Floor", "Double-height Grid", "Blackout Curtains", "Changing Suites"],
            "Curated slots open for Dec & Jan",
            "curated_application",
            "Priya Sanghavi",
            "Stage Curator & Choreographer",
            "70% cause / 15% performer / 15% venue",
            "https://images.unsplash.com/photo-1519750157634-b6d493a0f77c?w=900&auto=format&fit=crop&q=85",
        ),
        (
            "venue-03",
            "The Sunken Garden Pavilion",
            "Open-Air Terraced Courtyard",
            "Gate 4, Botanical Commons",
            "Civic Esplanade",
            "New Delhi",
            220,
            400,
            "220 terraced lawn seats",
            ["Street Performance", "Music", "Spoken Word"],
            ["Weather-protected Canopy", "Solar Powered Audio", "360° Amphitheatric Sightlines"],
            "Sundays & Public Holidays available",
            "weekend_only",
            "Civic Green Arts Board",
            "Public space curator",
            "100% free venue hire for verified social-impact events",
            "https://images.unsplash.com/photo-1540039155733-5bb30b53aa14?w=900&auto=format&fit=crop&q=85",
        ),
        (
            "venue-04",
            "Acoustic Cellar at Old Mill",
            "Intimate Underground Listening Room",
            "Basement Level, 88 Brigade Lane",
            "Fort Heritage Quarter",
            "Bengaluru",
            55,
            70,
            "55 intimate cabaret seating",
            ["Spoken Word", "Music", "Theatre"],
            ["Warm Velvet Drapes", "Boutique Microphones", "Espresso Bar", "Multitrack Live Recording"],
            "Thursday & Friday open mic / residency slots",
            "open_slots",
            "Marcus Roy",
            "Sound Engineer & Venue Owner",
            "Free community open-talent nights & Model 1 residencies",
            "https://images.unsplash.com/photo-1517457373958-b7bdd4587205?w=900&auto=format&fit=crop&q=85",
        ),
    ]
    for v in venues:
        await session.execute(
            text(
                """
                INSERT INTO stage_venues (
                    id, name, venue_type, address, neighborhood, city,
                    seated_capacity, standing_capacity, formatted_capacity,
                    suitable_categories, amenities, availability_notice,
                    availability_status, host_name, host_role, host_policy,
                    image_url, is_demonstration, provider_id, is_published, status
                )
                VALUES (
                    :id, :name, :vtype, :addr, :neigh, :city,
                    :seated, :standing, :fmt,
                    CAST(:cats AS jsonb), CAST(:amens AS jsonb), :notice,
                    :avail, :hname, :hrole, :hpol,
                    :img, true, :pid, true, 'published'
                )
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {
                "id": v[0],
                "name": v[1],
                "vtype": v[2],
                "addr": v[3],
                "neigh": v[4],
                "city": v[5],
                "seated": v[6],
                "standing": v[7],
                "fmt": v[8],
                "cats": json.dumps(v[9]),
                "amens": json.dumps(v[10]),
                "notice": v[11],
                "avail": v[12],
                "hname": v[13],
                "hrole": v[14],
                "hpol": v[15],
                "img": v[16],
                "pid": provider.id if provider else None,
            },
        )

    # 2. Verified Causes
    causes = [
        (
            "cause-01",
            "Instruments for Riverbank Classrooms",
            "Empowering 500 children along the delta with violins, harmoniums, and dedicated music mentorship.",
            "Every ticket contribution funds handmade student instruments and weekly community lessons.",
            500000.0,
            384500.0,
            "Delta Melody Foundation",
            "Grassroots Arts Non-Profit",
            "Youth Arts Education",
            "https://images.unsplash.com/photo-1509062522246-3755977927d7?w=900&auto=format&fit=crop&q=85",
        ),
        (
            "cause-02",
            "Shelter Stories: Creative Therapy for Youth",
            "Weekly expressive theatre workshops and poetry open mics for adolescents in transit shelters.",
            "Transforming personal adversity into poignant stage storytelling.",
            350000.0,
            295000.0,
            "Compassion Arts Collective",
            "Community Mental Health Alliance",
            "Mental Health & Shelter Support",
            "https://images.unsplash.com/photo-1488521787991-ed7bbaae773c?w=900&auto=format&fit=crop&q=85",
        ),
        (
            "cause-03",
            "Preserving Delta Folk & Classical Traditions",
            "Archiving, paying fair performance stipends, and digitizing endangered oral folk traditions.",
            "Providing dignified performance fees and studio archiving for elder folk master musicians.",
            750000.0,
            560000.0,
            "Living Heritage Trust",
            "Cultural Preservation Initiative",
            "Folk Preservation & Elder Care",
            "https://images.unsplash.com/photo-1460723237483-7a6dc9d0b212?w=900&auto=format&fit=crop&q=85",
        ),
        (
            "cause-04",
            "Green Stages: Low-Carbon Public Art",
            "Solar-powered stage setups and zero-waste community festivals across municipal parks.",
            "Pioneering mobile solar batteries and compostable stage props for outdoor street ensembles.",
            280000.0,
            215000.0,
            "EcoArts Forum",
            "Environmental Action Society",
            "Ecological Action in Culture",
            "https://images.unsplash.com/photo-1542601906990-b4d3fb778b09?w=900&auto=format&fit=crop&q=85",
        ),
    ]
    for c in causes:
        await session.execute(
            text(
                """
                INSERT INTO causes (
                    id, title, tagline, description, target_amount, current_amount,
                    currency, organizer_name, organizer_type, organizer_verified,
                    focus_area, image_url, is_demonstration, organizer_id, status
                )
                VALUES (
                    :id, :title, :tag, :desc, :tgt, :cur,
                    '₹', :oname, :otype, true,
                    :focus, :img, true, :oid, 'active'
                )
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {
                "id": c[0],
                "title": c[1],
                "tag": c[2],
                "desc": c[3],
                "tgt": c[4],
                "cur": 0.0,
                "oname": c[6],
                "otype": c[7],
                "focus": c[8],
                "img": c[9],
                "oid": organiser.id if organiser else None,
            },
        )
        # Reconcile synthetic cause current_amount and linked_performances_count from real persisted records
        await session.execute(
            text(
                """
                UPDATE causes
                SET current_amount = COALESCE(
                    (SELECT SUM(impact_amount) FROM contributions WHERE cause_id = :cid),
                    0
                ),
                linked_performances_count = (
                    SELECT COUNT(*) FROM events WHERE cause_id = :cid
                )
                WHERE id = :cid AND is_demonstration = true
                """
            ),
            {"cid": c[0]},
        )

    # 3. Performer Profiles
    performers = [
        ("perf-mehta", "Aarav Mehta & Clara Dubois", "@mehta.dubois", "Music", "Kolkata", "usr-aarav"),
        ("perf-raghavan", "Divya Raghavan Movement Ensemble", "@divya.raghavan.dance", "Dance", "Mumbai", None),
        ("perf-soliloquy", "The Soliloquy Collective", "@soliloquy.theatre", "Theatre", "Mumbai", None),
        ("perf-kabir", "Kabir Sen & The Urban Bards", "@kabir.poet", "Spoken Word", "Bengaluru", None),
        ("perf-oldtown", "Old Town Brass Brigade", "@oldtownbrass", "Street Performance", "New Delhi", None),
        ("perf-zoya", "Zoya & The Nocturne Collective", "@zoyamakesmusic", "Music", "Bengaluru", None),
    ]
    for p in performers:
        await session.execute(
            text(
                """
                INSERT INTO performer_profiles (
                    id, name, handle, art_form, bio, verified, user_id
                )
                VALUES (:id, :name, :handle, :art, 'Verified STAGE performer.', true, :uid)
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {"id": p[0], "name": p[1], "handle": p[2], "art": p[3], "uid": p[5]},
        )

    # 4. Canonical Synthetic Events (Model 1 70/15/15, Model 2 Free RSVP, Model 3 Free + Separate Donation)
    meta_m1 = '<!-- STAGE_MODEL: {"cause_percentage": 70, "performer_percentage": 15, "venue_percentage": 15} --> '
    meta_m3 = '<!-- STAGE_MODEL: {"cause_percentage": 100, "performer_percentage": 0, "venue_percentage": 0} --> '
    meta_val = '<!-- STAGE_MODEL: {"validation_scenario": true, "incomplete_demo": true} --> '
    events = [
        {
            "id": "evt-01",
            "title": "Echoes of the Ghats: Sitar & Cello Dialogue",
            "performer_id": "perf-mehta",
            "performer_name": "Aarav Mehta & Clara Dubois",
            "performer_handle": "@mehta.dubois",
            "art_form": "Music",
            "sub_genre": "Indo-Classical & Chamber Fusion",
            "date": "Sat, Nov 28",
            "time": "7:30 PM",
            "date_time_iso": "2026-11-28T19:30:00",
            "venue_id": "venue-01",
            "venue_name": "The Vault Amphitheater",
            "neighborhood": "Old Waterfront Basin",
            "city": "Kolkata",
            "total_seats": 30,
            "available_seats": 30,
            "price_label": "₹450",
            "seat_status": "available",
            "image_url": "/images/events/evt-01-sitar-cello.svg",
            "description": meta_m1 + "An intimate dusk recital where centuries-old Hindustani ragas intertwine with contemplative European chamber harmonics.",
            "cause_id": "cause-01",
            "cause_name": "Instruments for Riverbank Classrooms",
            "cause_percentage": Decimal("70.00"),
            "featured": True,
            "event_model": "model_1_commercial",
            "ticketing_type": "paid_pass",
        },
        {
            "id": "evt-02",
            "title": "Shadows in Concrete: Contemporary Kathak",
            "performer_id": "perf-raghavan",
            "performer_name": "Divya Raghavan Movement Ensemble",
            "performer_handle": "@divya.raghavan.dance",
            "art_form": "Dance",
            "sub_genre": "Contemporary Classical Dance",
            "date": "Sun, Nov 29",
            "time": "6:00 PM",
            "date_time_iso": "2026-11-29T18:00:00",
            "venue_id": "venue-02",
            "venue_name": "The Heritage Mill Loft",
            "neighborhood": "Textile Mills District",
            "city": "Mumbai",
            "total_seats": 90,
            "available_seats": 12,
            "price_label": "₹600",
            "seat_status": "limited",
            "image_url": "/images/events/evt-02-kathak.svg",
            "description": meta_m1 + "A raw, kinetic exploration of migration, belonging, and memory.",
            "cause_id": "cause-03",
            "cause_name": "Preserving Delta Folk & Classical Traditions",
            "cause_percentage": Decimal("70.00"),
            "featured": True,
            "event_model": "model_1_commercial",
            "ticketing_type": "paid_pass",
        },
        {
            "id": "evt-03",
            "title": "The Unspoken Monologues: Voices from the Margin",
            "performer_id": "perf-soliloquy",
            "performer_name": "The Soliloquy Collective",
            "performer_handle": "@soliloquy.theatre",
            "art_form": "Theatre",
            "sub_genre": "Experimental Blackbox Drama",
            "date": "Thu, Dec 03",
            "time": "8:00 PM",
            "date_time_iso": "2026-12-03T20:00:00",
            "venue_id": "venue-02",
            "venue_name": "The Heritage Mill Loft",
            "neighborhood": "Textile Mills District",
            "city": "Mumbai",
            "total_seats": 65,
            "available_seats": 38,
            "price_label": "₹350",
            "seat_status": "available",
            "image_url": "/images/events/evt-03-monologues.svg",
            "description": meta_m1 + "Seven intensely vulnerable monologues written in collaboration with frontline workers.",
            "cause_id": "cause-02",
            "cause_name": "Shelter Stories: Creative Therapy for Youth",
            "cause_percentage": Decimal("70.00"),
            "featured": False,
            "event_model": "model_1_commercial",
            "ticketing_type": "paid_pass",
        },
        {
            "id": "evt-04",
            "title": "Verses for Sanity: Open Mic & Spoken Word Slam",
            "performer_id": "perf-kabir",
            "performer_name": "Kabir Sen & The Urban Bards",
            "performer_handle": "@kabir.poet",
            "art_form": "Spoken Word",
            "sub_genre": "Lyric Poetry & Storytelling",
            "date": "Fri, Dec 04",
            "time": "7:00 PM",
            "date_time_iso": "2026-12-04T19:00:00",
            "venue_id": "venue-04",
            "venue_name": "Acoustic Cellar at Old Mill",
            "neighborhood": "Fort Heritage Quarter",
            "city": "Bengaluru",
            "total_seats": 50,
            "available_seats": 28,
            "price_label": "Free entry / RSVP required",
            "seat_status": "available",
            "image_url": "/images/events/evt-04-spoken-word.svg",
            "description": "An electric evening of spoken word poetry. Community open mic slots open after the headline performance.",
            "cause_id": None,
            "cause_name": None,
            "cause_percentage": Decimal("0.00"),
            "featured": False,
            "event_model": "model_2_open_talent",
            "ticketing_type": "free_rsvp",
        },
        {
            "id": "evt-05",
            "title": "Brass & Echoes: Sunset Promenade Fanfare",
            "performer_id": "perf-oldtown",
            "performer_name": "Old Town Brass Brigade",
            "performer_handle": "@oldtownbrass",
            "art_form": "Street Performance",
            "sub_genre": "Acoustic Brass & Street Jazz",
            "date": "Sat, Dec 05",
            "time": "5:30 PM",
            "date_time_iso": "2026-12-05T17:30:00",
            "venue_id": "venue-03",
            "venue_name": "The Sunken Garden Pavilion",
            "neighborhood": "Civic Esplanade",
            "city": "New Delhi",
            "total_seats": 250,
            "available_seats": 110,
            "price_label": "Public open access · Donations welcomed",
            "seat_status": "available",
            "image_url": "/images/events/evt-05-brass-fanfare.svg",
            "description": "Reclaiming public squares with soaring trumpets and dholak-infused street rhythms. 100% of voluntary donations go directly to Green Stages.",
            "cause_id": "cause-04",
            "cause_name": "Green Stages: Low-Carbon Public Art",
            "cause_percentage": Decimal("100.00"),
            "featured": False,
            "event_model": "model_3_cause_driven",
            "ticketing_type": "open_walkin",
        },
        {
            "id": "evt-06",
            "title": "Midnight Raga & Ambient Synths",
            "performer_id": "perf-zoya",
            "performer_name": "Zoya & The Nocturne Collective",
            "performer_handle": "@zoyamakesmusic",
            "art_form": "Music",
            "sub_genre": "Ambient & Electronic Raga",
            "date": "Sun, Dec 06",
            "time": "9:00 PM",
            "date_time_iso": "2026-12-06T21:00:00",
            "venue_id": "venue-04",
            "venue_name": "Acoustic Cellar at Old Mill",
            "neighborhood": "Cultural Corridor",
            "city": "Bengaluru",
            "total_seats": 100,
            "available_seats": 40,
            "price_label": "₹750",
            "seat_status": "available",
            "image_url": "/images/events/evt-06-midnight-raga.svg",
            "description": meta_m1 + "A meditative 90-minute sonic journey bridging bowed sarangi melodies with warm analog synthesizers.",
            "cause_id": "cause-01",
            "cause_name": "Instruments for Riverbank Classrooms",
            "cause_percentage": Decimal("70.00"),
            "featured": False,
            "event_model": "model_1_commercial",
            "ticketing_type": "paid_pass",
        },
        {
            "id": "evt-07",
            "title": "Sunday Courtyard Jam: Open Acoustic Cypher",
            "performer_id": "perf-kabir",
            "performer_name": "Kabir Sen & The Urban Bards",
            "performer_handle": "@kabir.poet",
            "art_form": "Music",
            "sub_genre": "Acoustic & Open Cypher",
            "date": "Sun, Dec 07",
            "time": "5:00 PM",
            "date_time_iso": "2026-12-07T17:00:00",
            "venue_id": "venue-03",
            "venue_name": "The Sunken Garden Pavilion",
            "neighborhood": "Civic Esplanade",
            "city": "New Delhi",
            "total_seats": 250,
            "available_seats": 250,
            "price_label": "Free entry / Open-air RSVP",
            "seat_status": "available",
            "image_url": "/images/events/evt-07-acoustic-cypher.svg",
            "description": "Open-air community acoustic cypher and emerging talent showcase in the sunken lawn. Free RSVP capacity reservation.",
            "cause_id": None,
            "cause_name": None,
            "cause_percentage": Decimal("0.00"),
            "featured": False,
            "event_model": "model_2_open_talent",
            "ticketing_type": "free_rsvp",
        },
        {
            "id": "evt-08",
            "title": "Sitar for Schools: Charity Matinee",
            "performer_id": "perf-mehta",
            "performer_name": "Aarav Mehta & Clara Dubois",
            "performer_handle": "@mehta.dubois",
            "art_form": "Music",
            "sub_genre": "Classical Matinee",
            "date": "Sat, Dec 12",
            "time": "4:00 PM",
            "date_time_iso": "2026-12-12T16:00:00",
            "venue_id": "venue-01",
            "venue_name": "The Vault Amphitheater",
            "neighborhood": "South Waterfront",
            "city": "Kolkata",
            "total_seats": 30,
            "available_seats": 30,
            "price_label": "Free admission · Voluntary cause donations",
            "seat_status": "available",
            "image_url": "/images/events/evt-08-sitar-schools.svg",
            "description": meta_m3 + "Free community matinee with reserved seating; 100% of optional voluntary donations fund student instruments.",
            "cause_id": "cause-01",
            "cause_name": "Instruments for Riverbank Classrooms",
            "cause_percentage": Decimal("100.00"),
            "featured": False,
            "event_model": "model_3_cause_driven",
            "ticketing_type": "free_rsvp",
        },
        {
            "id": "evt-val-01",
            "title": "[Synthetic Validation Scenario] Unconfigured Model 1 Showcase",
            "performer_id": "perf-zoya",
            "performer_name": "Zoya & The Nocturne Collective",
            "performer_handle": "@zoyamakesmusic",
            "art_form": "Music",
            "sub_genre": "Validation Demo",
            "date": "Mon, Dec 14",
            "time": "8:00 PM",
            "date_time_iso": "2026-12-14T20:00:00",
            "venue_id": "venue-04",
            "venue_name": "Acoustic Cellar at Old Mill",
            "neighborhood": "Fort Heritage Quarter",
            "city": "Bengaluru",
            "total_seats": 55,
            "available_seats": 55,
            "price_label": "₹500",
            "seat_status": "available",
            "image_url": "/images/events/evt-val-01-showcase.svg",
            "description": meta_val + "Deliberately incomplete Model 1 validation scenario (missing 70/15/15 split and layout) to demonstrate booking/payment blocking.",
            "cause_id": "cause-01",
            "cause_name": "Instruments for Riverbank Classrooms",
            "cause_percentage": Decimal("50.00"),
            "featured": False,
            "event_model": "model_1_commercial",
            "ticketing_type": "paid_pass",
        },
    ]

    for ev in events:
        await session.execute(
            text(
                """
                INSERT INTO events (
                    id, title, performer_id, performer_name, performer_handle,
                    art_form, sub_genre, date, time, date_time_iso,
                    venue_id, venue_name, neighborhood, city, is_indoor,
                    total_seats, available_seats, price_label, seat_status,
                    image_url, description, cause_id, cause_name, cause_percentage,
                    featured, is_demonstration, organiser_id, status,
                    event_model, ticketing_type
                )
                VALUES (
                    :id, :title, :performer_id, :performer_name, :performer_handle,
                    :art_form, :sub_genre, :date, :time, :date_time_iso,
                    :venue_id, :venue_name, :neighborhood, :city, true,
                    :total_seats, :available_seats, :price_label, :seat_status,
                    :image_url, :description, :cause_id, :cause_name, :cause_percentage,
                    :featured, true, :organiser_id, 'scheduled',
                    :event_model, :ticketing_type
                )
                ON CONFLICT (id) DO UPDATE SET
                    event_model = EXCLUDED.event_model,
                    ticketing_type = EXCLUDED.ticketing_type,
                    cause_id = EXCLUDED.cause_id,
                    cause_name = EXCLUDED.cause_name,
                    cause_percentage = EXCLUDED.cause_percentage,
                    price_label = EXCLUDED.price_label,
                    description = EXCLUDED.description,
                    venue_id = EXCLUDED.venue_id,
                    image_url = CASE
                        WHEN events.image_url IS NULL
                          OR events.image_url = ''
                          OR events.image_url LIKE 'https://images.unsplash.com/%'
                        THEN EXCLUDED.image_url
                        ELSE events.image_url
                    END,
                    organiser_id = COALESCE(events.organiser_id, EXCLUDED.organiser_id)
                """
            ),
            {**ev, "organiser_id": organiser.id if organiser else None},
        )

    # 5. Published VenueView layouts (100-164+ seats for demo auditoriums)
    vv_service = VenueViewService(session)

    async def _populate_curved_rows(
        *,
        layout_id: str,
        section_id: str,
        section_code: str,
        row_specs: List[Tuple[str, int, int, float, float, float, float]],
        # (row_label, row_order, seat_count, z_center_m, elevation_m, seat_spacing_m, aisle_gap_m)
        stage_z_m: float,
        curve_strength: float = 0.025,
        x_offset_m: float = 0.0,
        fixed_yaw_deg: Optional[float] = None,
        ada_first_row_ends: bool = False,
        restricted_last_row_ends: bool = False,
    ) -> List[Any]:
        all_seats: List[Any] = []
        for r_idx, (r_label, r_order, seat_count, z_c, elev_m, spacing_m, aisle_gap_m) in enumerate(row_specs):
            row_obj = await vv_service.repo.add_row(
                layout_version_id=layout_id,
                section_id=section_id,
                row_label=r_label,
                row_order=r_order,
                elevation_m=elev_m,
            )
            half = seat_count // 2
            for idx in range(seat_count):
                seat_num = idx + 1
                seat_label = str(seat_num)
                seat_code = f"{section_code}-{r_label}-{seat_label}"
                if aisle_gap_m > 0:
                    # Split evenly left/right around a clear center aisle
                    if idx < half:
                        sx = x_offset_m - (aisle_gap_m / 2.0) - (half - 1 - idx) * spacing_m - spacing_m * 0.5
                    else:
                        sx = x_offset_m + (aisle_gap_m / 2.0) + (idx - half) * spacing_m + spacing_m * 0.5
                else:
                    sx = x_offset_m + (idx - (seat_count - 1) / 2.0) * spacing_m

                # Gentle auditorium curvature: outer seats curve slightly forward toward stage (-Z)
                sz = z_c - curve_strength * ((sx - x_offset_m) ** 2)
                if fixed_yaw_deg is not None:
                    yaw_deg = fixed_yaw_deg
                else:
                    dx_stage = 0.0 - sx
                    dz_stage = stage_z_m - sz
                    yaw_deg = round(math.degrees(math.atan2(-dx_stage, -dz_stage)), 2)

                is_ada = ada_first_row_ends and r_idx == 0 and (idx == 0 or idx == seat_count - 1)
                is_restr = (
                    restricted_last_row_ends
                    and r_idx == len(row_specs) - 1
                    and (idx == 0 or idx == seat_count - 1)
                )
                seat = await vv_service.repo.add_seat(
                    layout_version_id=layout_id,
                    section_id=section_id,
                    row_id=row_obj.id,
                    seat_label=seat_label,
                    seat_code=seat_code,
                    x_m=round(sx, 4),
                    y_m=round(elev_m, 4),
                    z_m=round(sz, 4),
                    yaw_deg=yaw_deg,
                    is_accessible=is_ada,
                    restricted_view=is_restr,
                    obstruction_note="Side column partial sightline" if is_restr else None,
                )
                all_seats.append(seat)
        return all_seats

    async def _create_auditorium_layout_for_venue(
        *,
        venue_id: str,
        layout_name: str,
        admission_mode: str,
        bounds_json: Dict[str, float],
        stage_z_m: float,
        stage_dims: Dict[str, float],
        include_balcony: bool,
        include_side_wings: bool,
        include_ga_lawn: bool,
        section_prices: Dict[str, Decimal],
    ) -> Optional[Any]:
        if actor is None:
            return None
        draft = await vv_service.create_layout_draft(
            venue_id=venue_id,
            current_user=actor,
            name=layout_name,
            admission_mode=admission_mode,
            calibration_status="architectural_plan",
            bounds_json=bounds_json,
        )
        lvl_main = await vv_service.add_level(
            layout_id=draft.id,
            current_user=actor,
            name="Main Orchestra & Tiers",
            level_index=0,
            elevation_m=0.0,
        )
        lvl_balc = None
        if include_balcony:
            lvl_balc = await vv_service.add_level(
                layout_id=draft.id,
                current_user=actor,
                name="Upper Balcony",
                level_index=1,
                elevation_m=3.6,
            )

        await vv_service.add_spatial_feature(
            layout_id=draft.id,
            current_user=actor,
            feature_type="stage",
            name="Main Performance Stage",
            x_m=0.0,
            y_m=0.0,
            z_m=stage_z_m,
            level_id=lvl_main.id,
            dimensions_json=stage_dims,
        )
        await vv_service.add_spatial_feature(
            layout_id=draft.id,
            current_user=actor,
            feature_type="entrance",
            name="South Main Entrance",
            x_m=-12.0,
            y_m=0.0,
            z_m=bounds_json["depth_m"] * 0.42,
            level_id=lvl_main.id,
            dimensions_json={"width_m": 3.2, "depth_m": 1.6, "height_m": 2.6},
        )
        await vv_service.add_spatial_feature(
            layout_id=draft.id,
            current_user=actor,
            feature_type="exit",
            name="East Exit",
            x_m=12.0,
            y_m=0.0,
            z_m=bounds_json["depth_m"] * 0.42,
            level_id=lvl_main.id,
            dimensions_json={"width_m": 3.2, "depth_m": 1.6, "height_m": 2.6},
        )
        await vv_service.add_spatial_feature(
            layout_id=draft.id,
            current_user=actor,
            feature_type="accessible_facility",
            name="Accessible Ramp",
            x_m=-10.5,
            y_m=0.0,
            z_m=-2.0,
            level_id=lvl_main.id,
            dimensions_json={"width_m": 2.4, "depth_m": 2.4, "height_m": 1.0},
        )

        # 1. Orchestra / Front Section (56 seats: 4 rows x 14)
        orch_code = "ORCH" if include_balcony else "FRONT"
        orch_name = "Orchestra Reserved" if include_balcony else "Front Orchestra"
        sec_orch = await vv_service.add_section(
            layout_id=draft.id,
            current_user=actor,
            name=orch_name,
            code=orch_code,
            admission_type="reserved_seating",
            capacity=56,
            level_id=lvl_main.id,
            pricing_tier="gold",
            default_price=section_prices["orch"],
            is_accessible=True,
            position_json={"x": 0.0, "y": 0.0, "z": -4.4, "rotation_deg": 0},
            dimensions_json={"width_m": 15.0, "depth_m": 6.0, "height_m": 3.0},
            display_order=1,
        )
        await _populate_curved_rows(
            layout_id=draft.id,
            section_id=sec_orch.id,
            section_code=orch_code,
            row_specs=[
                ("A", 1, 14, -6.5, 0.0, 0.88, 1.8),
                ("B", 2, 14, -5.1, 0.14, 0.88, 1.8),
                ("C", 3, 14, -3.7, 0.28, 0.88, 1.8),
                ("D", 4, 14, -2.3, 0.42, 0.88, 1.8),
            ],
            stage_z_m=stage_z_m,
            curve_strength=0.024,
            ada_first_row_ends=True,
            restricted_last_row_ends=True,
        )

        # 2. Central Tiered Section (48 seats: 4 rows x 12)
        sec_cent = await vv_service.add_section(
            layout_id=draft.id,
            current_user=actor,
            name="Central Tiered",
            code="CENT",
            admission_type="reserved_seating",
            capacity=48,
            level_id=lvl_main.id,
            pricing_tier="silver",
            default_price=section_prices["cent"],
            is_accessible=False,
            position_json={"x": 0.0, "y": 0.85, "z": 2.3, "rotation_deg": 0},
            dimensions_json={"width_m": 14.0, "depth_m": 6.0, "height_m": 3.0},
            display_order=2,
        )
        await _populate_curved_rows(
            layout_id=draft.id,
            section_id=sec_cent.id,
            section_code="CENT",
            row_specs=[
                ("E", 5, 12, 0.2, 0.85, 0.92, 1.8),
                ("F", 6, 12, 1.6, 1.05, 0.92, 1.8),
                ("G", 7, 12, 3.0, 1.25, 0.92, 1.8),
                ("H", 8, 12, 4.4, 1.45, 0.92, 1.8),
            ],
            stage_z_m=stage_z_m,
            curve_strength=0.02,
        )

        # 3. Optional Side Wings (24 seats: 12 Left + 12 Right)
        if include_side_wings:
            sec_side_l = await vv_service.add_section(
                layout_id=draft.id,
                current_user=actor,
                name="Left Wing",
                code="SIDE-L",
                admission_type="reserved_seating",
                capacity=12,
                level_id=lvl_main.id,
                pricing_tier="silver",
                default_price=section_prices.get("side", section_prices["cent"]),
                is_accessible=False,
                position_json={"x": -10.5, "y": 0.45, "z": -2.0, "rotation_deg": -20},
                dimensions_json={"width_m": 4.8, "depth_m": 4.8, "height_m": 3.0},
                display_order=3,
            )
            await _populate_curved_rows(
                layout_id=draft.id,
                section_id=sec_side_l.id,
                section_code="SIDE-L",
                row_specs=[
                    ("S1", 1, 4, -4.0, 0.4, 0.9, 0.0),
                    ("S2", 2, 4, -2.2, 0.65, 0.9, 0.0),
                    ("S3", 3, 4, -0.4, 0.9, 0.9, 0.0),
                ],
                stage_z_m=stage_z_m,
                curve_strength=0.0,
                x_offset_m=-10.5,
            )

            sec_side_r = await vv_service.add_section(
                layout_id=draft.id,
                current_user=actor,
                name="Right Wing",
                code="SIDE-R",
                admission_type="reserved_seating",
                capacity=12,
                level_id=lvl_main.id,
                pricing_tier="silver",
                default_price=section_prices.get("side", section_prices["cent"]),
                is_accessible=False,
                position_json={"x": 10.5, "y": 0.45, "z": -2.0, "rotation_deg": 20},
                dimensions_json={"width_m": 4.8, "depth_m": 4.8, "height_m": 3.0},
                display_order=4,
            )
            await _populate_curved_rows(
                layout_id=draft.id,
                section_id=sec_side_r.id,
                section_code="SIDE-R",
                row_specs=[
                    ("S1", 1, 4, -4.0, 0.4, 0.9, 0.0),
                    ("S2", 2, 4, -2.2, 0.65, 0.9, 0.0),
                    ("S3", 3, 4, -0.4, 0.9, 0.9, 0.0),
                ],
                stage_z_m=stage_z_m,
                curve_strength=0.0,
                x_offset_m=10.5,
            )

        # 4. Rear / Balcony Section (36 seats for balcony, or 24 rear seats)
        if include_balcony and lvl_balc is not None:
            sec_balc = await vv_service.add_section(
                layout_id=draft.id,
                current_user=actor,
                name="Upper Balcony",
                code="BALC",
                admission_type="reserved_seating",
                capacity=36,
                level_id=lvl_balc.id,
                pricing_tier="bronze",
                default_price=section_prices.get("rear", section_prices["cent"]),
                is_accessible=False,
                position_json={"x": 0.0, "y": 3.7, "z": 9.4, "rotation_deg": 0},
                dimensions_json={"width_m": 15.0, "depth_m": 5.5, "height_m": 3.0},
                display_order=5,
            )
            await _populate_curved_rows(
                layout_id=draft.id,
                section_id=sec_balc.id,
                section_code="BALC",
                row_specs=[
                    ("J", 9, 12, 7.8, 3.75, 0.94, 1.8),
                    ("K", 10, 12, 9.2, 4.02, 0.94, 1.8),
                    ("L", 11, 12, 10.6, 4.29, 0.94, 1.8),
                ],
                stage_z_m=stage_z_m,
                curve_strength=0.018,
            )
        else:
            sec_rear = await vv_service.add_section(
                layout_id=draft.id,
                current_user=actor,
                name="Rear Terrace",
                code="REAR",
                admission_type="reserved_seating",
                capacity=24,
                level_id=lvl_main.id,
                pricing_tier="bronze",
                default_price=section_prices.get("rear", section_prices["cent"]),
                is_accessible=False,
                position_json={"x": 0.0, "y": 1.8, "z": 7.6, "rotation_deg": 0},
                dimensions_json={"width_m": 14.0, "depth_m": 4.2, "height_m": 3.0},
                display_order=5,
            )
            await _populate_curved_rows(
                layout_id=draft.id,
                section_id=sec_rear.id,
                section_code="REAR",
                row_specs=[
                    ("J", 9, 12, 6.8, 1.8, 0.92, 1.8),
                    ("K", 10, 12, 8.2, 2.05, 0.92, 1.8),
                ],
                stage_z_m=stage_z_m,
                curve_strength=0.018,
            )

        # 5. Optional Rear GA Standing Zone (for hybrid venues like venue-01)
        if include_ga_lawn:
            sec_ga = await vv_service.add_section(
                layout_id=draft.id,
                current_user=actor,
                name="Lawn Standing GA",
                code="GA-LAWN",
                admission_type="general_admission",
                capacity=40,
                level_id=lvl_main.id,
                pricing_tier="silver",
                default_price=section_prices.get("ga", section_prices["cent"]),
                position_json={"x": 0.0, "y": 0.0, "z": 14.5, "rotation_deg": 0},
                dimensions_json={"width_m": 16.0, "depth_m": 4.5, "height_m": 3.0},
                display_order=6,
            )
            await vv_service.add_zone(
                layout_id=draft.id,
                section_id=sec_ga.id,
                current_user=actor,
                name="Rear Promenade GA",
                zone_type="standing",
                capacity=40,
                area_sqm=72.0,
                position_json={"x": 0.0, "y": 0.0, "z": 14.5, "rotation_deg": 0},
                dimensions_json={"width_m": 16.0, "depth_m": 4.5},
            )

        return await vv_service.publish_layout(layout_id=draft.id, current_user=actor)

    async def _upgrade_event_to_layout_if_needed(
        *,
        venue_id: str,
        layout_name: str,
        admission_mode: str,
        bounds_json: Dict[str, float],
        stage_z_m: float,
        stage_dims: Dict[str, float],
        include_balcony: bool,
        include_side_wings: bool,
        include_ga_lawn: bool,
        section_prices: Dict[str, Decimal],
        event_ids: List[str],
    ) -> Optional[Any]:
        if actor is None or org_actor is None:
            return None
        pub = await vv_service.repo.get_latest_published_layout(venue_id)
        if pub is not None:
            existing_seats = await vv_service.repo.list_seats(pub.id)
            if len(existing_seats) < 100:
                pub = await _create_auditorium_layout_for_venue(
                    venue_id=venue_id,
                    layout_name=layout_name,
                    admission_mode=admission_mode,
                    bounds_json=bounds_json,
                    stage_z_m=stage_z_m,
                    stage_dims=stage_dims,
                    include_balcony=include_balcony,
                    include_side_wings=include_side_wings,
                    include_ga_lawn=include_ga_lawn,
                    section_prices=section_prices,
                )
        else:
            pub = await _create_auditorium_layout_for_venue(
                venue_id=venue_id,
                layout_name=layout_name,
                admission_mode=admission_mode,
                bounds_json=bounds_json,
                stage_z_m=stage_z_m,
                stage_dims=stage_dims,
                include_balcony=include_balcony,
                include_side_wings=include_side_wings,
                include_ga_lawn=include_ga_lawn,
                section_prices=section_prices,
            )

        if pub is None:
            return None

        new_seats = await vv_service.repo.list_seats(pub.id)
        new_seat_by_code = {s.seat_code: s for s in new_seats}

        for eid in event_ids:
            ev_row = (
                await session.execute(
                    text("SELECT venue_layout_version_id FROM events WHERE id = :eid"),
                    {"eid": eid},
                )
            ).mappings().first()
            if not ev_row:
                continue
            cur_lid = ev_row["venue_layout_version_id"]
            if cur_lid == pub.id:
                continue

            # Preserve existing reserved/held seat codes when upgrading a small demo layout
            preserved_statuses: Dict[str, Tuple[str, Optional[str], Optional[str]]] = {}
            if cur_lid:
                old_inv_rows = (
                    await session.execute(
                        text(
                            """
                            SELECT vs.seat_code, esi.status, esi.booking_id, esi.hold_id
                            FROM event_seat_inventory esi
                            JOIN venue_seats vs ON vs.id = esi.seat_id
                            WHERE esi.event_id = :eid AND esi.status IN ('reserved', 'held')
                            """
                        ),
                        {"eid": eid},
                    )
                ).mappings().all()
                for r in old_inv_rows:
                    preserved_statuses[r["seat_code"]] = (r["status"], r["booking_id"], r["hold_id"])

                await session.execute(
                    text("DELETE FROM event_seat_inventory WHERE event_id = :eid"),
                    {"eid": eid},
                )
                await session.execute(
                    text("DELETE FROM event_inventory_sections WHERE event_id = :eid"),
                    {"eid": eid},
                )

            await vv_service.associate_layout_and_initialize_inventory(
                event_id=eid,
                layout_id=pub.id,
                current_user=org_actor,
            )

            # Re-apply preserved reserved/held states onto matching seat codes
            for scode, (st_status, b_id, h_id) in preserved_statuses.items():
                target_seat = new_seat_by_code.get(scode)
                if target_seat is None:
                    continue
                await session.execute(
                    text(
                        """
                        UPDATE event_seat_inventory
                        SET status = :st, booking_id = :bid, hold_id = :hid, updated_at = NOW()
                        WHERE event_id = :eid AND seat_id = :sid
                        """
                    ),
                    {"st": st_status, "bid": b_id, "hid": h_id, "eid": eid, "sid": target_seat.id},
                )
                if st_status == "reserved":
                    await session.execute(
                        text(
                            """
                            UPDATE event_inventory_sections
                            SET available_capacity = GREATEST(0, available_capacity - 1),
                                reserved_capacity = reserved_capacity + 1,
                                updated_at = NOW()
                            WHERE event_id = :eid AND section_id = :sec_id
                            """
                        ),
                        {"eid": eid, "sec_id": target_seat.section_id},
                    )
                elif st_status == "held":
                    await session.execute(
                        text(
                            """
                            UPDATE event_inventory_sections
                            SET available_capacity = GREATEST(0, available_capacity - 1),
                                held_capacity = held_capacity + 1,
                                updated_at = NOW()
                            WHERE event_id = :eid AND section_id = :sec_id
                            """
                        ),
                        {"eid": eid, "sec_id": target_seat.section_id},
                    )
        return pub

    existing_pub = await _upgrade_event_to_layout_if_needed(
        venue_id="venue-01",
        layout_name="The Vault Amphitheater — Grand Concert Hall",
        admission_mode="hybrid",
        bounds_json={"width_m": 36.0, "depth_m": 42.0, "height_m": 14.0},
        stage_z_m=-13.0,
        stage_dims={"width_m": 16.0, "depth_m": 7.0, "height_m": 1.1},
        include_balcony=True,
        include_side_wings=True,
        include_ga_lawn=True,
        section_prices={
            "orch": Decimal("450.00"),
            "cent": Decimal("350.00"),
            "side": Decimal("300.00"),
            "rear": Decimal("250.00"),
            "ga": Decimal("200.00"),
        },
        event_ids=["evt-01", "evt-08"],
    )

    await _upgrade_event_to_layout_if_needed(
        venue_id="venue-02",
        layout_name="Heritage Mill Loft — Studio Auditorium",
        admission_mode="reserved_seating",
        bounds_json={"width_m": 32.0, "depth_m": 34.0, "height_m": 12.0},
        stage_z_m=-12.5,
        stage_dims={"width_m": 14.0, "depth_m": 6.0, "height_m": 1.0},
        include_balcony=False,
        include_side_wings=False,
        include_ga_lawn=False,
        section_prices={
            "orch": Decimal("600.00"),
            "cent": Decimal("500.00"),
            "rear": Decimal("400.00"),
        },
        event_ids=["evt-02", "evt-03"],
    )

    await _upgrade_event_to_layout_if_needed(
        venue_id="venue-04",
        layout_name="Acoustic Cellar — Intimate Amphitheater",
        admission_mode="reserved_seating",
        bounds_json={"width_m": 32.0, "depth_m": 34.0, "height_m": 12.0},
        stage_z_m=-12.5,
        stage_dims={"width_m": 13.0, "depth_m": 5.5, "height_m": 1.0},
        include_balcony=False,
        include_side_wings=False,
        include_ga_lawn=False,
        section_prices={
            "orch": Decimal("750.00"),
            "cent": Decimal("600.00"),
            "rear": Decimal("500.00"),
        },
        event_ids=["evt-04", "evt-06"],
    )

    # 6. Published VenueView layout for venue-03 (open-air GA)
    if actor is not None and org_actor is not None:
        pub3 = await vv_service.repo.get_latest_published_layout("venue-03")
        if pub3 is None:
            d3 = await vv_service.create_layout_draft(
                venue_id="venue-03",
                current_user=actor,
                name="Sunken Garden Pavilion — Open-Air Lawn",
                admission_mode="general_admission",
                bounds_json={"width_m": 28.0, "depth_m": 30.0, "height_m": 10.0},
            )
            lvl3 = await vv_service.add_level(
                layout_id=d3.id,
                current_user=actor,
                name="Main Level",
                level_index=0,
                elevation_m=0.0,
            )
            await vv_service.add_spatial_feature(
                layout_id=d3.id,
                current_user=actor,
                feature_type="stage",
                name="Performance Stage",
                x_m=0.0,
                y_m=0.0,
                z_m=-7.0,
                level_id=lvl3.id,
                dimensions_json={"width_m": 12.0, "depth_m": 5.0, "height_m": 1.0},
            )
            sec3 = await vv_service.add_section(
                layout_id=d3.id,
                current_user=actor,
                name="Open-Air Terraced Lawn",
                code="LAWN-GA",
                admission_type="general_admission",
                capacity=250,
                level_id=lvl3.id,
                pricing_tier="standard",
                default_price=Decimal("0.00"),
                is_accessible=True,
                position_json={"x": 0.0, "y": 0.0, "z": 2.0, "rotation_deg": 0},
                dimensions_json={"width_m": 14.0, "depth_m": 8.0, "height_m": 3.0},
                display_order=1,
            )
            await vv_service.add_zone(
                layout_id=d3.id,
                section_id=sec3.id,
                current_user=actor,
                name="Open-Air Terraced Lawn Zone",
                zone_type="standing",
                capacity=250,
                area_sqm=120.0,
                position_json={"x": 0.0, "y": 0.0, "z": 2.5, "rotation_deg": 0},
                dimensions_json={"width_m": 14.0, "depth_m": 8.0},
            )
            pub3 = await vv_service.publish_layout(layout_id=d3.id, current_user=actor)

        if pub3 is not None:
            for eid in ["evt-05", "evt-07"]:
                row = (
                    await session.execute(
                        text("SELECT venue_layout_version_id FROM events WHERE id = :eid"),
                        {"eid": eid},
                    )
                ).mappings().first()
                if row and not row["venue_layout_version_id"]:
                    await vv_service.associate_layout_and_initialize_inventory(
                        event_id=eid,
                        layout_id=pub3.id,
                        current_user=org_actor,
                    )

    large_events: List[Dict[str, Any]] = []
    if os.getenv("STAGE_SEED_LARGE_CAPACITY_EVENTS", "").strip().lower() == "true":
        large_events = await seed_large_capacity_venueview_events(
            session,
            vv_service=vv_service,
            org_actor=org_actor,
            provider_actor=actor,
        )

    return {
        "seeded": True,
        "published_layout_id": existing_pub.id if existing_pub else None,
        "large_capacity_events": large_events,
    }
