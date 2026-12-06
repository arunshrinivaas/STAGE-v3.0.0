import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import { EventVenueViewerData, VenueSeatingRow, VenueSeat } from "@/types";
import { canonicalToThree, resolveStageTarget } from "./spatial3d";

/**
 * Build the dark metallic structural frame of a theatre chair (floor plate, slender
 * pedestal leg, under-seat bracket, armrest stanchions/caps, and rear backrest shell)
 * centered at (0, 0, 0) facing -Z in Three.js local space.
 */
export function createTheatreSeatFrameGeometry(): THREE.BufferGeometry {
  const parts: THREE.BufferGeometry[] = [];

  // Floor mounting disc
  const floorPlate = new THREE.CylinderGeometry(0.11, 0.13, 0.025, 12);
  floorPlate.translate(0, 0.0125, 0.02);
  parts.push(floorPlate);

  // Slender central pedestal leg (leaves clear open space under the seat pan)
  const pedestal = new THREE.CylinderGeometry(0.036, 0.048, 0.31, 10);
  pedestal.translate(0, 0.17, 0.02);
  parts.push(pedestal);

  // Under-seat support bracket
  const bracket = new THREE.BoxGeometry(0.32, 0.03, 0.24);
  bracket.translate(0, 0.33, 0.01);
  parts.push(bracket);

  // Outer rear backrest shell (gives crisp two-tone contrast from behind)
  const shell = new THREE.BoxGeometry(0.41, 0.56, 0.025);
  shell.rotateX(THREE.MathUtils.degToRad(14));
  shell.translate(0, 0.67, 0.215);
  parts.push(shell);

  // Left & Right Armrest stanchions & sculpted arm pads
  for (const side of [-1, 1]) {
    const post = new THREE.CylinderGeometry(0.018, 0.022, 0.21, 8);
    post.translate(side * 0.235, 0.42, 0.07);
    parts.push(post);

    const arm = new THREE.BoxGeometry(0.052, 0.035, 0.34);
    arm.translate(side * 0.235, 0.535, 0.0);
    parts.push(arm);
  }

  const merged = mergeGeometries(parts, false);
  for (const p of parts) p.dispose();
  if (!merged) {
    return new THREE.BoxGeometry(0.44, 0.85, 0.44);
  }
  merged.computeVertexNormals();
  return merged;
}

/**
 * Build the upholstered cushion & curved ergonomic backrest of a theatre chair,
 * aligned with createTheatreSeatFrameGeometry() at (0, 0, 0) facing -Z.
 */
export function createTheatreSeatUpholsteryGeometry(): THREE.BufferGeometry {
  const parts: THREE.BufferGeometry[] = [];

  // Contoured, slender seat cushion with rounded front waterfall edge
  const cushionShape = new THREE.Shape();
  const cw = 0.195;
  const cd = 0.185;
  cushionShape.moveTo(-cw + 0.035, -cd);
  cushionShape.lineTo(cw - 0.035, -cd);
  cushionShape.quadraticCurveTo(cw, -cd, cw, -cd + 0.035);
  cushionShape.lineTo(cw, cd - 0.035);
  cushionShape.quadraticCurveTo(cw, cd, cw - 0.035, cd);
  cushionShape.lineTo(-cw + 0.035, cd);
  cushionShape.quadraticCurveTo(-cw, cd, -cw, cd - 0.035);
  cushionShape.lineTo(-cw, -cd + 0.035);
  cushionShape.quadraticCurveTo(-cw, -cd, -cw + 0.035, -cd);

  const cushion = new THREE.ExtrudeGeometry(cushionShape, {
    depth: 0.065,
    bevelEnabled: true,
    bevelThickness: 0.018,
    bevelSize: 0.015,
    bevelSegments: 2,
  });
  cushion.rotateX(Math.PI / 2);
  cushion.translate(0, 0.41, -0.02);
  parts.push(cushion);

  // Tall, slender, reclined ergonomic backrest pad with arched headrest
  const backShape = new THREE.Shape();
  const bw = 0.195;
  const bh = 0.275;
  backShape.moveTo(-bw + 0.03, -bh);
  backShape.lineTo(bw - 0.03, -bh);
  backShape.quadraticCurveTo(bw, -bh, bw, -bh + 0.04);
  backShape.lineTo(bw * 0.92, bh - 0.06);
  backShape.quadraticCurveTo(bw * 0.85, bh, 0, bh + 0.035);
  backShape.quadraticCurveTo(-bw * 0.85, bh, -bw * 0.92, bh - 0.06);
  backShape.lineTo(-bw, -bh + 0.04);
  backShape.quadraticCurveTo(-bw, -bh, -bw + 0.03, -bh);

  const backrest = new THREE.ExtrudeGeometry(backShape, {
    depth: 0.045,
    bevelEnabled: true,
    bevelThickness: 0.016,
    bevelSize: 0.012,
    bevelSegments: 2,
  });
  backrest.rotateX(THREE.MathUtils.degToRad(14));
  backrest.translate(0, 0.68, 0.175);
  parts.push(backrest);

  const merged = mergeGeometries(parts, false);
  for (const p of parts) p.dispose();
  if (!merged) {
    return new THREE.BoxGeometry(0.4, 0.75, 0.4);
  }
  merged.computeVertexNormals();
  return merged;
}

