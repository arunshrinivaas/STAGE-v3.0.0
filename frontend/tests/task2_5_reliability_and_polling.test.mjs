import test from "node:test";
import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";

const ROOT = path.resolve(import.meta.dirname, "..");

test("next.config.ts sets unoptimized: true to avoid /_next/image 500 errors on external images", () => {
  const cfg = fs.readFileSync(path.join(ROOT, "next.config.ts"), "utf8");
  assert.match(cfg, /unoptimized:\s*true/);
});

test("VenueImage falls back to local bundled SVGs and HeroSection/CausesSection use VenueImage", () => {
  const venueImg = fs.readFileSync(path.join(ROOT, "src/components/ui/VenueImage.tsx"), "utf8");
  assert.match(venueImg, /LOCAL_EVENT_FALLBACKS/);
  assert.match(venueImg, /\/images\/events\/evt-01-sitar-cello\.svg/);

  for (const rel of [
    "src/components/discover/HeroSection.tsx",
    "src/components/discover/CausesSection.tsx",
  ]) {
    const src = fs.readFileSync(path.join(ROOT, rel), "utf8");
    assert.match(src, /<VenueImage\b/, `${rel} should use VenueImage for resilient fallback`);
  }
});

test("StageStoreContext gates restricted endpoints by user role and auth token", () => {
  const ctx = fs.readFileSync(path.join(ROOT, "src/context/StageStoreContext.tsx"), "utf8");
  assert.match(ctx, /canAccessRequests/);
  assert.match(ctx, /canAccessTalentApps/);
  assert.match(ctx, /canAccessRequests \? api\.getRequests\(\)\.catch\(\(\) => null\) : Promise\.resolve\(null\)/);
  assert.match(ctx, /if \(canAccessTalentApps\)/);
  assert.match(ctx, /hasRealToken \? api\.getBookings\(\)/);
});

test("AutonomousJourneyPanel renders truthful synchronization status labels", () => {
  const panel = fs.readFileSync(
    path.join(ROOT, "src/components/journeys/AutonomousJourneyPanel.tsx"),
    "utf8"
  );
  for (const label of [
    "Completed",
    "In progress",
    "Awaiting authorization",
    "Awaiting device connection",
    "Awaiting location permission",
    "Retry scheduled",
    "Failed",
    "Not applicable",
    "Depends on:",
  ]) {
    assert.ok(panel.includes(label), `Missing status/detail label: ${label}`);
  }
});
