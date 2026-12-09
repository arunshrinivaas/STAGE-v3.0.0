import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const frontendRoot = path.resolve(__dirname, "..");

const apiSource = fs.readFileSync(
  path.join(frontendRoot, "src/services/api.ts"),
  "utf8"
);
const storeSource = fs.readFileSync(
  path.join(frontendRoot, "src/context/StageStoreContext.tsx"),
  "utf8"
);

test("api.ts routes all core business workflows to /api/v3/*", () => {
  const requiredV3Endpoints = [
    "/api/v3/auth/login",
    "/api/v3/auth/demo-login",
    "/api/v3/auth/register",
    "/api/v3/auth/me",
    "/api/v3/auth/logout",
    "/api/v3/venues",
    "/api/v3/requests",
    "/api/v3/talent/opportunities",
    "/api/v3/talent/applications/my",
    "/api/v3/events",
    "/api/v3/bookings",
    "/api/v3/causes",
    "/api/v3/contributions",
    "/api/v3/notifications",
    "/api/v3/users/me/settings",
    "/api/v3/users/me/profile",
    "/api/v3/users/me/change-password",
    "/api/v3/users/me/reminders",
    "/api/v3/passes/my-passes/details",
    "/api/v3/passes/check-in",
    "/api/v3/reminders",
    "/api/v3/settlements",
    "/api/v3/events/outbox/stats",
  ];

  for (const endpoint of requiredV3Endpoints) {
    assert.ok(
      apiSource.includes(endpoint),
      `Expected api.ts to contain v3 endpoint ${endpoint}`
    );
  }

  const forbiddenLegacyEndpoints = [
    '"/api/auth/login"',
    '"/api/auth/demo-login"',
    '"/api/auth/register"',
    '"/api/auth/me"',
    '"/api/auth/logout"',
    '"/api/venues"',
    '"/api/requests"',
    '"/api/events"',
    '"/api/bookings"',
    '"/api/causes"',
    '"/api/contributions"',
    '"/api/notifications"',
    '"/api/users/me/settings"',
    '"/api/users/me/reminders"',
    '"/api/passes/my-passes"',
    '"/api/reminders"',
    '"/api/settlements"',
    '"/api/events/outbox/stats"',
  ];

  for (const legacy of forbiddenLegacyEndpoints) {
    assert.ok(
      !apiSource.includes(legacy),
      `Legacy SQLite endpoint ${legacy} must not remain in api.ts`
    );
  }
});

test("StageStoreContext.tsx removes silent SQLite fallbacks and persists v3 token", () => {
  assert.ok(
    !storeSource.includes(".catch(() => api.getVenues()"),
    "StageStoreContext must not fall back to legacy api.getVenues()"
  );
  assert.ok(
    !storeSource.includes(".catch(() => api.getEvents()"),
    "StageStoreContext must not fall back to legacy api.getEvents()"
  );
  assert.ok(
    !storeSource.includes(".catch(() => api.getCauses()"),
    "StageStoreContext must not fall back to legacy api.getCauses()"
  );
  assert.ok(
    storeSource.includes('localStorage.setItem("stage_v3_auth_token", res.token)'),
    "StageStoreContext must persist stage_v3_auth_token across login/demoLogin/register"
  );
  assert.ok(
    !storeSource.includes("Falling back to local booking:"),
    "StageStoreContext must not silently fall back to local booking mutations"
  );
  assert.ok(
    !storeSource.includes("Falling back to local voluntary contribution:"),
    "StageStoreContext must not silently fall back to local financial mutations"
  );
  assert.ok(
    storeSource.includes("api.getMe()"),
    "StageStoreContext must validate non-mock stored tokens via api.getMe()"
  );
});

test("Task 26.2: no legacy /api/* business calls outside allowlisted non-v3 integrations", () => {
  const allowedLegacyPrefixes = [
    "/api/v3/",
    "/api/civic/intimation-letters",
    "/api/ucg/",
    "/api/help/",
    "/api/ai/",
    "/api/auth/oauth/providers",
    "/api/auth/phone/",
    "/api/users/me/calendar.ics",
    "/api/events/stats",
    "/api/venues/cache/stats",
    "/api/settlements/audit/formula-impact",
  ];

  const matches = [...apiSource.matchAll(/["'`](\/api\/[^"'`?\s]+)/g)].map((m) => m[1]);
  assert.ok(matches.length > 0, "Expected /api/ endpoints in api.ts");
  for (const endpoint of matches) {
    const allowed = allowedLegacyPrefixes.some((prefix) => endpoint.startsWith(prefix));
    assert.ok(
      allowed,
      `Disallowed legacy /api/* endpoint found in api.ts: ${endpoint}`
    );
  }
});