/**
 * Legacy combined chair geometry helper (kept for backwards compatibility with unit tests).
 */
export function createTheatreSeatGeometry(): THREE.BufferGeometry {
  const frame = createTheatreSeatFrameGeometry();
  const pad = createTheatreSeatUpholsteryGeometry();
  const merged = mergeGeometries([frame, pad], false);
  frame.dispose();
  pad.dispose();
  if (!merged) return new THREE.BoxGeometry(0.46, 0.85, 0.46);
  merged.computeVertexNormals();
  return merged;
}

/**
 * Build realistic architectural auditorium elements (floor, tiered/curved seating risers,
 * stage platform with apron & footlight strip, balconies with railings, walkways, and walls)
 * strictly from the venue's actual PostgreSQL layout data.
 */
export function buildAuditoriumArchitecture(
  scene: THREE.Scene,
  viewer: EventVenueViewerData,
  activeLevelId: string | "all",
  activeSectionId: string,
  disposables: Array<{ dispose: () => void }>
): void {
  const layout = viewer.layout;
  if (!layout) return;

  const transform = layout.transform_json;
  const boundsW = Number(layout.bounds_json?.width_m ?? 40);
  const boundsD = Number(layout.bounds_json?.depth_m ?? 50);
  const isOutdoor = Boolean(viewer.venue_meta?.is_outdoor);

  // 1. Main Auditorium Floor / Ground
  const floorGeo = new THREE.PlaneGeometry(boundsW * 1.15, boundsD * 1.15);
  const floorMat = new THREE.MeshStandardMaterial({
    color: isOutdoor ? 0x3b4d36 : 0x22201e,
    roughness: isOutdoor ? 0.92 : 0.85,
    metalness: 0.05,
    side: THREE.DoubleSide,
  });
  const floorMesh = new THREE.Mesh(floorGeo, floorMat);
  floorMesh.rotation.x = -Math.PI / 2;
  floorMesh.position.y = -0.02;
  floorMesh.receiveShadow = true;
  scene.add(floorMesh);
  disposables.push(floorGeo, floorMat);

  // Subtle architectural enclosure walls for indoor halls
  if (!isOutdoor) {
    const wallMat = new THREE.MeshStandardMaterial({
      color: 0x1a1817,
      roughness: 0.9,
      metalness: 0.08,
    });
    const wallH = Math.max(10, ...viewer.levels.map((l) => (l.elevation_m || 0) + 5));
    const backWallGeo = new THREE.BoxGeometry(boundsW * 1.1, wallH, 0.4);
    const backWall = new THREE.Mesh(backWallGeo, wallMat);
    backWall.position.set(0, wallH / 2, boundsD * 0.55);
    scene.add(backWall);

    const sideWallGeo = new THREE.BoxGeometry(0.4, wallH, boundsD * 1.1);
    const leftWall = new THREE.Mesh(sideWallGeo, wallMat);
    leftWall.position.set(-boundsW * 0.55, wallH / 2, 0);
    const rightWall = new THREE.Mesh(sideWallGeo, wallMat);
    rightWall.position.set(boundsW * 0.55, wallH / 2, 0);
    scene.add(leftWall, rightWall);
    disposables.push(wallMat, backWallGeo, sideWallGeo);
  }

  // 2. Stage & Proscenium Architecture
  const visibleFeatures = viewer.spatial_features.filter(
    (f) => activeLevelId === "all" || !f.level_id || f.level_id === activeLevelId
  );
  const stageFeat = visibleFeatures.find((f) => f.feature_type === "stage");
  const stageTargetInfo = resolveStageTarget(viewer.spatial_features);
  const stageW = Number(stageFeat?.dimensions_json?.width_m ?? Math.min(18, boundsW * 0.48));
  const stageD = Number(stageFeat?.dimensions_json?.depth_m ?? 9);
  const stageH = Number(stageFeat?.dimensions_json?.height_m ?? 1.05);
  const stagePos = stageFeat
    ? canonicalToThree(stageFeat.x_m, stageFeat.y_m, stageFeat.z_m, transform)
    : canonicalToThree(stageTargetInfo.target.x, 0, stageTargetInfo.target.z, transform);

  const stageDeckGeo = new THREE.BoxGeometry(stageW, stageH, stageD);
  const stageDeckMat = new THREE.MeshStandardMaterial({
    color: 0x523724,
    roughness: 0.5,
    metalness: 0.08,
  });
  const stageDeck = new THREE.Mesh(stageDeckGeo, stageDeckMat);
  stageDeck.position.set(stagePos.x, stagePos.y + stageH / 2, stagePos.z);
  stageDeck.castShadow = true;
  stageDeck.receiveShadow = true;
  scene.add(stageDeck);
  disposables.push(stageDeckGeo, stageDeckMat);

  // Curved Stage Apron Lip facing the auditorium (+Z)
  const apronRadius = stageW * 0.45;
  const apronGeo = new THREE.CylinderGeometry(apronRadius, apronRadius, stageH, 32, 1, false, -Math.PI / 2, Math.PI);
  const apronMat = new THREE.MeshStandardMaterial({ color: 0x35281f, roughness: 0.5 });
  const apronMesh = new THREE.Mesh(apronGeo, apronMat);
  apronMesh.scale.set(1, 1, 0.24);
  apronMesh.position.set(stagePos.x, stagePos.y + stageH / 2, stagePos.z + stageD / 2);
  apronMesh.receiveShadow = true;
  scene.add(apronMesh);
  disposables.push(apronGeo, apronMat);

  // Warm Stage Edge Footlight Strip
  const footGeo = new THREE.BoxGeometry(stageW * 0.92, 0.05, 0.08);
  const footMat = new THREE.MeshStandardMaterial({
    color: 0xf59e0b,
    emissive: 0xd97706,
    emissiveIntensity: 0.75,
  });
  const footStrip = new THREE.Mesh(footGeo, footMat);
  footStrip.position.set(stagePos.x, stagePos.y + stageH + 0.02, stagePos.z + stageD / 2 - 0.06);
  scene.add(footStrip);
  disposables.push(footGeo, footMat);

  // Proscenium Arch, Curtains, Lighting Truss & Backdrop
  // Render stage backdrop, side wings, and lighting truss for all concert/amphitheater stages
  const backdropGeo = new THREE.BoxGeometry(stageW + 2.4, 5.8, 0.35);
  const backdropMat = new THREE.MeshStandardMaterial({ color: 0x261d1a, roughness: 0.85 });
  const backdrop = new THREE.Mesh(backdropGeo, backdropMat);
  backdrop.position.set(stagePos.x, stagePos.y + stageH + 2.9, stagePos.z - stageD / 2 - 0.18);
  scene.add(backdrop);

  const archMat = new THREE.MeshStandardMaterial({ color: 0x26201c, roughness: 0.72, metalness: 0.15 });
  const pillarGeo = new THREE.BoxGeometry(0.85, 6.2, 0.85);
  const leftPillar = new THREE.Mesh(pillarGeo, archMat);
  leftPillar.position.set(stagePos.x - stageW / 2 - 0.4, stagePos.y + stageH + 3.1, stagePos.z + stageD / 2 - 0.4);
  const rightPillar = new THREE.Mesh(pillarGeo, archMat);
  rightPillar.position.set(stagePos.x + stageW / 2 + 0.4, stagePos.y + stageH + 3.1, stagePos.z + stageD / 2 - 0.4);
  const headerGeo = new THREE.BoxGeometry(stageW + 1.8, 0.75, 0.85);
  const header = new THREE.Mesh(headerGeo, archMat);
  header.position.set(stagePos.x, stagePos.y + stageH + 6.0, stagePos.z + stageD / 2 - 0.4);
  scene.add(leftPillar, rightPillar, header);

  const curtainMat = new THREE.MeshStandardMaterial({ color: 0x6b1d24, roughness: 0.92 });
  const curtainGeo = new THREE.BoxGeometry(1.4, 5.4, 0.28);
  const leftCurtain = new THREE.Mesh(curtainGeo, curtainMat);
  leftCurtain.position.set(stagePos.x - stageW / 2 + 0.7, stagePos.y + stageH + 2.7, stagePos.z + stageD / 2 - 0.85);
  const rightCurtain = new THREE.Mesh(curtainGeo, curtainMat);
  rightCurtain.position.set(stagePos.x + stageW / 2 - 0.7, stagePos.y + stageH + 2.7, stagePos.z + stageD / 2 - 0.85);
  scene.add(leftCurtain, rightCurtain);

  const trussGeo = new THREE.BoxGeometry(stageW * 0.88, 0.22, 0.22);
  const trussMat = new THREE.MeshStandardMaterial({ color: 0x52525b, metalness: 0.75, roughness: 0.3 });
  const truss = new THREE.Mesh(trussGeo, trussMat);
  truss.position.set(stagePos.x, stagePos.y + stageH + 5.1, stagePos.z + 0.4);
  scene.add(truss);

  const stageSpot = new THREE.SpotLight(0xffe4b5, 2.4, 32, Math.PI / 4, 0.45, 1.2);
  stageSpot.position.set(stagePos.x, stagePos.y + stageH + 5.0, stagePos.z + 2.2);
  stageSpot.target.position.set(stagePos.x, stagePos.y + stageH, stagePos.z);
  scene.add(stageSpot, stageSpot.target);

  disposables.push(
    backdropGeo,
    backdropMat,
    archMat,
    pillarGeo,
    headerGeo,
    curtainMat,
    curtainGeo,
    trussGeo,
    trussMat
  );

  if (!isOutdoor) {
    // Acoustic Side Wall Pilasters for indoor halls
    const pilasterGeo = new THREE.BoxGeometry(0.35, 7.5, 0.65);
    const pilasterMat = new THREE.MeshStandardMaterial({ color: 0x2c2520, roughness: 0.82 });
    for (let pz = -boundsD * 0.35; pz <= boundsD * 0.35; pz += 6.0) {
      const pL = new THREE.Mesh(pilasterGeo, pilasterMat);
      pL.position.set(-boundsW * 0.53, 3.75, pz);
      const pR = new THREE.Mesh(pilasterGeo, pilasterMat);
      pR.position.set(boundsW * 0.53, 3.75, pz);
      scene.add(pL, pR);
    }
    disposables.push(pilasterGeo, pilasterMat);
  }

  // Carpeted Center Aisle Runner (for multi-seat reserved auditoriums)
  if (viewer.seats.length >= 20) {
    const aisleRunnerGeo = new THREE.BoxGeometry(1.4, 0.02, boundsD * 0.58);
    const aisleRunnerMat = new THREE.MeshStandardMaterial({ color: 0x4a2024, roughness: 0.95 });
    const aisleRunner = new THREE.Mesh(aisleRunnerGeo, aisleRunnerMat);
    aisleRunner.position.set(0, 0.005, 1.0);
    aisleRunner.receiveShadow = true;
    scene.add(aisleRunner);
    disposables.push(aisleRunnerGeo, aisleRunnerMat);
  }

  // Other Spatial Features (Entrances, Exits, Accessible Facilities, Obstructions)
  for (const feat of visibleFeatures) {
    if (feat.feature_type === "stage") continue;
    const w = Number(feat.dimensions_json?.width_m ?? 1.6);
    const d = Number(feat.dimensions_json?.depth_m ?? 1.2);
    const h = Number(feat.dimensions_json?.height_m ?? (feat.feature_type === "obstruction" ? 3.2 : 0.45));
    const color =
      feat.feature_type === "entrance"
        ? 0x10b981
        : feat.feature_type === "exit"
        ? 0xef4444
        : feat.feature_type === "accessible_facility"
        ? 0x3b82f6
        : 0x6b7280;
    const geo =
      feat.feature_type === "obstruction"
        ? new THREE.CylinderGeometry(Math.min(w, d) * 0.45, Math.min(w, d) * 0.5, h, 16)
        : new THREE.BoxGeometry(w, h, d);
    const mat = new THREE.MeshStandardMaterial({ color, roughness: 0.65 });
    const mesh = new THREE.Mesh(geo, mat);
    const pos = canonicalToThree(feat.x_m, feat.y_m + h / 2, feat.z_m, transform);
    mesh.position.set(pos.x, pos.y, pos.z);
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    scene.add(mesh);
    disposables.push(geo, mat);
  }

  // 3. Balcony Levels & Safety Railings (sized from actual elevated sections/seats so lower tiers remain uncovered)
  for (const lvl of viewer.levels) {
    if (lvl.elevation_m > 0.05) {
      const lvlSectionIds = new Set(
        viewer.sections.filter((s) => s.level_id === lvl.id).map((s) => s.id)
      );
      const lvlSeats = viewer.seats.filter((s) => lvlSectionIds.has(s.section_id));
      let minX = -boundsW * 0.3;
      let maxX = boundsW * 0.3;
      let minZ = boundsD * 0.16;
      let maxZ = boundsD * 0.32;
      if (lvlSeats.length > 0) {
        minX = Math.min(...lvlSeats.map((s) => s.x_m)) - 1.2;
        maxX = Math.max(...lvlSeats.map((s) => s.x_m)) + 1.2;
        minZ = Math.min(...lvlSeats.map((s) => s.z_m)) - 0.9;
        maxZ = Math.max(...lvlSeats.map((s) => s.z_m)) + 1.1;
      }
      const balW = Math.max(8, maxX - minX);
      const balD = Math.max(4, maxZ - minZ);
      const centerX = (minX + maxX) / 2;
      const centerZ = (minZ + maxZ) / 2;

      const slabGeo = new THREE.BoxGeometry(balW, 0.24, balD);
      const slabMat = new THREE.MeshStandardMaterial({
        color: 0x2c2926,
        roughness: 0.75,
        metalness: 0.15,
      });
      const slab = new THREE.Mesh(slabGeo, slabMat);
      const p = canonicalToThree(centerX, lvl.elevation_m - 0.12, centerZ, transform);
      slab.position.set(p.x, p.y, p.z);
      slab.castShadow = true;
      slab.receiveShadow = true;
      scene.add(slab);

      // Front Brass/Glass Railing
      const railGeo = new THREE.BoxGeometry(balW, 0.75, 0.05);
      const railMat = new THREE.MeshStandardMaterial({
        color: 0xd4a373,
        transparent: true,
        opacity: 0.45,
        metalness: 0.4,
        roughness: 0.3,
      });
      const rail = new THREE.Mesh(railGeo, railMat);
      rail.position.set(p.x, p.y + 0.48, p.z - balD / 2 + 0.04);
      scene.add(rail);
      disposables.push(slabGeo, slabMat, railGeo, railMat);
    }
  }

  // 4. Curved & Tiered Seating Risers Derived from Actual Rows & Seats
  const visibleSections = viewer.sections.filter(
    (s) => activeLevelId === "all" || !s.level_id || s.level_id === activeLevelId
  );
  const visibleSectionIds = new Set(visibleSections.map((s) => s.id));
  const rowMap = new Map<string, VenueSeatingRow>();
  for (const r of viewer.rows) {
    rowMap.set(r.id, r);
  }

  // Group seats by (section_id + row_id) to build exact tiered risers under actual rows
  const seatsByRowKey = new Map<string, VenueSeat[]>();
  for (const s of viewer.seats) {
    if (!visibleSectionIds.has(s.section_id)) continue;
    const key = `${s.section_id}::${s.row_id}`;
    const arr = seatsByRowKey.get(key) || [];
    arr.push(s);
    seatsByRowKey.set(key, arr);
  }

  const riserMatDefault = new THREE.MeshStandardMaterial({ color: 0x332e2a, roughness: 0.85 });
  const riserMatActive = new THREE.MeshStandardMaterial({ color: 0x4b3529, roughness: 0.8 });
  disposables.push(riserMatDefault, riserMatActive);

  for (const [, rowSeats] of seatsByRowKey.entries()) {
    if (rowSeats.length === 0) continue;
    const sorted = [...rowSeats].sort((a, b) => a.x_m - b.x_m);
    const secId = sorted[0].section_id;
    const isActiveSec = secId === activeSectionId;
    const mat = isActiveSec ? riserMatActive : riserMatDefault;

    if (sorted.length === 1) {
      const p = canonicalToThree(sorted[0].x_m, sorted[0].y_m, sorted[0].z_m, transform);
      const geo = new THREE.BoxGeometry(0.9, Math.max(0.18, sorted[0].y_m + 0.18), 0.95);
      const mesh = new THREE.Mesh(geo, mat);
      mesh.position.set(p.x, p.y - 0.09, p.z);
      mesh.receiveShadow = true;
      scene.add(mesh);
      disposables.push(geo);
      continue;
    }

    // Build segmented curved or straight riser following actual seat positions
    for (let i = 0; i < sorted.length - 1; i++) {
      const a = canonicalToThree(sorted[i].x_m, sorted[i].y_m, sorted[i].z_m, transform);
      const b = canonicalToThree(sorted[i + 1].x_m, sorted[i + 1].y_m, sorted[i + 1].z_m, transform);
      const segDx = b.x - a.x;
      const segDz = b.z - a.z;
      const segLen = Math.hypot(segDx, segDz);
      if (segLen < 0.05 || segLen > 1.75) continue; // Skip center & side aisle gaps to keep walkways visibly clear!
      const riserH = Math.max(0.16, (a.y + b.y) * 0.5 > 0.1 ? 0.24 : 0.14);
      const segGeo = new THREE.BoxGeometry(segLen + 0.42, riserH, 0.96);
      const segMesh = new THREE.Mesh(segGeo, mat);
      segMesh.position.set((a.x + b.x) / 2, (a.y + b.y) / 2 - riserH / 2, (a.z + b.z) / 2);
      segMesh.rotation.y = -Math.atan2(segDz, segDx);
      segMesh.receiveShadow = true;
      scene.add(segMesh);
      disposables.push(segGeo);
    }
  }

  // 5. General Admission Zones (distinct softly lit floor zones)
  for (const zone of viewer.zones.filter((z) => visibleSectionIds.has(z.section_id))) {
    const w = Number(zone.dimensions_json?.width_m ?? 6);
    const d = Number(zone.dimensions_json?.depth_m ?? 4);
    const geo = new THREE.BoxGeometry(w, 0.12, d);
    const mat = new THREE.MeshStandardMaterial({
      color: 0x059669,
      transparent: true,
      opacity: 0.38,
      roughness: 0.7,
    });
    const mesh = new THREE.Mesh(geo, mat);
    const pos = canonicalToThree(
      Number(zone.position_json?.x ?? 0),
      Number(zone.position_json?.y ?? 0) + 0.06,
      Number(zone.position_json?.z ?? 0),
      transform
    );
    mesh.position.set(pos.x, pos.y, pos.z);
    mesh.receiveShadow = true;
    scene.add(mesh);
    disposables.push(geo, mat);
  }
}
