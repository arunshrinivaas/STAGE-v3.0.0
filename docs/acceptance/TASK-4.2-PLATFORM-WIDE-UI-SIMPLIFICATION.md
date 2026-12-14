# TASK 4.2 — PLATFORM-WIDE UI SIMPLIFICATION & PREMIUM DESIGN SYSTEM

**Date:** 2026-12-13
**Scope:** Frontend presentation & UX simplification across Organiser, Performer, Venue Provider, Audience, and Event Operations screens (zero backend/DB/formula/permission changes)
**Root `q` Integrity:** `0` bytes (`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`)

---

## 1. Routes & Roles Reviewed

All 15 frontend routes under `frontend/src/app/` were inventoried across all four STAGE roles:
- **Audience**: `/`, `/dashboard/audience`, `/dashboard/audience/events/[id]`, `/verify-pass`
- **Organiser**: `/dashboard/organiser`, `/dashboard/operations`, `/dashboard/command`, `/dashboard/demo`
- **Performer**: `/dashboard/performer`
- **Venue Provider**: `/dashboard/provider`, `/dashboard/provider/venueview`
- **Shared**: `/login`, `/help`, `/dashboard`, `/auth/gmail/callback`

---

## 2. Technical Terms Removed or Replaced

| Technical Term | Replaced With (User-Facing) |
|---|---|
| `ImpactFlow & Civic Co-Pilot` | `Community Impact & Event Permissions` |
| `Deterministic net-distributable allocation calculator...` | `Review contribution shares, prepare permission letters, and draft community campaigns.` |
| `70/15/15 Allocation` / `Municipal Intimation (RAG)` / `Campaign Drafter` | `Contribution Breakdown` / `Event Permissions` / `Draft Campaign` |
| `CivicAssist Source Transparency Notice` + `UNVERIFIED_SAMPLE_GUIDANCE_FOR_SIMULATION_ONLY` | `About these guidelines` + `Sample Planning Reference` |
| `Retrieved CivicAssist Citations` / `Sample Municipal Reference Corpus` | `Reference Guidelines` |
| `AI Stage & Proposal Co-Pilot` / `StageMatch & CivicAssist` / `CivicAssist (RAG)` | `Stage & Proposal Assistant` / `Recommendations & Guidelines` / `Event Guidelines` |
| `STAGE Autonomous Agent Operations Center` / `Multi-Agent Event Operations & Readiness` | `STAGE Event Operations` / `Event Readiness & Operations` |
| `Operational DAG orchestration...` | `Review event readiness, performer recommendations, compliance checks, and pending approvals.` |
| `PostgreSQL + ChromaDB RAG` / `macOS UCG` / `Mode: deterministic_data_mode` (header pills) | Moved into collapsible `System Diagnostics` menu (`Local Guidelines Store: Ready`, `Desktop Integration: Optional / Portable Mode`) |
| `Event Operations & DAG` / `Approval Center` / `Booking-to-Journey` | `Event Readiness` / `Pending Approvals` / `Post-Booking Tasks` |
| `C. Dependency Execution Graph` / `D. Persisted Execution Timeline` | `Task Progress` / `Activity History` |
| `E. Readiness Results & Evidence` / `Civic Compliance & RAG Evidence` | `Event Readiness & Supporting Information` / `Compliance Review & Reference Guidelines` |
| `Corrective Actions` / `Generate Corrective Plan` | `Recommended Actions` / `Prepare Recommended Actions` |
| `Deterministic Real-World Impact Calculator` / `Deterministic Formula` | `Impact Allocation Calculator` / `Standard Formula` |
| `deterministic opportunity matching` / `Deterministic Earnings` | `personalised opportunity matching` / `Expected Earnings` |
| `Financial Settlements (Deterministic Ledger)` | `Financial Settlements` |
| `Deterministic Settlement Audit` | `Settlement Summary` |

---

## 3. Components Changed

- `frontend/src/components/dashboard/OrganiserImpactFlowCopilot.tsx`
- `frontend/src/components/dashboard/PerformerAiCopilot.tsx`
- `frontend/src/app/dashboard/operations/page.tsx`
- `frontend/src/app/dashboard/organiser/page.tsx`
- `frontend/src/components/performer/PerformerOperationsWorkspace.tsx`
- `frontend/src/components/provider/ProviderOperationsWorkspace.tsx`
- `frontend/src/components/dashboard/LedgerDetailsModal.tsx`

---

## 4. Before & After Screenshots (`docs/acceptance/task-4.2/`)

Captured at `1440x900` (`BEFORE_CONSOLE_ERRORS: 0`, `AFTER_CONSOLE_ERRORS: 0`):
- `before/01-audience-discover.png` … `06-provider-dashboard.png`
- `after/01-audience-discover.png` … `06-provider-dashboard.png`

---

## 5. Test & Integrity Results

- **TypeScript (`./node_modules/.bin/tsc --noEmit`)**: `0` errors.
- **Frontend Unit Tests (`node --test tests/*.test.mjs`)**: `78 passed, 0 failed`.
- **Browser Console Errors**: `0` (`BEFORE_CONSOLE_ERRORS: 0`, `AFTER_CONSOLE_ERRORS: 0`).
- **Git Whitespace (`git diff --check`)**: Clean (`exit 0`).
- **Root `q`**: `0` bytes (`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`).

---

## 6. Remaining Inconsistencies

- `/dashboard/command` and `/dashboard/demo` are developer/administrator command-centre and demo routes and intentionally retain internal orchestration terminology (`ADK`, `Orchestrator`, `StageMatch`, `CivicAssist RAG`) for admin/demo diagnostics.
- Backend API response strings (e.g., `plan_summary`, `decision_summary`, and `AGENT_REGISTRY` card text returned by `/api/v3/operations/overview`) still contain some internal terms because backend logic was intentionally kept unchanged per Task 4.2 safeguards.
