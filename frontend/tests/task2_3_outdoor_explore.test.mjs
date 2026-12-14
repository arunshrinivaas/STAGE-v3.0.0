import test from "node:test";
import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
import ts from "typescript";

const ROOT = path.resolve(import.meta.dirname, "..");

function loadTsModule(relPath) {
  const tsPath = path.join(ROOT, relPath);
  const tsSource = fs.readFileSync(tsPath, "utf8");
  const jsOutput = ts.transpileModule(tsSource, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const mod = { exports: {} };
  const fn = new Function("exports", "require", "module", jsOutput);
  fn(mod.exports, (id) => {
    if (id === "./spatial3d") return loadTsModule("src/lib/venueview/spatial3d.ts");
    throw new Error(`Unexpected import in test: ${id}`);
  }, mod);
  return mod.exports;
}

const outdoorLib = loadTsModule("src/lib/venueview/outdoorExploreViewpoints.ts");

test("deriveOutdoorExploreViewpoints computes 5 geometry-derived viewpoints and clamps bounds", () => {
  const mockViewer = {
    layout: {
      id: "lay-1",
      name: "Outdoor Amphitheatre",
      bounds_json: { width_m: 60, depth_m: 70, height_m: 18 },
      transform_json: null,
    },
    spatial_features: [
      {
        id: "st-1",
        layout_version_id: "lay-1",
        feature_type: "stage",
        name: "Main Stage",
        x_m: 0,
        y_m: 0,
        z_m: -20,
        dimensions_json: { width_m: 20, depth_m: 8, height_m: 1.4 },
      },
    ],
    seats: [
      { id: "s1", section_id: "sec-1", x_m: -4, y_m: 0.4, z_m: -6, yaw_deg: 0 },
      { id: "s2", section_id: "sec-1", x_m: 4, y_m: 5.2, z_m: 18, yaw_deg: 0 },
    ],
    zones: [],
  };

  const vps = outdoorLib.deriveOutdoorExploreViewpoints(mockViewer);
  assert.equal(vps.length, 5);
  assert.deepEqual(
    vps.map((v) => v.id),
    ["entrance", "rear_seating", "audience_floor", "stage_front", "overview"]
  );
  // Entrance is farther back than stage_front
  assert.ok(vps[0].position[2] > vps[3].position[2]);
  // Rear seating sits above max seat elevation
  assert.ok(vps[1].position[1] > 5.2);

  const bounds = outdoorLib.computeOutdoorExploreBounds(mockViewer);
  const clamped = outdoorLib.clampOutdoorExplorePosition(999, -5, -999, bounds);
  assert.equal(clamped[0], bounds.maxX);
  assert.equal(clamped[1], bounds.minY);
  assert.equal(clamped[2], bounds.minZ);
});

test("OutdoorExploreViewer removes unavailable-imagery dead end and uses native 3D fallback", () => {
  const oeSrc = fs.readFileSync(
    path.join(ROOT, "src/components/venueview/OutdoorExploreViewer.tsx"),
    "utf8"
  );
  assert.doesNotMatch(oeSrc, /Outdoor 360° \/ Street View Imagery Unavailable/);
  assert.match(oeSrc, /exploreMode="outdoor_explore"/);
});

test("VenueViewAudienceViewer shares 3D scene & selection across Digital Twin and Outdoor Explore and restricts indoor", () => {
  const audienceSrc = fs.readFileSync(
    path.join(ROOT, "src/components/venueview/VenueViewAudienceViewer.tsx"),
    "utf8"
  );
  assert.match(audienceSrc, /envProfile\.isOutdoor/);
  assert.match(audienceSrc, /isImmersive3D = immersive && \(viewMode === "3d" \|\| viewMode === "outdoor"\)/);
  assert.match(audienceSrc, /exploreMode=\{viewMode === "outdoor" \? "outdoor_explore" : "digital_twin"\}/);

  const viewer3dSrc = fs.readFileSync(
    path.join(ROOT, "src/components/venueview/VenueView3DViewer.tsx"),
    "utf8"
  );
  assert.match(viewer3dSrc, /data-testid="outdoor-explore-controls"/);
  assert.match(viewer3dSrc, /keydown/);
});
