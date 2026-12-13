import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import { EventVenueViewerData, VenueSeatingRow, VenueSeat } from "@/types";
import { canonicalToThree, resolveStageTarget } from "./spatial3d";
import { buildEnvironmentArchitecture, VenueEnvironmentType } from "./venueEnvironment";

/**
 * Build the dark metallic structural frame of a theatre chair (floor plate, slender
 * pedestal leg, under-seat bracket, armrest stanchions/caps, and rear backrest shell)
 * centered at (0, 0, 0) facing -Z in Three.js local space.
 */
export type SeatTierClass = "vip" | "premium" | "standard" | "economy";

export function normalizeSeatTier(tierLabel?: string | null): SeatTierClass {
  const key = (tierLabel || "").trim().toLowerCase();
  if (key.includes("vip") || key.includes("gold") || key.includes("royal") || key.includes("platinum")) {
    return "vip";
  }
  if (key.includes("premium") || key.includes("silver") || key.includes("dress") || key.includes("front")) {
    return "premium";
  }
  if (key.includes("economy") || key.includes("bronze") || key.includes("balcony") || key.includes("rear")) {
    return "economy";
  }
  return "standard";
}

/**
 * Build the metallic/timber structural frame of a theatre chair (floor plate, slender
 * pedestal leg, under-seat bracket, armrest stanchions/caps, and rear backrest shell)
 * centered at (0, 0, 0) facing -Z in Three.js local space.
 */
