"""Idempotent PostgreSQL synthetic dataset & VenueView layout seeder/repair (Task 23A).

Never truncates, drops, or overwrites user-created records. Uses ON CONFLICT /
existence checks so it is safe to run repeatedly against ``stage_v3_mig_test``.
"""
from __future__ import annotations

import json
import logging
import os
from decimal import Decimal
from typing import Any, Dict

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.users import UserRepository
from app.services.pg_venueview_service import VenueViewService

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
            "image_url": "https://images.unsplash.com/photo-1511192336575-5a79af67a629?w=900&auto=format&fit=crop&q=85",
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
            "image_url": "https://images.unsplash.com/photo-1508700115892-45ecd05ae2ad?w=900&auto=format&fit=crop&q=85",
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
            "image_url": "https://images.unsplash.com/photo-1507676184212-d03ab07a01bf?w=900&auto=format&fit=crop&q=85",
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
            "image_url": "https://images.unsplash.com/photo-1475721027785-f74eccf877e2?w=900&auto=format&fit=crop&q=85",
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
            "image_url": "https://images.unsplash.com/photo-1533105079780-92b9be482077?w=900&auto=format&fit=crop&q=85",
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
            "image_url": "https://images.unsplash.com/photo-1516450360452-9312f5e86fc7?w=900&auto=format&fit=crop&q=85",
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
            "image_url": "https://images.unsplash.com/photo-1540039155733-5bb30b53aa14?w=900&auto=format&fit=crop&q=85",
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
            "image_url": "https://images.unsplash.com/photo-1511192336575-5a79af67a629?w=900&auto=format&fit=crop&q=85",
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
            "image_url": "https://images.unsplash.com/photo-1516450360452-9312f5e86fc7?w=900&auto=format&fit=crop&q=85",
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
                    organiser_id = COALESCE(events.organiser_id, EXCLUDED.organiser_id)
                """
            ),
            {**ev, "organiser_id": organiser.id if organiser else None},
        )

    # 5. Published VenueView layout for venue-01 + inventory initialization on evt-01
    vv_service = VenueViewService(session)
    existing_pub = await vv_service.repo.get_latest_published_layout("venue-01")
    if existing_pub is None and actor is not None:
        draft = await vv_service.create_layout_draft(
            venue_id="venue-01",
            current_user=actor,
            name="The Vault Amphitheater — Standard Concert",
            admission_mode="hybrid",
            calibration_status="architectural_plan",
            bounds_json={"width_m": 32.0, "depth_m": 36.0, "height_m": 12.0},
        )
        lvl = await vv_service.add_level(
            layout_id=draft.id,
            current_user=actor,
            name="Main Amphitheater",
            level_index=0,
            elevation_m=0.0,
        )
        await vv_service.add_spatial_feature(
            layout_id=draft.id,
            current_user=actor,
            feature_type="stage",
            name="Main Stage",
            x_m=0.0,
            y_m=0.0,
            z_m=-7.5,
            level_id=lvl.id,
            dimensions_json={"width_m": 14.0, "depth_m": 6.0, "height_m": 1.0},
        )
        await vv_service.add_spatial_feature(
            layout_id=draft.id,
            current_user=actor,
            feature_type="entrance",
            name="South Entrance",
            x_m=-10.0,
            y_m=0.0,
            z_m=12.0,
            level_id=lvl.id,
            dimensions_json={"width_m": 3.0, "depth_m": 1.5, "height_m": 2.5},
        )
        await vv_service.add_spatial_feature(
            layout_id=draft.id,
            current_user=actor,
            feature_type="exit",
            name="East Exit",
            x_m=10.0,
            y_m=0.0,
            z_m=12.0,
            level_id=lvl.id,
            dimensions_json={"width_m": 3.0, "depth_m": 1.5, "height_m": 2.5},
        )
        await vv_service.add_spatial_feature(
            layout_id=draft.id,
            current_user=actor,
            feature_type="accessible_facility",
            name="Accessible Ramp",
            x_m=-8.5,
            y_m=0.0,
            z_m=2.0,
            level_id=lvl.id,
            dimensions_json={"width_m": 2.5, "depth_m": 2.5, "height_m": 1.0},
        )

        sec_orch = await vv_service.add_section(
            layout_id=draft.id,
            current_user=actor,
            name="Orchestra Reserved",
            code="ORCH",
            admission_type="reserved_seating",
            capacity=10,
            level_id=lvl.id,
            pricing_tier="gold",
            default_price=Decimal("450.00"),
            is_accessible=True,
            position_json={"x": 0.0, "y": 0.0, "z": 2.0, "rotation_deg": 0},
            dimensions_json={"width_m": 12.0, "depth_m": 7.0, "height_m": 3.0},
            display_order=1,
        )
        await vv_service.generate_seating_row_and_seats(
            layout_id=draft.id,
            current_user=actor,
            section_id=sec_orch.id,
            row_label="A",
            row_order=1,
            seat_count=5,
            starting_seat_number=1,
            seat_spacing_m=1.2,
            origin_x_m=0.0,
            origin_z_m=0.5,
            is_accessible=True,
        )
        row_b_res = await vv_service.generate_seating_row_and_seats(
            layout_id=draft.id,
            current_user=actor,
            section_id=sec_orch.id,
            row_label="B",
            row_order=2,
            seat_count=5,
            starting_seat_number=1,
            seat_spacing_m=1.2,
            origin_x_m=0.0,
            origin_z_m=2.5,
            is_accessible=False,
        )
        # Mark seat B-5 as restricted view for realistic availability testing
        last_seat = row_b_res["seats"][-1]
        await vv_service.update_seat(
            layout_id=draft.id,
            seat_id=last_seat.id,
            current_user=actor,
            restricted_view=True,
            obstruction_note="Side pillar partial obstruction",
        )

        sec_ga = await vv_service.add_section(
            layout_id=draft.id,
            current_user=actor,
            name="Lawn Standing GA",
            code="GA-LAWN",
            admission_type="general_admission",
            capacity=20,
            level_id=lvl.id,
            pricing_tier="silver",
            default_price=Decimal("450.00"),
            position_json={"x": 0.0, "y": 0.0, "z": 9.0, "rotation_deg": 0},
            dimensions_json={"width_m": 14.0, "depth_m": 5.0, "height_m": 3.0},
            display_order=2,
        )
        await vv_service.add_zone(
            layout_id=draft.id,
            section_id=sec_ga.id,
            current_user=actor,
            name="Lawn Standing Zone",
            zone_type="standing",
            capacity=20,
            area_sqm=25.0,
            position_json={"x": 0.0, "y": 0.0, "z": 9.0, "rotation_deg": 0},
            dimensions_json={"width_m": 14.0, "depth_m": 5.0},
        )

        existing_pub = await vv_service.publish_layout(layout_id=draft.id, current_user=actor)

    if existing_pub is not None and org_actor is not None:
        ev1_row = (
            await session.execute(
                text("SELECT venue_layout_version_id FROM events WHERE id = 'evt-01'")
            )
        ).mappings().first()
        if ev1_row and not ev1_row["venue_layout_version_id"]:
            await vv_service.associate_layout_and_initialize_inventory(
                event_id="evt-01",
                layout_id=existing_pub.id,
                current_user=org_actor,
            )
        ev8_row = (
            await session.execute(
                text("SELECT venue_layout_version_id FROM events WHERE id = 'evt-08'")
            )
        ).mappings().first()
        if ev8_row and not ev8_row["venue_layout_version_id"]:
            await vv_service.associate_layout_and_initialize_inventory(
                event_id="evt-08",
                layout_id=existing_pub.id,
                current_user=org_actor,
            )

    # 6. Published VenueView layouts for venue-02 (reserved), venue-03 (open-air GA), venue-04 (reserved)
    async def _ensure_venue_layout(
        *,
        venue_id: str,
        layout_name: str,
        admission_mode: str,
        section_name: str,
        section_code: str,
        capacity: int,
        price: Decimal,
        event_ids: list[str],
    ) -> None:
        if actor is None or org_actor is None:
            return
        pub = await vv_service.repo.get_latest_published_layout(venue_id)
        if pub is None:
            d = await vv_service.create_layout_draft(
                venue_id=venue_id,
                current_user=actor,
                name=layout_name,
                admission_mode=admission_mode,
                bounds_json={"width_m": 28.0, "depth_m": 30.0, "height_m": 10.0},
            )
            lvl = await vv_service.add_level(
                layout_id=d.id,
                current_user=actor,
                name="Main Level",
                level_index=0,
                elevation_m=0.0,
            )
            await vv_service.add_spatial_feature(
                layout_id=d.id,
                current_user=actor,
                feature_type="stage",
                name="Performance Stage",
                x_m=0.0,
                y_m=0.0,
                z_m=-7.0,
                level_id=lvl.id,
                dimensions_json={"width_m": 12.0, "depth_m": 5.0, "height_m": 1.0},
            )
            sec = await vv_service.add_section(
                layout_id=d.id,
                current_user=actor,
                name=section_name,
                code=section_code,
                admission_type=admission_mode,
                capacity=capacity,
                level_id=lvl.id,
                pricing_tier="standard",
                default_price=price,
                is_accessible=True,
                position_json={"x": 0.0, "y": 0.0, "z": 2.0, "rotation_deg": 0},
                dimensions_json={"width_m": 14.0, "depth_m": 8.0, "height_m": 3.0},
                display_order=1,
            )
            if admission_mode == "reserved_seating":
                await vv_service.generate_seating_row_and_seats(
                    layout_id=d.id,
                    current_user=actor,
                    section_id=sec.id,
                    row_label="A",
                    row_order=1,
                    seat_count=min(capacity, 5),
                    starting_seat_number=1,
                    seat_spacing_m=1.2,
                    origin_x_m=0.0,
                    origin_z_m=0.5,
                    is_accessible=True,
                )
                if capacity > 5:
                    await vv_service.generate_seating_row_and_seats(
                        layout_id=d.id,
                        current_user=actor,
                        section_id=sec.id,
                        row_label="B",
                        row_order=2,
                        seat_count=min(capacity - 5, 5),
                        starting_seat_number=1,
                        seat_spacing_m=1.2,
                        origin_x_m=0.0,
                        origin_z_m=2.5,
                        is_accessible=False,
                    )
            else:
                await vv_service.add_zone(
                    layout_id=d.id,
                    section_id=sec.id,
                    current_user=actor,
                    name=f"{section_name} Zone",
                    zone_type="standing",
                    capacity=capacity,
                    area_sqm=120.0,
                    position_json={"x": 0.0, "y": 0.0, "z": 2.5, "rotation_deg": 0},
                    dimensions_json={"width_m": 14.0, "depth_m": 8.0},
                )
            pub = await vv_service.publish_layout(layout_id=d.id, current_user=actor)

        if pub is not None:
            for eid in event_ids:
                row = (
                    await session.execute(
                        text("SELECT venue_layout_version_id FROM events WHERE id = :eid"),
                        {"eid": eid},
                    )
                ).mappings().first()
                if row and not row["venue_layout_version_id"]:
                    await vv_service.associate_layout_and_initialize_inventory(
                        event_id=eid,
                        layout_id=pub.id,
                        current_user=org_actor,
                    )

    await _ensure_venue_layout(
        venue_id="venue-02",
        layout_name="Heritage Mill Loft — Studio Seating",
        admission_mode="reserved_seating",
        section_name="Main Loft Seating",
        section_code="MAIN",
        capacity=10,
        price=Decimal("600.00"),
        event_ids=["evt-02", "evt-03"],
    )
    await _ensure_venue_layout(
        venue_id="venue-03",
        layout_name="Sunken Garden Pavilion — Open-Air Lawn",
        admission_mode="general_admission",
        section_name="Open-Air Terraced Lawn",
        section_code="LAWN-GA",
        capacity=250,
        price=Decimal("0.00"),
        event_ids=["evt-05", "evt-07"],
    )
    await _ensure_venue_layout(
        venue_id="venue-04",
        layout_name="Acoustic Cellar — Intimate Cabaret",
        admission_mode="reserved_seating",
        section_name="Cellar Seating",
        section_code="CELLAR",
        capacity=10,
        price=Decimal("750.00"),
        event_ids=["evt-04", "evt-06"],
    )

    return {"seeded": True, "published_layout_id": existing_pub.id if existing_pub else None}
