"""Seed synthetic-only demo data for the STAGE Office POC database."""
import asyncio
import os
import sys

import asyncpg

from app.services.pg_auth import hash_password


async def seed_office_demo() -> None:
    raw_url = (os.getenv("DATABASE_URL") or "").strip()
    if not raw_url:
        raise RuntimeError("DATABASE_URL must be set before seeding.")
    pg_url = raw_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    conn = await asyncpg.connect(pg_url)
    try:
        pw = hash_password("demo_pass_2026")
        users = [
            ("usr-demo-org", "ops-demo-org@stage.demo", "ops_demo_org", "[DEMO] Cause Organiser", "organiser"),
            ("usr-demo-p1", "ops-demo-p1@stage.demo", "ops_demo_p1", "[DEMO] Ananya Sen Ensemble", "performer"),
            ("usr-demo-p2", "ops-demo-p2@stage.demo", "ops_demo_p2", "[DEMO] Rohan Das Acoustic", "performer"),
            ("usr-demo-p3", "ops-demo-p3@stage.demo", "ops_demo_p3", "[DEMO] Kabir Folk Collective", "performer"),
        ]
        for uid, email, uname, name, role in users:
            await conn.execute(
                """
                INSERT INTO users (id, email, username, name, role, password_hash, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, NOW())
                ON CONFLICT (id) DO NOTHING
                """,
                uid,
                email,
                uname,
                name,
                role,
                pw,
            )

        profiles = [
            ("perf-demo-1", "usr-demo-p1", "[DEMO] Ananya Sen Ensemble", "@ananya-demo", "Classical Fusion", "Experienced Kolkata classical fusion ensemble."),
            ("perf-demo-2", "usr-demo-p2", "[DEMO] Rohan Das Acoustic", "@rohan-demo", "Acoustic", "Acoustic guitarist."),
            ("perf-demo-3", "usr-demo-p3", "[DEMO] Kabir Folk Collective", "@kabir-demo", "Folk", "Folk percussion and harmonium collective."),
        ]
        for pid, uid, name, handle, af, bio in profiles:
            await conn.execute(
                """
                INSERT INTO performer_profiles (id, user_id, name, handle, art_form, bio, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, NOW())
                ON CONFLICT (id) DO NOTHING
                """,
                pid,
                uid,
                name,
                handle,
                af,
                bio,
            )

        await conn.execute(
            """
            INSERT INTO stage_venues (
                id, name, city, neighborhood, address, venue_type,
                seated_capacity, standing_capacity, formatted_capacity,
                suitable_categories, amenities, availability_notice,
                host_policy, availability_status, host_name, host_role,
                image_url, is_published, created_at
            )
            VALUES (
                'venue-demo-kolkata', '[DEMO] Heritage Riverfront Amphitheatre', 'Kolkata', 'Prinsep Ghat',
                'Prinsep Ghat Strand Road, Kolkata', 'open_air_amphitheatre',
                200, 0, '200 Seated',
                '["Music", "Classical Fusion"]'::jsonb, '[]'::jsonb, 'Open for evening bookings',
                'Standard STAGE policy', 'open_slots', 'Demo Host', 'Stage Provider',
                '/images/events/evt-01.jpg', true, NOW()
            )
            ON CONFLICT (id) DO NOTHING
            """
        )

        await conn.execute(
            """
            INSERT INTO venue_layout_versions (
                id, venue_id, version_number, name, admission_mode, status,
                coordinate_system, unit, calibration_status,
                origin_json, transform_json, bounds_json, validated_capacity,
                created_at, updated_at
            )
            VALUES (
                'vlay-demo-kolkata', 'venue-demo-kolkata', 1, 'Main Amphitheatre Tier',
                'reserved_seating', 'PUBLISHED', 'cartesian_3d', 'meters', 'calibrated',
                '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, 200, NOW(), NOW()
            )
            ON CONFLICT (id) DO NOTHING
            """
        )

        await conn.execute(
            """
            INSERT INTO events (
                id, title, performer_id, performer_name, performer_handle, art_form, sub_genre,
                date, time, date_time_iso, venue_id, venue_name, neighborhood, city, is_indoor,
                total_seats, available_seats, price_label, seat_status, image_url, description,
                cause_id, cause_name, cause_percentage, featured, is_demonstration,
                organiser_id, status, event_model, ticketing_type, venue_layout_version_id, created_at
            )
            VALUES (
                'evt-ops-demo-01', '[DEMO] Monsoon Raga & Strings Showcase', NULL,
                'Lineup Pending Curation', '@demo-lineup', 'Music', 'Classical Fusion',
                '2026-12-28', '18:30', '2026-12-28T18:30:00+05:30',
                'venue-demo-kolkata', '[DEMO] Heritage Riverfront Amphitheatre', 'Prinsep Ghat', 'Kolkata', false,
                200, 200, 'INR 500 - 1200', 'available', '/images/events/evt-01.jpg',
                'Synthetic demonstration event for Office POC evaluation.',
                NULL, NULL, 0.00, true, true, 'usr-demo-org', 'scheduled',
                'model_1_commercial', 'paid_pass', 'vlay-demo-kolkata', NOW()
            )
            ON CONFLICT (id) DO NOTHING
            """
        )

        await conn.execute(
            """
            INSERT INTO events (
                id, title, performer_id, performer_name, performer_handle, art_form, sub_genre,
                date, time, date_time_iso, venue_id, venue_name, neighborhood, city, is_indoor,
                total_seats, available_seats, price_label, seat_status, image_url, description,
                cause_id, cause_name, cause_percentage, featured, is_demonstration,
                organiser_id, status, event_model, ticketing_type, venue_layout_version_id, created_at
            )
            VALUES (
                'evt-ops-demo-conflict', '[DEMO] Concurrent Evening Folk Set', 'perf-demo-3',
                '[DEMO] Kabir Folk Collective', '@kabir-folk', 'Music', 'Folk',
                '2026-12-28', '19:00', '2026-12-28T19:00:00+05:30',
                'venue-demo-kolkata', '[DEMO] Heritage Riverfront Amphitheatre', 'Prinsep Ghat', 'Kolkata', false,
                200, 200, 'Free', 'available', '/images/events/evt-01.jpg',
                'Synthetic conflict event.', NULL, NULL, 0.00, false, true, 'usr-demo-org',
                'scheduled', 'model_2_open_talent', 'free_rsvp', 'vlay-demo-kolkata', NOW()
            )
            ON CONFLICT (id) DO NOTHING
            """
        )

        apps = [
            ("app-demo-1", "evt-ops-demo-01", "usr-demo-p1", "[DEMO] Ananya Sen Ensemble", "Music", "Experienced classical-fusion ensemble ready with full acoustic rider and Kolkata soundcheck crew.", "https://example.demo/ananya-live", "2 condenser mics, 2 DI boxes, stage monitors", "submitted"),
            ("app-demo-2", "evt-ops-demo-01", "usr-demo-p2", "[DEMO] Rohan Das Acoustic", "Music", "Short setlist.", "https://example.demo/rohan-epk", "", "submitted"),
            ("app-demo-3", "evt-ops-demo-01", "usr-demo-p3", "[DEMO] Kabir Folk Collective", "Music", "Full folk collective with percussion and harmonium ready for evening concert.", "https://example.demo/kabir-live", "5 mics, percussion risers", "submitted"),
        ]
        for aid, eid, pid, pname, af, stmt, surl, treq, st in apps:
            await conn.execute(
                """
                INSERT INTO performer_talent_applications (
                    id, event_id, performer_id, performer_name, art_form,
                    statement, sample_work_url, technical_requirements, status, applied_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, NOW())
                ON CONFLICT (id) DO NOTHING
                """,
                aid,
                eid,
                pid,
                pname,
                af,
                stmt,
                surl,
                treq,
                st,
            )
        print("SYNTHETIC_OFFICE_SEED_OK")
    finally:
        await conn.close()


if __name__ == "__main__":
    try:
        asyncio.run(seed_office_demo())
    except Exception as exc:
        print(f"Seed failed: {exc}", file=sys.stderr)
        sys.exit(1)