export function createTheatreSeatFrameGeometry(tier: SeatTierClass = "standard"): THREE.BufferGeometry {
  const parts: THREE.BufferGeometry[] = [];
  const widthScale = tier === "vip" ? 1.14 : tier === "premium" ? 1.06 : tier === "economy" ? 0.92 : 1.0;
  const heightScale = tier === "vip" ? 1.1 : tier === "premium" ? 1.05 : tier === "economy" ? 0.92 : 1.0;

  // Floor mounting disc
  const floorPlate = new THREE.CylinderGeometry(0.11, 0.13, 0.025, 12);
  floorPlate.translate(0, 0.0125, 0.02);
  parts.push(floorPlate);

  // Slender central pedestal leg (leaves clear open space under the seat pan)
  const pedestal = new THREE.CylinderGeometry(0.036, 0.048, 0.31, 10);
  pedestal.translate(0, 0.17, 0.02);
  parts.push(pedestal);

  // Under-seat support bracket
  const bracket = new THREE.BoxGeometry(0.32 * widthScale, 0.03, 0.24);
  bracket.translate(0, 0.33, 0.01);
  parts.push(bracket);

  // Outer rear backrest shell (gives crisp two-tone contrast from behind)
  const shell = new THREE.BoxGeometry(0.41 * widthScale, 0.56 * heightScale, 0.025);
  shell.rotateX(THREE.MathUtils.degToRad(14));
  shell.translate(0, 0.67 * heightScale, 0.215);
  parts.push(shell);

  // Left & Right Armrest stanchions & sculpted arm pads (wider padded consoles on VIP/Premium)
  const armWidth = tier === "vip" ? 0.072 : tier === "premium" ? 0.06 : 0.048;
  for (const side of [-1, 1]) {
    const post = new THREE.CylinderGeometry(0.018, 0.022, 0.21, 8);
    post.translate(side * 0.235 * widthScale, 0.42, 0.07);
    parts.push(post);

    const arm = new THREE.BoxGeometry(armWidth, tier === "vip" ? 0.046 : 0.035, tier === "vip" ? 0.38 : 0.34);
    arm.translate(side * 0.235 * widthScale, 0.535, 0.0);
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
export function createTheatreSeatUpholsteryGeometry(tier: SeatTierClass = "standard"): THREE.BufferGeometry {
  const parts: THREE.BufferGeometry[] = [];
  const widthScale = tier === "vip" ? 1.14 : tier === "premium" ? 1.06 : tier === "economy" ? 0.92 : 1.0;
  const heightScale = tier === "vip" ? 1.1 : tier === "premium" ? 1.05 : tier === "economy" ? 0.92 : 1.0;

  // Contoured, slender seat cushion with rounded front waterfall edge
  const cushionShape = new THREE.Shape();
  const cw = 0.195 * widthScale;
  const cd = tier === "vip" ? 0.205 : 0.185;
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
    depth: tier === "vip" ? 0.082 : 0.065,
    bevelEnabled: true,
    bevelThickness: 0.018,
    bevelSize: 0.015,
    bevelSegments: 2,
  });
  cushion.rotateX(Math.PI / 2);
  cushion.translate(0, tier === "vip" ? 0.425 : 0.41, -0.02);
  parts.push(cushion);

  // Tall, slender, reclined ergonomic backrest pad with arched headrest
  const backShape = new THREE.Shape();
  const bw = 0.195 * widthScale;
  const bh = 0.275 * heightScale;
  backShape.moveTo(-bw + 0.03, -bh);
  backShape.lineTo(bw - 0.03, -bh);
  backShape.quadraticCurveTo(bw, -bh, bw, -bh + 0.04);
  backShape.lineTo(bw * 0.92, bh - 0.06);
  backShape.quadraticCurveTo(bw * 0.85, bh, 0, bh + 0.035);
  backShape.quadraticCurveTo(-bw * 0.85, bh, -bw * 0.92, bh - 0.06);
  backShape.lineTo(-bw, -bh + 0.04);
  backShape.quadraticCurveTo(-bw, -bh, -bw + 0.03, -bh);

  const backrest = new THREE.ExtrudeGeometry(backShape, {
    depth: tier === "vip" ? 0.06 : 0.045,
    bevelEnabled: true,
    bevelThickness: 0.016,
    bevelSize: 0.012,
    bevelSegments: 2,
  });
  backrest.rotateX(THREE.MathUtils.degToRad(14));
  backrest.translate(0, 0.68 * heightScale, 0.175);
  parts.push(backrest);

  // Plush headrest pillow bolster for VIP & Premium seats
  if (tier === "vip" || tier === "premium") {
    const bolster = new THREE.BoxGeometry(bw * 1.45, 0.11, 0.055);
    bolster.rotateX(THREE.MathUtils.degToRad(14));
    bolster.translate(0, 0.68 * heightScale + bh * 0.78, 0.155);
    parts.push(bolster);
  }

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
): VenueEnvironmentType {
  const layout = viewer.layout;
  const envType = buildEnvironmentArchitecture(scene, viewer, activeLevelId, activeSectionId, disposables);
  if (!layout) return envType;

  const transform = layout.transform_json;
  const visibleFeatures = viewer.spatial_features.filter(
    (f) => activeLevelId === "all" || !f.level_id || f.level_id === activeLevelId
  );

  // Other Spatial Features (Entrances, Exits, Accessible Facilities, Obstructions)
  for (const feat of visibleFeatures) {
    if (feat.feature_type === "stage") continue;
    const w = Number(feat.dimensions_json?.width_m ?? 1.6);
    const d = Number(feat.dimensions_json?.depth_m ?? 1.2);
    const h = Number(feat.dimensions_json?.height_m ?? (feat.feature_type === "obstruction" ? 3.2 : 0.45));
    if (feat.feature_type === "accessible_facility") {
      // Subtle low-profile ADA wheelchair bay floor pad with muted blue border strip
      const bayGeo = new THREE.BoxGeometry(w, 0.05, d);
      const bayMat = new THREE.MeshStandardMaterial({ color: 0x1e3a5f, roughness: 0.75, metalness: 0.1 });
      const bay = new THREE.Mesh(bayGeo, bayMat);
      const pos = canonicalToThree(feat.x_m, feat.y_m + 0.025, feat.z_m, transform);
      bay.position.set(pos.x, pos.y, pos.z);
      bay.receiveShadow = true;
      scene.add(bay);
      disposables.push(bayGeo, bayMat);
    } else if (feat.feature_type === "entrance" || feat.feature_type === "exit") {
      // Low-profile threshold mat + subtle illuminated doorway sign strip (not a giant colored block)
      const matGeo = new THREE.BoxGeometry(w, 0.04, d);
      const matMat = new THREE.MeshStandardMaterial({ color: 0x2d2a2e, roughness: 0.9 });
      const signGeo = new THREE.BoxGeometry(Math.min(w, 1.4), 0.18, 0.12);
      const signMat = new THREE.MeshStandardMaterial({
        color: feat.feature_type === "exit" ? 0x991b1b : 0x065f46,
        emissive: feat.feature_type === "exit" ? 0xdc2626 : 0x059669,
        emissiveIntensity: 0.55,
      });
      const matMesh = new THREE.Mesh(matGeo, matMat);
      const signMesh = new THREE.Mesh(signGeo, signMat);
      const pos = canonicalToThree(feat.x_m, feat.y_m, feat.z_m, transform);
      matMesh.position.set(pos.x, pos.y + 0.02, pos.z);
      signMesh.position.set(pos.x, pos.y + 2.2, pos.z);
      scene.add(matMesh, signMesh);
      disposables.push(matGeo, matMat, signGeo, signMat);
    } else {
      const geo = new THREE.CylinderGeometry(Math.min(w, d) * 0.38, Math.min(w, d) * 0.44, h, 18);
      const mat = new THREE.MeshStandardMaterial({ color: 0x4b464c, roughness: 0.7, metalness: 0.1 });
      const mesh = new THREE.Mesh(geo, mat);
      const pos = canonicalToThree(feat.x_m, feat.y_m + h / 2, feat.z_m, transform);
      mesh.position.set(pos.x, pos.y, pos.z);
      mesh.castShadow = true;
      mesh.receiveShadow = true;
      scene.add(mesh);
      disposables.push(geo, mat);
    }
  }

  // 3. Curved & Tiered Seating Risers Derived from Actual Rows & Seats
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
      if (p.y > 0.04) {
        const riserH = p.y;
        const geo = new THREE.BoxGeometry(0.9, riserH, 0.96);
        const mesh = new THREE.Mesh(geo, mat);
        mesh.position.set(p.x, riserH / 2, p.z);
        mesh.receiveShadow = true;
        mesh.castShadow = true;
        scene.add(mesh);
        disposables.push(geo);
      }
      continue;
    }

    // Build solid grounded stepped terrace risers from floor (y=0) up to exact seat elevation (topY)
    for (let i = 0; i < sorted.length - 1; i++) {
      const a = canonicalToThree(sorted[i].x_m, sorted[i].y_m, sorted[i].z_m, transform);
      const b = canonicalToThree(sorted[i + 1].x_m, sorted[i + 1].y_m, sorted[i + 1].z_m, transform);
      const segDx = b.x - a.x;
      const segDz = b.z - a.z;
      const segLen = Math.hypot(segDx, segDz);
      if (segLen < 0.05 || segLen > 1.75) continue; // Skip center & side aisle gaps to keep walkways visibly clear!
      const topY = (a.y + b.y) * 0.5;
      if (topY <= 0.04) continue; // Ground-level seats rest directly on the main venue floor (y=0)
      const riserH = topY;
      const segGeo = new THREE.BoxGeometry(segLen + 0.42, riserH, 0.96);
      const segMesh = new THREE.Mesh(segGeo, mat);
      segMesh.position.set((a.x + b.x) / 2, riserH / 2, (a.z + b.z) / 2);
      segMesh.rotation.y = -Math.atan2(segDz, segDx);
      segMesh.receiveShadow = true;
      segMesh.castShadow = true;
      scene.add(segMesh);
      disposables.push(segGeo);
    }
  }

  return envType;
}
