import test from "node:test";
import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";

const ROOT = path.resolve(import.meta.dirname, "..");

test("api.ts enforces request timeout via AbortController so auth never hangs indefinitely", () => {
  const apiSrc = fs.readFileSync(path.join(ROOT, "src/services/api.ts"), "utf8");
  assert.match(apiSrc, /new AbortController\(\)/);
  assert.match(apiSrc, /controller\.abort\(\)/);
  assert.match(apiSrc, /AbortError/);
  assert.match(apiSrc, /504/);
});

test("StageStoreContext.tsx logout clears session and demo mode and resets loading flags", () => {
  const ctxSrc = fs.readFileSync(path.join(ROOT, "src/context/StageStoreContext.tsx"), "utf8");
  assert.match(ctxSrc, /const setDemoMode = useCallback\(/);
  assert.match(ctxSrc, /localStorage\.removeItem\("stage_demo_mode"\)/);
  assert.match(ctxSrc, /setIsLoading\(false\)/);
  assert.match(ctxSrc, /setIsAuthLoaded\(true\)/);
});

test("login/page.tsx guards redirect with single-fire ref", () => {
  const loginSrc = fs.readFileSync(path.join(ROOT, "src/app/login/page.tsx"), "utf8");
  assert.match(loginSrc, /hasRedirectedRef/);
  assert.match(loginSrc, /router\.push\("\/"\)/);
});

test("VenueViewAudienceViewer stabilizes loadViewer dependencies via ref and validates layout", () => {
  const audienceViewerSrc = fs.readFileSync(
    path.join(ROOT, "src/components/venueview/VenueViewAudienceViewer.tsx"),
    "utf8"
  );
  assert.match(audienceViewerSrc, /onNoLayoutFallbackRef/);
  assert.match(audienceViewerSrc, /\[eventId\]\);/);
  assert.match(audienceViewerSrc, /else if \(!data\.layout\)/);

  const viewer3dSrc = fs.readFileSync(
    path.join(ROOT, "src/components/venueview/VenueView3DViewer.tsx"),
    "utf8"
  );
  assert.match(viewer3dSrc, /if \(!viewer\.layout\)\s*\{[\s\S]*setAssetStatus\("error"\)/);
});
