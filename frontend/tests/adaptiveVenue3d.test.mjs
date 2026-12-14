import test from "node:test";
import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
import ts from "typescript";
import * as THREE from "three";

function loadTsModule(relPath, customResolver) {
  const tsPath = path.resolve(relPath);
  const tsSource = fs.readFileSync(tsPath, "utf8");
  const jsOutput = ts.transpileModule(tsSource, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const mod = { exports: {} };
  const fn = new Function("exports", "module", "require", jsOutput);
  fn(mod.exports, mod, (id) => {
    if (id.startsWith("@/types")) return {};
    if (customResolver) {
      const resolved = customResolver(id);
      if (resolved !== undefined) return resolved;
    }
    throw new Error(`Unexpected import: ${id}`);
  });
  return mod.exports;
}

const spatial3d = loadTsModule("src/lib/venueview/spatial3d.ts");
const proceduralTextures = loadTsModule("src/lib/venueview/proceduralTextures.ts", (id) => {
  if (id === "three") return THREE;
  return undefined;
});
const venueEnv = loadTsModule("src/lib/venueview/venueEnvironment.ts", (id) => {
  if (id === "three") return THREE;
  if (id === "./spatial3d") return spatial3d;
  if (id === "./proceduralTextures") return proceduralTextures;
  return undefined;
});
const envResolver = loadTsModule("src/lib/venueview/environmentResolver.ts");

test("classifyVenueEnvironment distinguishes all 6 architectural venue types", () => {
  assert.equal(
    venueEnv.classifyVenueEnvironment({
      venue_meta: { venue_type: "indoor_theatre", is_outdoor: false },
      levels: [],
      sections: [],
      zones: [],
      seats: [],
    }),
    "indoor_theatre"
  );
  assert.equal(
    venueEnv.classifyVenueEnvironment({
      venue_meta: { venue_type: "cinema", is_outdoor: false },
      levels: [],
      sections: [],
      zones: [],
      seats: [],
    }),
    "cinema_auditorium"
  );
  assert.equal(
    venueEnv.classifyVenueEnvironment({
      venue_meta: { venue_type: "stadium", is_outdoor: true },
      levels: [],
      sections: [],
      zones: [],
      seats: [],
    }),
    "outdoor_stadium"
  );
  assert.equal(
    venueEnv.classifyVenueEnvironment({
      venue_meta: { venue_type: "amphitheatre", is_outdoor: true },
      levels: [],
      sections: [],
      zones: [],
      seats: [],
    }),
    "open_air_amphitheatre"
  );
  assert.equal(
    venueEnv.classifyVenueEnvironment({
      venue_meta: { venue_type: "outdoor_concert_ground", is_outdoor: true },
      levels: [],
      sections: [],
      zones: [],
      seats: [],
    }),
    "outdoor_concert_ground"
  );
  assert.equal(
    venueEnv.classifyVenueEnvironment({
      venue_meta: { venue_type: "community_hall", is_outdoor: false },
      levels: [],
      sections: [],
      zones: [],
      seats: [],
    }),
    "community_space"
  );
});

test("getEnvironmentSceneConfig returns distinct scene settings for indoor vs outdoor", () => {
  const cinema = venueEnv.getEnvironmentSceneConfig("cinema_auditorium");
  const stadium = venueEnv.getEnvironmentSceneConfig("outdoor_stadium");
  assert.equal(cinema.isOutdoor, false);
  assert.equal(stadium.isOutdoor, true);
  assert.notEqual(cinema.skyColor, stadium.skyColor);
  assert.ok(stadium.fogFar > cinema.fogFar);
});

test("generateAdaptiveVenueLayoutPlan is deterministic and enforces standing pit sightlines", () => {
  const cfg = {
    venueType: "outdoor_concert_ground",
    isOutdoor: true,
    capacity: 120,
    hasStandingPit: true,
    eventModel: "model_1_commercial",
    basePrice: 800,
  };
  const planA = venueEnv.generateAdaptiveVenueLayoutPlan(cfg);
  const planB = venueEnv.generateAdaptiveVenueLayoutPlan(cfg);

  assert.deepEqual(planA, planB);
  assert.equal(planA.envType, "outdoor_concert_ground");
  assert.equal(planA.zones.length, 1);
  assert.equal(planA.sightlineVerified, true);

  const minSeatY = Math.min(...planA.seats.map((s) => s.y_m));
  assert.ok(minSeatY >= 1.65, `Expected seated rows behind pit >= 1.65m, got ${minSeatY}`);
  const maxZoneZ = planA.zones[0].z_m + planA.zones[0].depth_m / 2;
  const minSeatZ = Math.min(...planA.seats.map((s) => s.z_m));
  assert.ok(minSeatZ > maxZoneZ, "Seated rows must be positioned behind standing pit");
});

test("generateAdaptiveVenueLayoutPlan enforces Model 1 tiered pricing vs Model 2/3 free admission", () => {
  const m1 = venueEnv.generateAdaptiveVenueLayoutPlan({
    venueType: "indoor_theatre",
    isOutdoor: false,
    capacity: 96,
    eventModel: "model_1_commercial",
    basePrice: 1000,
  });
  const vip = m1.sections.find((s) => s.tier === "VIP");
  const std = m1.sections.find((s) => s.tier === "Standard");
  assert.ok(vip && std);
  assert.ok(vip.unitPrice > std.unitPrice);

  for (const freeModel of ["model_2_open_talent", "model_3_cause_driven"]) {
    const plan = venueEnv.generateAdaptiveVenueLayoutPlan({
      venueType: "indoor_theatre",
      isOutdoor: false,
      capacity: 60,
      eventModel: freeModel,
      basePrice: 1000,
    });
    assert.ok(plan.sections.every((s) => s.unitPrice === 0));
  }
});

test("computeSeatCameraAndSightline places eye at seated height facing stage", () => {
  const stageFeat = [
    {
      id: "st-1",
      layout_version_id: "l1",
      feature_type: "stage",
      name: "Main Stage",
      x_m: 0,
      y_m: 0,
      z_m: -6,
      dimensions_json: { width_m: 14, depth_m: 6, height_m: 1.15 },
      metadata_json: {},
      created_at: "",
    },
  ];
  const frontSeat = { x_m: 0, y_m: 0.15, z_m: 3, yaw_deg: 0, restricted_view: false };
  const rearSeat = { x_m: -4, y_m: 1.8, z_m: 14, yaw_deg: 15, restricted_view: false };

  const frontSight = spatial3d.computeSeatCameraAndSightline(frontSeat, stageFeat, null);
  const rearSight = spatial3d.computeSeatCameraAndSightline(rearSeat, stageFeat, null);

  assert.ok(
    frontSight.eyePosition.y >= frontSeat.y_m + 1.1 && frontSight.eyePosition.y <= frontSeat.y_m + 1.25,
    "Front seat eye height must be 1.10-1.25m above supporting floor"
  );
  assert.ok(
    rearSight.eyePosition.y >= rearSeat.y_m + 1.1 && rearSight.eyePosition.y <= rearSeat.y_m + 1.25,
    "Rear seat eye height must be 1.10-1.25m above supporting riser"
  );
  assert.ok(frontSight.direction.z < 0, "Front seat camera must face toward stage (-Z)");
  assert.ok(rearSight.direction.z < 0, "Rear seat camera must face toward stage (-Z)");
  assert.ok(rearSight.distanceMeters > frontSight.distanceMeters, "Rear seat must be farther from stage than front seat");
});

test("resolvePlatformEnvironment classifies all 8 platform environments and maps to GLTF/HDRI pipelines", () => {
  const cases = [
    [{ venue_type: "outdoor_amphitheatre", is_outdoor: true }, "outdoor_amphitheatre", "amphitheatre"],
    [{ venue_type: "outdoor_concert_ground", is_outdoor: true }, "outdoor_concert_ground", "stadium"],
    [{ venue_type: "outdoor_stadium", is_outdoor: true }, "outdoor_stadium", "stadium"],
    [{ venue_type: "open_air_performance_ground", is_outdoor: true }, "open_air_performance_ground", "amphitheatre"],
    [{ venue_type: "indoor_theatre", is_outdoor: false }, "indoor_theatre", "indoor_cinema"],
    [{ venue_type: "cinema", is_outdoor: false }, "cinema_auditorium", "indoor_cinema"],
    [{ venue_type: "indoor_concert_hall", is_outdoor: false }, "indoor_concert_hall", "indoor_cinema"],
    [{ venue_type: "community_hall", is_outdoor: false }, "community_space", "indoor_cinema"],
  ];
  for (const [meta, expectedEnv, expectedPipeline] of cases) {
    const resolved = envResolver.resolvePlatformEnvironment({
      venue_meta: meta,
      levels: [],
      sections: [],
      zones: [],
      seats: [],
    });
    assert.equal(resolved, expectedEnv);
    const prof = envResolver.getEnvironmentProfile(resolved, 3000);
    assert.equal(prof.rendererPipeline, expectedPipeline);
    assert.ok(prof.hdrUrl.endsWith(".hdr"));
  }
});

test("3D builders and VenueView3DViewer expose explicit asset error state without silent fallback", () => {
  const root = path.resolve(import.meta.dirname, "..");
  const viewerSrc = fs.readFileSync(path.join(root, "src/components/venueview/VenueView3DViewer.tsx"), "utf8");
  assert.match(viewerSrc, /data-testid="venueview-3d-asset-error"/);
  assert.match(viewerSrc, /onBuilderError/);

  for (const rel of [
    "src/lib/venueview/amphitheatreBuilder.ts",
    "src/lib/venueview/stadiumBuilder.ts",
    "src/lib/venueview/cinemaAuditoriumBuilder.ts",
  ]) {
    const src = fs.readFileSync(path.join(root, rel), "utf8");
    assert.match(src, /onError\?:/, `${rel} must accept onError callback`);
  }
});
