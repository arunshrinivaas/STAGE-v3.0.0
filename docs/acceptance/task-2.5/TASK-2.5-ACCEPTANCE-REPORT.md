# Task 2.5 — Backend Settings Reliability, API Health & Visual Evidence Review Report

## 1. Git State & Baseline Integrity
- **Branch:** `main`
- **HEAD Commit:** `611dbb8944bd009667827045584794ae47b648f8`
- **Root `q` Integrity:** Unchanged (`0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`).
- **Services State:** Existing restarted backend (`39927`) and frontend (`39141`) were NOT restarted or stopped; no persistent database mutations, bookings, seat holds, commits, or pushes occurred.

## 2. Authoritative Runtime Datastore Evidence (Read-Only)
Read-only PostgreSQL inspection (`BEGIN READ ONLY; ... ROLLBACK;`) established:
- **Runtime Database:** `stage_v3_mig_test` on `localhost:5432`
- **Schema & Search Path:** `current_schema() = public`, `search_path = "$user", public` (`66` tables present in `public`).
- **Alembic Version in Runtime DB:** `0016_journey_unknown_outcome` (7 revisions behind workspace migration head `0023_security_pairing_consent_and_approval_ttl`).
- **Why `stage_v3` and `stage_v3_test` lacked `events`:** Those two databases on `localhost:5432` are unmigrated/empty shells; the active runtime datastore holding the 15 published events and 66 STAGE tables is `stage_v3_mig_test`.
- **Remaining migration/cutover gap:** `stage_v3_mig_test` is still at `0016_journey_unknown_outcome` (`0017`–`0023` not yet applied to it, left untouched per safety constraints).

## 3. Root Causes & Fixes Implemented

### A. Settings API `503` (`GET /api/v3/users/me/settings`)
- **Root Cause:** `stage_v3_mig_test` is at Alembic revision `0016_journey_unknown_outcome`, whereas `user_settings.timezone` was added in `20261208_0018_user_timezone.py`. `UserSettingsRepository` unconditionally queried `timezone`, causing PostgreSQL `UndefinedColumnError` → `RepositoryQueryError` → HTTP `503` in `v3_get_my_settings`.
- **Fix:** Added `_has_timezone_column()` schema inspection in [user_settings.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/repositories/user_settings.py) so `get_by_user_id()`, `get_or_create_defaults()`, and `update_settings()` query/update `timezone` when present (0018+) and fall back to the 15 base columns with `DEFAULT_TIMEZONE` (`"Asia/Kolkata"`) on pre-0018 schemas while still failing closed (`503`) on real database outages.

### B. Next.js External Image `500` (`/_next/image`)
- **Root Cause:** `next.config.ts` routed external `https://images.unsplash.com/...` URLs through Next.js server-side `/_next/image`, which failed with HTTP `500` in this environment. In addition, `VenueImage.tsx` fell back to remote Unsplash URLs on `onError`, and `HeroSection.tsx` / `CausesSection.tsx` used raw `<Image>` without local fallback.
- **Fix:**
  - Set `images: { unoptimized: true, ... }` in [next.config.ts](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/next.config.ts) to eliminate server-side `/_next/image` 500s.
  - Updated [VenueImage.tsx](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/src/components/ui/VenueImage.tsx) `handleError` to fall back to bundled local SVGs under `/images/events/*.svg`.
  - Switched [HeroSection.tsx](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/src/components/discover/HeroSection.tsx) and [CausesSection.tsx](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/src/components/discover/CausesSection.tsx) to `<VenueImage />`.

### C. Role-Aware Frontend Polling (`403` / `401` on Audience Login)
- **Root Cause:** `StageStoreContext.tsx` `refreshData()` unconditionally called `api.getRequests()` and `api.getMyTalentApplications()` (which require `performer`/`organiser`/`provider`/`admin` roles) while authenticated as `audience`, and called authenticated endpoints before a real bearer token existed.
- **Fix:** Gated `api.getRequests()` (`canAccessRequests`), `api.getMyTalentApplications()` (`canAccessTalentApps`), and authenticated endpoints (`hasRealToken`) in [StageStoreContext.tsx](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/src/context/StageStoreContext.tsx) without weakening backend authorization.

