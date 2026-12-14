import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";

function loadTsModule(relPath) {
  const tsPath = path.resolve(relPath);
  const tsSource = fs.readFileSync(tsPath, "utf8");
  const jsOutput = ts.transpileModule(tsSource, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const mod = { exports: {} };
  const fn = new Function("exports", "module", "require", jsOutput);
  fn(mod.exports, mod, (id) => {
    if (id.startsWith("@/types")) return {};
    throw new Error(`Unexpected import: ${id}`);
  });
  return mod.exports;
}

const spatial3d = loadTsModule("src/lib/venueview/spatial3d.ts");

test("computeSeatYawTowardStage orients off-center curved seats toward stage", () => {
  const stageFeature = [
    {
      id: "feat-stage",
      layout_version_id: "lay-1",
      feature_type: "stage",
      label: "Main Stage",
      x_m: 0,
      y_m: 0,
      z_m: -12,
      dimensions_json: { width_m: 14, depth_m: 8, height_m: 1.0 },
      created_at: "2026-12-04T00:00:00Z",
    },
  ];
  // Seat on the right wing (+8, 0, +4) with unset yaw_deg (0) should angle left toward stage (0, -12)
  const yawRight = spatial3d.computeSeatYawTowardStage(
    { x_m: 8, y_m: 0, z_m: 4, yaw_deg: 0 },
    stageFeature
  );
  assert.ok(yawRight > 20 && yawRight < 35, `Expected positive yaw toward center stage, got ${yawRight}`);

  // Seat on the left wing (-8, 0, +4) should angle negatively
  const yawLeft = spatial3d.computeSeatYawTowardStage(
    { x_m: -8, y_m: 0, z_m: 4, yaw_deg: 0 },
    stageFeature
  );
  assert.ok(yawLeft < -20 && yawLeft > -35, `Expected negative yaw toward center stage, got ${yawLeft}`);
});

test("computeSeatCameraAndSightline computes distance, yaw, and pitch", () => {
  const features = [
    {
      id: "f1",
      layout_version_id: "lay-1",
      feature_type: "stage",
      label: "Stage",
      x_m: 0,
      y_m: 0,
      z_m: -10,
      dimensions_json: { width_m: 12, depth_m: 6, height_m: 1.0 },
      created_at: "2026-12-04T00:00:00Z",
    },
  ];
  const preview = spatial3d.computeSeatCameraAndSightline(
    { x_m: 0, y_m: 2.0, z_m: 10, yaw_deg: 0, restricted_view: false },
    features
  );
  assert.ok(preview.distanceMeters > 19 && preview.distanceMeters < 22);
  assert.equal(preview.yawDeg, 0);
  assert.ok(preview.pitchDeg < 0); // Looking slightly down from balcony y=2+1.15=3.15 to stage y=1.6
});

test("resolveSeatMediaAsset distinguishes 360 panorama, flat photo, unauthorized, and missing", () => {
  const seat = { id: "seat-1", section_id: "sec-1", row_id: "row-a" };
  const assets = [
    {
      id: "a-pano",
      layout_version_id: "lay-1",
      asset_type: "seat_panorama_360",
      storage_uri: "https://cdn.example.org/panos/seat1.jpg",
      format: "jpg",
      size_bytes: 1024,
      checksum_sha256: "abc",
      asset_version: "1.0",
      metadata_json: { seat_id: "seat-1", authorized: true },
      created_at: "2026-12-04T00:00:00Z",
    },
    {
      id: "a-photo",
      layout_version_id: "lay-1",
      asset_type: "seat_photo",
      storage_uri: "https://cdn.example.org/photos/sec1.jpg",
      format: "jpg",
      size_bytes: 512,
      checksum_sha256: "def",
      asset_version: "1.0",
      metadata_json: { section_id: "sec-1", row_label: "B", authorized: true },
      created_at: "2026-12-04T00:00:00Z",
    },
    {
      id: "a-unauth",
      layout_version_id: "lay-1",
      asset_type: "seat_panorama_360",
      storage_uri: "https://cdn.example.org/panos/secret.jpg",
      format: "jpg",
      size_bytes: 512,
      checksum_sha256: "ghi",
      asset_version: "1.0",
      metadata_json: { seat_id: "seat-unauth", authorized: false },
      created_at: "2026-12-04T00:00:00Z",
    },
  ];

  const exact = spatial3d.resolveSeatMediaAsset(seat, assets, "A");
  assert.equal(exact.kind, "panorama_360");
  assert.equal(exact.isExactSeatMatch, true);

  const rowPhoto = spatial3d.resolveSeatMediaAsset(
    { id: "seat-2", section_id: "sec-1", row_id: "row-b" },
    assets,
    "B"
  );
  assert.equal(rowPhoto.kind, "photo");
  assert.equal(rowPhoto.isExactSeatMatch, false);

  const unauth = spatial3d.resolveSeatMediaAsset(
    { id: "seat-unauth", section_id: "sec-2", row_id: "row-c" },
    assets,
    "C"
  );
  assert.equal(unauth.kind, "none");
  assert.equal(unauth.resolvedUrl, null);

  const missing = spatial3d.resolveSeatMediaAsset(
    { id: "seat-missing", section_id: "sec-99", row_id: "row-z" },
    assets,
    "Z"
  );
  assert.equal(missing.kind, "none");
  assert.equal(missing.resolvedUrl, null);
});

test("resolveOutdoorExploreAssets filters unauthorized assets and preserves viewpoints & neighbors", () => {
  const assets = [
    {
      id: "vp-1",
      layout_version_id: "lay-1",
      asset_type: "outdoor_panorama_360",
      storage_uri: "https://cdn.example.org/park/gate.jpg",
      format: "jpg",
      size_bytes: 2048,
      checksum_sha256: "111",
      asset_version: "1.0",
      metadata_json: {
        viewpoint_name: "Park Entrance",
        x_m: 0,
        y_m: 1.6,
        z_m: 12,
        yaw_deg: 0,
        neighbors: ["vp-2"],
        authorized: true,
      },
      created_at: "2026-12-04T00:00:00Z",
    },
    {
      id: "vp-bad",
      layout_version_id: "lay-1",
      asset_type: "outdoor_panorama_360",
      storage_uri: "javascript:alert(1)",
      format: "jpg",
      size_bytes: 100,
      checksum_sha256: "222",
      asset_version: "1.0",
      metadata_json: { viewpoint_name: "Bad", authorized: true },
      created_at: "2026-12-04T00:00:00Z",
    },
    {
      id: "sv-1",
      layout_version_id: "lay-1",
      asset_type: "street_view_ref",
      storage_uri: "https://maps.google.com/?cbll=13.0827,80.2707",
      format: "ref",
      size_bytes: 0,
      checksum_sha256: "333",
      asset_version: "1.0",
      metadata_json: { lat: 13.0827, lng: 80.2707, heading: 90, pitch: 5, viewpoint_name: "Amphitheatre Gate" },
      created_at: "2026-12-04T00:00:00Z",
    },
  ];

  const { viewpoints, streetViewRefs } = spatial3d.resolveOutdoorExploreAssets(assets);
  assert.equal(viewpoints.length, 1);
  assert.equal(viewpoints[0].name, "Park Entrance");
  assert.deepEqual(viewpoints[0].neighbors, ["vp-2"]);
  assert.equal(streetViewRefs.length, 1);
  assert.equal(streetViewRefs[0].lat, 13.0827);
});

test("VenueView3DViewer uses InstancedMesh and realistic seat geometry instead of plain cubes", () => {
  const viewerSrc = fs.readFileSync(path.resolve("src/components/venueview/VenueView3DViewer.tsx"), "utf8");
  const archSrc = fs.readFileSync(path.resolve("src/lib/venueview/auditorium3d.ts"), "utf8");
  assert.ok(viewerSrc.includes("THREE.InstancedMesh"), "Expected InstancedMesh for scalable seat rendering");
  assert.ok(
    (viewerSrc.includes("buildOutdoorAmphitheatreScene") &&
      viewerSrc.includes("buildOutdoorStadiumScene") &&
      viewerSrc.includes("buildIndoorAuditoriumScene")) ||
      (viewerSrc.includes("createTheatreSeatFrameGeometry") &&
        viewerSrc.includes("createTheatreSeatUpholsteryGeometry")),
    "Expected GLTF/HDRI or multi-part theatre seat geometry"
  );
  assert.ok(archSrc.includes("mergeGeometries"), "Expected merged multi-part seat geometry");
  assert.ok(!viewerSrc.includes("new THREE.BoxGeometry(0.48, 0.45, 0.48)"), "Plain cube seats must be removed");
});