## 4. Visual Evidence Review (`docs/acceptance/task-2.4/`)
Reviewed screenshots `01`–`15` against the supplied VenueView reference images:
- **Verified Working:**
  - Fullscreen dark-glass viewfinder (`04-outdoor-3d.png`, `10-seat-card.png`, `12-indoor-auditorium.png`) with top tier legend, left floating toolbar, floating seat detail card, and unobstructed bottom confirmation bar (`Continue to Booking →`).
  - Grounded Poly Haven CC0 GLTF chairs on stepped risers and PBR stone/wood textures.
  - Native 3D Outdoor Explore with 5 viewpoints (`05`–`08`), drag look-around, keyboard/touch walk controls, and zero "Imagery Unavailable" dead end.
  - Indoor auditorium enclosure (`12-indoor-auditorium.png`) with `Outdoor Explore` properly hidden.
  - Responsive desktop, tablet, and mobile viewports (`13`–`15`) with zero horizontal overflow.
- **Honest Remaining Visual Gaps vs Photorealistic Reference Renders:**
  - The outdoor amphitheatre (`04-outdoor-3d.png`) renders clean CC0 GLTF chairs/trees/lamps and PBR stone/wood surfaces, but has sparser perimeter landscaping and simpler flat-edged rear balcony blocks (`4.6m` tall on `evt-01`) compared to the denser golden-hour foliage and continuous curved masonry bowl in the photorealistic reference renders.

## 5. Files Changed
- [user_settings.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/app/repositories/user_settings.py) — Schema-aware `timezone` column handling for pre-0018 and 0018+ PostgreSQL schemas.
- [next.config.ts](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/next.config.ts) — `images.unoptimized: true` to prevent `/_next/image` 500 proxy failures.
- [VenueImage.tsx](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/src/components/ui/VenueImage.tsx) — Bundled local `/images/events/*.svg` `onError` fallback.
- [HeroSection.tsx](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/src/components/discover/HeroSection.tsx) & [CausesSection.tsx](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/src/components/discover/CausesSection.tsx) — Use resilient `<VenueImage />`.
- [StageStoreContext.tsx](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/src/context/StageStoreContext.tsx) — Role-aware and token-aware gating in `refreshData()`.
- [test_postgres_task2_5_settings_reliability.py](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/backend/test_postgres_task2_5_settings_reliability.py) & [task2_5_reliability_and_polling.test.mjs](file:///Users/arun/Documents/STAGE/STAGE%20v3.0.0/frontend/tests/task2_5_reliability_and_polling.test.mjs) — Regression tests.

## 6. Tests Executed & Results
- **Frontend (`cd frontend && ./node_modules/.bin/tsc --noEmit && node --test tests/*.test.mjs && npm run build`):**
  - Exit code `0` (`tsc --noEmit` passed; `74` passed, `0` failed, `0` skipped; Next.js production build succeeded).
- **Backend (`cd backend && .venv/bin/pytest test_postgres_task2_5_settings_reliability.py test_postgres_task1_adaptive_venue_booking.py test_postgres_batch2_product_workflows.py -v`):**
  - Exit code `0` (`14` passed, `0` failed, `0` skipped).
- **Git & `q` Check (`git diff --check && shasum -a 256 q && wc -c q`):**
  - Exit code `0`; `q` unchanged (`0` bytes, SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`).

## 7. Outstanding Blockers & Safety Confirmation
- **Outstanding gap:** `stage_v3_mig_test` remains at Alembic revision `0016_journey_unknown_outcome`; migrations `0017`–`0023` should be applied in a dedicated, explicitly authorized migration step when ready. Running dev servers (`next dev` / `uvicorn --reload`) were not restarted during Task 2.5 per constraints.
- **Safety confirmation:** No persistent database writes, migrations, bookings, seat holds, service restarts, commits, or pushes occurred.
