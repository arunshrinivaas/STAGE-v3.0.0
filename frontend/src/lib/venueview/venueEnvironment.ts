import * as THREE from "three";
import { EventVenueViewerData, VenueZone } from "@/types";
import { canonicalToThree, resolveStageTarget } from "./spatial3d";
import {
  addAtmosphericSkyDome,
  createGrassTexture,
  createStageLedTexture,
  createStageWoodTexture,
  createStonePaverTexture,
} from "./proceduralTextures";

export type VenueEnvironmentType =
  | "indoor_theatre"
  | "cinema_auditorium"
  | "outdoor_stadium"
  | "open_air_amphitheatre"
  | "outdoor_concert_ground"
  | "community_space";

export interface EnvironmentSceneConfig {
  envType: VenueEnvironmentType;
  label: string;
  isOutdoor: boolean;
  skyColor: number;
  fogColor: number;
  fogNear: number;
  fogFar: number;
  ambientColor: number;
  ambientIntensity: number;
  keyLightColor: number;
  keyLightIntensity: number;
  fillLightColor: number;
  fillLightIntensity: number;
  groundColor: number;
}

export interface AdaptiveLayoutConfig {
  venueType?: string | null;
  isOutdoor?: boolean | null;
  capacity: number;
  stageWidthM?: number;
  stageDepthM?: number;
  hasStandingPit?: boolean;
  eventModel?: "model_1_commercial" | "model_2_open_talent" | "model_3_cause_driven" | string;
  basePrice?: number;
}

export interface GeneratedSeatSpec {
  id: string;
  sectionCode: string;
  rowLabel: string;
  seatNumber: number;
  x_m: number;
  y_m: number;
  z_m: number;
  yawDeg: number;
  tier: "VIP" | "Premium" | "Standard" | "Economy";
  isAccessible: boolean;
}

export interface GeneratedZoneSpec {
  id: string;
  name: string;
  zoneType: "standing_pit" | "ga_lawn" | "balcony_standing";
  x_m: number;
  y_m: number;
  z_m: number;
  width_m: number;
  depth_m: number;
  capacity: number;
  tier: "Standing" | "Standard" | "Economy";
}

export interface GeneratedSectionSpec {
  code: string;
  name: string;
  levelIndex: number;
  levelName: string;
  tier: "VIP" | "Premium" | "Standard" | "Economy" | "Standing";
  admissionType: "assigned" | "open_seating" | "standing";
  unitPrice: number;
  capacity: number;
}

export interface AdaptiveLayoutPlan {
  envType: VenueEnvironmentType;
  stage: { x_m: number; y_m: number; z_m: number; width_m: number; depth_m: number; height_m: number };
  sections: GeneratedSectionSpec[];
  zones: GeneratedZoneSpec[];
  seats: GeneratedSeatSpec[];
  sightlineVerified: boolean;
}

export function classifyVenueEnvironment(
  viewer: Pick<EventVenueViewerData, "venue_meta" | "levels" | "sections" | "zones" | "seats">
): VenueEnvironmentType {
  const rawType = (viewer.venue_meta?.venue_type || "").trim().toLowerCase();
  const isOutdoor = Boolean(viewer.venue_meta?.is_outdoor);
  const levelCount = viewer.levels?.length || 0;
  const seatCount = viewer.seats?.length || 0;
  const zoneCount = viewer.zones?.length || 0;

  if (rawType.includes("cinema") || rawType.includes("movie") || rawType.includes("screen")) {
    return "cinema_auditorium";
  }
  if (rawType.includes("stadium") || rawType.includes("arena")) {
    return isOutdoor || !rawType.includes("indoor") ? "outdoor_stadium" : "indoor_theatre";
  }
  if (rawType.includes("amphitheatre") || rawType.includes("amphitheater")) {
    return "open_air_amphitheatre";
  }
  if (
    rawType.includes("concert_ground") ||
    rawType.includes("festival") ||
    rawType.includes("ground") ||
    rawType.includes("park") ||
    rawType.includes("lawn")
  ) {
    return "outdoor_concert_ground";
  }
  if (
    rawType.includes("community") ||
    rawType.includes("hall") ||
    rawType.includes("studio") ||
    rawType.includes("blackbox") ||
    rawType.includes("club")
  ) {
    return "community_space";
  }
  if (rawType.includes("theatre") || rawType.includes("theater") || rawType.includes("auditorium")) {
    return "indoor_theatre";
  }

  if (isOutdoor) {
    if (levelCount >= 2 || seatCount >= 240) return "outdoor_stadium";
    if (zoneCount > 0 && seatCount > 0) return "open_air_amphitheatre";
    return "outdoor_concert_ground";
  }

  if (levelCount >= 2 || seatCount >= 100) return "indoor_theatre";
  if (seatCount > 0 && zoneCount === 0) return "cinema_auditorium";
  return "community_space";
}

export function getEnvironmentSceneConfig(envType: VenueEnvironmentType): EnvironmentSceneConfig {
  switch (envType) {
    case "cinema_auditorium":
      return {
        envType,
        label: "Cinema Auditorium",
        isOutdoor: false,
        skyColor: 0x161820,
        fogColor: 0x161820,
        fogNear: 42,
        fogFar: 110,
        ambientColor: 0xe2e8f0,
        ambientIntensity: 0.95,
        keyLightColor: 0xf8fafc,
        keyLightIntensity: 1.35,
        fillLightColor: 0x94a3b8,
        fillLightIntensity: 0.75,
        groundColor: 0x1e2028,
      };
    case "outdoor_stadium":
      return {
        envType,
        label: "Outdoor Stadium",
        isOutdoor: true,
        skyColor: 0xcbe0f5,
        fogColor: 0xcbe0f5,
        fogNear: 95,
        fogFar: 260,
        ambientColor: 0xffffff,
        ambientIntensity: 1.15,
        keyLightColor: 0xfffbeb,
        keyLightIntensity: 1.65,
        fillLightColor: 0xbae6fd,
        fillLightIntensity: 0.8,
        groundColor: 0x2d5a3c,
      };
    case "open_air_amphitheatre":
      return {
        envType,
        label: "Open-Air Amphitheatre",
        isOutdoor: true,
        skyColor: 0x93b5d6,
        fogColor: 0x93b5d6,
        fogNear: 75,
        fogFar: 210,
        ambientColor: 0xfffbeb,
        ambientIntensity: 1.05,
        keyLightColor: 0xfef3c7,
        keyLightIntensity: 1.55,
        fillLightColor: 0xbfdbfe,
        fillLightIntensity: 0.75,
        groundColor: 0x3b4d3b,
      };
    case "outdoor_concert_ground":
      return {
        envType,
        label: "Outdoor Concert Ground",
        isOutdoor: true,
        skyColor: 0x1e293b,
        fogColor: 0x1e293b,
        fogNear: 70,
        fogFar: 210,
        ambientColor: 0xe0f2fe,
        ambientIntensity: 0.95,
        keyLightColor: 0xfef08a,
        keyLightIntensity: 1.5,
        fillLightColor: 0x818cf8,
        fillLightIntensity: 0.8,
        groundColor: 0x253b2b,
      };
    case "community_space":
      return {
        envType,
        label: "Community Performance Space",
        isOutdoor: false,
        skyColor: 0x262220,
        fogColor: 0x262220,
        fogNear: 40,
        fogFar: 105,
        ambientColor: 0xfff7ed,
        ambientIntensity: 1.05,
        keyLightColor: 0xfffbeb,
        keyLightIntensity: 1.4,
        fillLightColor: 0xfde68a,
        fillLightIntensity: 0.7,
        groundColor: 0x3d2e22,
      };
    case "indoor_theatre":
    default:
      return {
        envType: "indoor_theatre",
        label: "Indoor Theatre / Auditorium",
        isOutdoor: false,
        skyColor: 0x1f1a1d,
        fogColor: 0x1f1a1d,
        fogNear: 48,
        fogFar: 130,
        ambientColor: 0xfff3e0,
        ambientIntensity: 1.05,
        keyLightColor: 0xfff8eb,
        keyLightIntensity: 1.45,
        fillLightColor: 0xc7d2fe,
        fillLightIntensity: 0.75,
        groundColor: 0x2b2124,
      };
  }
}

export function generateAdaptiveVenueLayoutPlan(config: AdaptiveLayoutConfig): AdaptiveLayoutPlan {
  const capacity = Math.max(12, Math.floor(config.capacity || 60));
  const isOutdoor = Boolean(config.isOutdoor);
  const envType = classifyVenueEnvironment({
    venue_meta: { venue_id: "adaptive", venue_type: config.venueType || undefined, is_outdoor: isOutdoor },
    levels:
      capacity >= 180
        ? [
            { id: "l1", layout_version_id: "", name: "Main", level_index: 0, elevation_m: 0, bounds_json: {}, created_at: "" },
            { id: "l2", layout_version_id: "", name: "Upper", level_index: 1, elevation_m: 4, bounds_json: {}, created_at: "" },
          ]
        : [
            { id: "l1", layout_version_id: "", name: "Main", level_index: 0, elevation_m: 0, bounds_json: {}, created_at: "" },
          ],
    sections: [],
    zones: config.hasStandingPit
      ? [
          {
            id: "z1",
            layout_version_id: "",
            section_id: "s1",
            name: "Standing Pit",
            zone_type: "standing",
            capacity: 40,
            area_sqm: 30,
            position_json: { x: 0, y: 0, z: 4 },
            dimensions_json: { width_m: 10, depth_m: 3 },
            is_accessible: true,
            is_active: true,
            created_at: "",
          },
        ]
      : [],
    seats: Array.from({ length: Math.min(capacity, 260) }, (_, i) => ({
      id: `s-${i}`,
      layout_version_id: "",
      section_id: "s1",
      row_id: "r1",
      seat_number: i + 1,
      seat_label: `A${i + 1}`,
      seat_code: `A-${i + 1}`,
      x_m: 0,
      y_m: 0,
      z_m: 6,
      yaw_deg: 0,
      pitch_deg: 0,
      is_accessible: false,
      restricted_view: false,
      is_active: true,
      created_at: "",
    })),
  });

  const isFreeModel =
    config.eventModel === "model_2_open_talent" || config.eventModel === "model_3_cause_driven";
  const basePrice = isFreeModel ? 0 : Math.max(100, config.basePrice ?? 500);

  const stageWidth = config.stageWidthM ?? (envType === "outdoor_stadium" || envType === "outdoor_concert_ground" ? 18 : 12);
  const stageDepth = config.stageDepthM ?? (envType === "cinema_auditorium" ? 2.5 : 6.5);
  const stageHeight = envType === "cinema_auditorium" ? 0.6 : envType === "community_space" ? 0.45 : 1.15;
  const stage = { x_m: 0, y_m: stageHeight, z_m: -6, width_m: stageWidth, depth_m: stageDepth, height_m: stageHeight };

  const includeStandingPit =
    Boolean(config.hasStandingPit) ||
    envType === "outdoor_concert_ground" ||
    (envType === "open_air_amphitheatre" && capacity >= 80);

  const zones: GeneratedZoneSpec[] = [];
  const sections: GeneratedSectionSpec[] = [];
  const seats: GeneratedSeatSpec[] = [];

  let standingCapacity = 0;
  let seatStartZ = 1.5;

  if (includeStandingPit) {
    standingCapacity =
      envType === "outdoor_concert_ground"
        ? Math.max(20, Math.round(capacity * 0.45))
        : Math.max(15, Math.round(capacity * 0.25));
    zones.push({
      id: "zone-front-pit",
      name: "Front Standing Pit",
      zoneType: "standing_pit",
      x_m: 0,
      y_m: 0,
      z_m: 0.8,
      width_m: stageWidth * 0.88,
      depth_m: 4.2,
      capacity: standingCapacity,
      tier: "Standing",
    });
    sections.push({
      code: "PIT",
      name: "Front Standing Pit",
      levelIndex: 0,
      levelName: isOutdoor ? "Ground Field" : "Main Floor",
      tier: "Standing",
      admissionType: "standing",
      unitPrice: isFreeModel ? 0 : Math.round(basePrice * 1.15),
      capacity: standingCapacity,
    });
    seatStartZ = 5.4;
  }

  const seatedTarget = Math.max(12, capacity - standingCapacity);
  const seatsPerRow = envType === "outdoor_stadium" ? 20 : envType === "cinema_auditorium" ? 14 : 12;
  const totalRows = Math.max(2, Math.ceil(seatedTarget / seatsPerRow));
  const rowStepZ = envType === "cinema_auditorium" ? 1.18 : 1.05;
  const rowRiseY = envType === "cinema_auditorium" ? 0.3 : envType === "open_air_amphitheatre" ? 0.26 : 0.2;
  // Ensure seated rows behind a standing pit start above standing eye height (1.65m)
  const initialSeatY = includeStandingPit ? 1.85 : envType === "community_space" ? 0.0 : 0.15;

  const hasBalcony = (envType === "indoor_theatre" || envType === "outdoor_stadium") && totalRows >= 6;
  const mainRows = hasBalcony ? Math.ceil(totalRows * 0.68) : totalRows;

  const tiersForRows = (rowIdx: number, maxRows: number): "VIP" | "Premium" | "Standard" | "Economy" => {
    const ratio = rowIdx / Math.max(1, maxRows - 1);
    if (ratio < 0.25) return "VIP";
    if (ratio < 0.55) return "Premium";
    if (ratio < 0.85) return "Standard";
    return "Economy";
  };

  let generatedCount = 0;
  const rowCountsByTier: Record<string, number> = { VIP: 0, Premium: 0, Standard: 0, Economy: 0 };

  for (let r = 0; r < totalRows && generatedCount < seatedTarget; r++) {
    const isUpper = hasBalcony && r >= mainRows;
    const localR = isUpper ? r - mainRows : r;
    const tier = isUpper ? (localR < 2 ? "Standard" : "Economy") : tiersForRows(r, mainRows);
    const rowLabel = `${isUpper ? "U" : ""}${String.fromCharCode(65 + (localR % 26))}`;
    const zBase = isUpper ? seatStartZ + (mainRows * 0.55) + localR * rowStepZ : seatStartZ + localR * rowStepZ;
    const yBase = isUpper ? initialSeatY + mainRows * rowRiseY + 2.4 + localR * 0.32 : initialSeatY + localR * rowRiseY;

    const curvature =
      envType === "indoor_theatre" || envType === "open_air_amphitheatre"
        ? 0.028
        : envType === "outdoor_stadium"
        ? 0.015
        : 0;

    for (let s = 0; s < seatsPerRow && generatedCount < seatedTarget; s++) {
      const centeredIdx = s - (seatsPerRow - 1) / 2;
      const aisleGap = Math.abs(centeredIdx) > 3.2 ? Math.sign(centeredIdx) * 0.65 : 0;
      const x = centeredIdx * 0.72 + aisleGap;
      const zCurveOffset = curvature * x * x;
      const z = zBase - zCurveOffset;
      const dx = stage.x_m - x;
      const dz = stage.z_m - z;
      const yawDeg = Number(((Math.atan2(dx, dz) * 180) / Math.PI).toFixed(2));
      const isAccessible = localR === 0 && (s === 0 || s === seatsPerRow - 1);

      seats.push({
        id: `seat-${rowLabel}-${s + 1}`,
        sectionCode: isUpper ? "BALC" : tier.toUpperCase(),
        rowLabel,
        seatNumber: s + 1,
        x_m: Number(x.toFixed(3)),
        y_m: Number(yBase.toFixed(3)),
        z_m: Number(z.toFixed(3)),
        yawDeg,
        tier,
        isAccessible,
      });
      rowCountsByTier[tier] = (rowCountsByTier[tier] || 0) + 1;
      generatedCount++;
    }
  }

  const tierMultipliers: Record<"VIP" | "Premium" | "Standard" | "Economy", number> = {
    VIP: 2.0,
    Premium: 1.45,
    Standard: 1.0,
    Economy: 0.7,
  };
  (["VIP", "Premium", "Standard", "Economy"] as const).forEach((tier) => {
    const count = rowCountsByTier[tier] || 0;
    if (count > 0) {
      sections.push({
        code: tier.toUpperCase(),
        name: `${tier} Seating`,
        levelIndex: tier === "Economy" && hasBalcony ? 1 : 0,
        levelName: tier === "Economy" && hasBalcony ? "Upper Tier / Balcony" : "Main Seating",
        tier,
        admissionType: "assigned",
        unitPrice: isFreeModel ? 0 : Math.round(basePrice * tierMultipliers[tier]),
        capacity: count,
      });
    }
  });

  const minSeatedY = seats.length > 0 ? Math.min(...seats.map((s) => s.y_m)) : 0;
  const sightlineVerified = !includeStandingPit || minSeatedY >= 1.65;

  return {
    envType,
    stage,
    sections,
    zones,
    seats,
    sightlineVerified,
  };
}

function addBox(
  scene: THREE.Scene,
  w: number,
  h: number,
  d: number,
  x: number,
  y: number,
  z: number,
  mat: THREE.Material,
  disposables: Array<{ dispose: () => void }>,
  opts?: { rotY?: number; rotX?: number; castShadow?: boolean; receiveShadow?: boolean }
): THREE.Mesh {
  const geo = new THREE.BoxGeometry(w, h, d);
  disposables.push(geo);
  const mesh = new THREE.Mesh(geo, mat);
  mesh.position.set(x, y, z);
  if (opts?.rotY) mesh.rotation.y = opts.rotY;
  if (opts?.rotX) mesh.rotation.x = opts.rotX;
  mesh.castShadow = Boolean(opts?.castShadow);
  mesh.receiveShadow = opts?.receiveShadow ?? true;
  scene.add(mesh);
  return mesh;
}

function addZonePads(
  scene: THREE.Scene,
  viewer: EventVenueViewerData,
  activeLevelId: string | "all",
  activeSectionId: string,
  disposables: Array<{ dispose: () => void }>
): void {
  const transform = viewer.layout?.transform_json;
  const sectionMap = new Map(viewer.sections.map((s) => [s.id, s]));
  const invMap = new Map(viewer.section_inventory.map((i) => [i.section_id, i]));

  viewer.zones.forEach((zone: VenueZone) => {
    const sec = sectionMap.get(zone.section_id);
    if (activeLevelId !== "all" && sec?.level_id !== activeLevelId) return;

    const inv = invMap.get(zone.section_id);
    const isSoldOut = inv ? inv.available_capacity <= 0 : false;
    const isActiveSec = activeSectionId !== "all" && zone.section_id === activeSectionId;

    const pos = canonicalToThree(
      Number(zone.position_json?.x ?? 0),
      Number(zone.position_json?.y ?? 0),
      Number(zone.position_json?.z ?? 1.2),
      transform
    );

    const width = Math.max(3, Number(zone.dimensions_json?.width_m ?? 8));
    const depth = Math.max(2.2, Number(zone.dimensions_json?.depth_m ?? 3.8));

    const color = isSoldOut ? 0x475569 : isActiveSec ? 0x6366f1 : 0x0ea5e9;
    const padGeo = new THREE.BoxGeometry(width, 0.08, depth);
    const padMat = new THREE.MeshStandardMaterial({
      color,
      roughness: 0.7,
      metalness: 0.1,
      transparent: true,
      opacity: isActiveSec ? 0.55 : 0.35,
    });
    disposables.push(padGeo, padMat);
    const pad = new THREE.Mesh(padGeo, padMat);
    pad.position.set(pos.x, pos.y + 0.04, pos.z);
    pad.userData = { zoneId: zone.id, sectionId: zone.section_id };
    scene.add(pad);

    // Crowd-control front/rear barrier rail
    const railMat = new THREE.MeshStandardMaterial({
      color: 0x94a3b8,
      roughness: 0.35,
      metalness: 0.7,
    });
    disposables.push(railMat);
    addBox(scene, width, 0.9, 0.08, pos.x, pos.y + 0.45, pos.z - depth / 2, railMat, disposables);
  });
}

function addOutdoorLandscaping(
  scene: THREE.Scene,
  envType: VenueEnvironmentType,
  disposables: Array<{ dispose: () => void }>
): void {
  const treePositions: Array<[number, number, number]> = [
    [-26, -16, 1.15],
    [-31, -6, 1.3],
    [-28, 6, 0.95],
    [-32, 16, 1.2],
    [-25, 25, 1.05],
    [-16, 30, 1.15],
    [26, -16, 1.2],
    [31, -5, 1.05],
    [28, 7, 1.3],
    [32, 18, 1.0],
    [25, 26, 1.15],
    [16, 30, 1.25],
    [-18, -24, 1.35],
    [18, -24, 1.3],
    [-7, 33, 1.1],
    [7, 33, 1.15],
  ];
  const radiusScale = envType === "outdoor_stadium" ? 1.45 : 1.0;

  const trunkGeo = new THREE.CylinderGeometry(0.18, 0.34, 3.4, 8);
  const trunkMat = new THREE.MeshStandardMaterial({ color: 0x4a3525, roughness: 0.92 });
  const canopyGeo = new THREE.IcosahedronGeometry(1.75, 1);
  const canopyMat = new THREE.MeshStandardMaterial({ color: 0x2f6837, roughness: 0.85, metalness: 0.02 });
  const bollardGeo = new THREE.CylinderGeometry(0.08, 0.1, 0.85, 8);
  const bollardMat = new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.4, metalness: 0.6 });
  const bollardGlowGeo = new THREE.CylinderGeometry(0.09, 0.09, 0.18, 8);
  const bollardGlowMat = new THREE.MeshBasicMaterial({ color: 0xfef08a });

  disposables.push(
    trunkGeo,
    trunkMat,
    canopyGeo,
    canopyMat,
    bollardGeo,
    bollardMat,
    bollardGlowGeo,
    bollardGlowMat
  );

  const trunks = new THREE.InstancedMesh(trunkGeo, trunkMat, treePositions.length);
  const canopies = new THREE.InstancedMesh(canopyGeo, canopyMat, treePositions.length * 3);
  const dummy = new THREE.Object3D();
  const tmpColor = new THREE.Color();
  const greens = [0x2d6a36, 0x3b7a3f, 0x24562c, 0x458544];

  treePositions.forEach(([tx, tz, sc], idx) => {
    const x = tx * radiusScale;
    const z = tz * radiusScale;
    dummy.position.set(x, 1.7 * sc, z);
    dummy.rotation.set(0, idx * 0.9, 0);
    dummy.scale.set(sc, sc, sc);
    dummy.updateMatrix();
    trunks.setMatrixAt(idx, dummy.matrix);

    // 3 overlapping organic foliage clusters per tree
    const offsets: Array<[number, number, number, number]> = [
      [0, 3.8 * sc, 0, 1.05 * sc],
      [-0.75 * sc, 3.3 * sc, 0.5 * sc, 0.8 * sc],
      [0.8 * sc, 3.4 * sc, -0.45 * sc, 0.78 * sc],
    ];
    offsets.forEach(([ox, oy, oz, csc], subIdx) => {
      dummy.position.set(x + ox, oy, z + oz);
      dummy.rotation.set(subIdx * 0.4, idx * 1.1 + subIdx, 0);
      dummy.scale.set(csc * 1.1, csc * 0.85, csc);
      dummy.updateMatrix();
      const cIdx = idx * 3 + subIdx;
      canopies.setMatrixAt(cIdx, dummy.matrix);
      tmpColor.setHex(greens[(idx + subIdx) % greens.length]);
      canopies.setColorAt(cIdx, tmpColor);
    });
  });
  trunks.instanceMatrix.needsUpdate = true;
  canopies.instanceMatrix.needsUpdate = true;
  if (canopies.instanceColor) canopies.instanceColor.needsUpdate = true;
  trunks.castShadow = true;
  canopies.castShadow = true;
  scene.add(trunks, canopies);

  // Pathway bollard lights along side walkways
  const bollardCoords: Array<[number, number]> = [
    [-13.5, 2],
    [-13.5, 9],
    [-13.5, 16],
    [13.5, 2],
    [13.5, 9],
    [13.5, 16],
  ];
  const bollards = new THREE.InstancedMesh(bollardGeo, bollardMat, bollardCoords.length);
  const bollardGlows = new THREE.InstancedMesh(bollardGlowGeo, bollardGlowMat, bollardCoords.length);
  bollardCoords.forEach(([bx, bz], i) => {
    dummy.position.set(bx, 0.425, bz);
    dummy.rotation.set(0, 0, 0);
    dummy.scale.set(1, 1, 1);
    dummy.updateMatrix();
    bollards.setMatrixAt(i, dummy.matrix);
    dummy.position.set(bx, 0.78, bz);
    dummy.updateMatrix();
    bollardGlows.setMatrixAt(i, dummy.matrix);
  });
  bollards.instanceMatrix.needsUpdate = true;
  bollardGlows.instanceMatrix.needsUpdate = true;
  scene.add(bollards, bollardGlows);
}

export function buildEnvironmentArchitecture(
  scene: THREE.Scene,
  viewer: EventVenueViewerData,
  activeLevelId: string | "all",
  activeSectionId: string,
  disposables: Array<{ dispose: () => void }>
): VenueEnvironmentType {
  const envType = classifyVenueEnvironment(viewer);
  const sceneCfg = getEnvironmentSceneConfig(envType);
  const transform = viewer.layout?.transform_json;
  const stageTarget = resolveStageTarget(viewer.spatial_features).target;
  const stagePos = canonicalToThree(stageTarget.x, Math.max(0, stageTarget.y - 0.6), stageTarget.z, transform);

  // Base floor with procedural PBR textures for outdoor turf vs indoor flooring
  const floorSize = envType === "outdoor_stadium" ? 190 : envType === "outdoor_concert_ground" ? 150 : 96;
  const grassTex = sceneCfg.isOutdoor ? createGrassTexture(disposables) : null;
  const stoneTex = createStonePaverTexture(disposables);
  const woodTex = createStageWoodTexture(disposables);
  const stageLedTex = createStageLedTexture(disposables);

  if (sceneCfg.isOutdoor) {
    addAtmosphericSkyDome(scene, envType, disposables);
    addOutdoorLandscaping(scene, envType, disposables);
  }

  const floorGeo = new THREE.PlaneGeometry(floorSize, floorSize);
  const floorMat = new THREE.MeshStandardMaterial({
    color: grassTex ? 0xffffff : sceneCfg.groundColor,
    map: grassTex || undefined,
    roughness: sceneCfg.isOutdoor ? 0.92 : 0.85,
    metalness: 0.04,
  });
  disposables.push(floorGeo, floorMat);
  const floor = new THREE.Mesh(floorGeo, floorMat);
  floor.rotation.x = -Math.PI / 2;
  floor.position.y = 0;
  floor.receiveShadow = true;
  scene.add(floor);

  const stageDeckMat = new THREE.MeshStandardMaterial({
    color: woodTex ? 0xd6c3b3 : envType === "community_space" ? 0x452b18 : 0x1e2028,
    map: woodTex || undefined,
    roughness: 0.48,
    metalness: 0.14,
  });
  const trimMat = new THREE.MeshStandardMaterial({
    color: envType === "indoor_theatre" ? 0xd4af37 : 0x64748b,
    roughness: 0.35,
    metalness: 0.65,
  });
  disposables.push(stageDeckMat, trimMat);

  const boundsW = Math.max(24, Number(viewer.layout?.bounds_json?.width_m ?? 36));
  const boundsD = Math.max(28, Number(viewer.layout?.bounds_json?.depth_m ?? 42));
  const halfW = Math.max(12.5, boundsW * 0.46);

  if (envType === "cinema_auditorium") {
    // Reference Video 3 aesthetic: charcoal acoustic walls, warm sconce light cones, illuminated silver screen
    const screenGeo = new THREE.BoxGeometry(15.5, 6.8, 0.2);
    const screenMat = new THREE.MeshStandardMaterial({
      color: 0xe2e8f0,
      emissive: 0x475569,
      emissiveIntensity: 0.75,
      roughness: 0.22,
    });
    const frameMat = new THREE.MeshStandardMaterial({ color: 0x11131a, roughness: 0.75 });
    const wallMat = new THREE.MeshStandardMaterial({ color: 0x262934, roughness: 0.85, metalness: 0.08 });
    const sconceMat = new THREE.MeshStandardMaterial({
      color: 0xfef3c7,
      emissive: 0xf59e0b,
      emissiveIntensity: 0.9,
      roughness: 0.3,
    });
    const carpetMat = new THREE.MeshStandardMaterial({ color: 0x1f222c, roughness: 0.95 });
    disposables.push(screenGeo, screenMat, frameMat, wallMat, sconceMat, carpetMat);

    const screen = new THREE.Mesh(screenGeo, screenMat);
    screen.position.set(stagePos.x, stagePos.y + 4.1, stagePos.z - 0.3);
    scene.add(screen);
    addBox(scene, 16.4, 7.6, 0.16, stagePos.x, stagePos.y + 4.1, stagePos.z - 0.48, frameMat, disposables);
    addBox(scene, 16.0, 0.55, 2.4, stagePos.x, 0.27, stagePos.z + 0.7, stageDeckMat, disposables);
    addBox(scene, halfW * 2, 10.2, 0.4, 0, 5.1, stagePos.z - 1.0, wallMat, disposables);

    // Side acoustic walls + decorative vertical pilasters + warm sconce glow
    addBox(scene, 0.45, 10.2, boundsD, -halfW, 5.1, 6, wallMat, disposables);
    addBox(scene, 0.45, 10.2, boundsD, halfW, 5.1, 6, wallMat, disposables);
    addBox(scene, halfW * 2, 0.4, boundsD, 0, 10.2, 6, wallMat, disposables);
    for (let z = -2; z <= 18; z += 5) {
      addBox(scene, 0.35, 8.8, 0.55, -halfW + 0.35, 4.6, z, frameMat, disposables);
      addBox(scene, 0.35, 8.8, 0.55, halfW - 0.35, 4.6, z, frameMat, disposables);
      addBox(scene, 0.18, 0.55, 0.25, -halfW + 0.55, 4.8, z, sconceMat, disposables);
      addBox(scene, 0.18, 0.55, 0.25, halfW - 0.55, 4.8, z, sconceMat, disposables);
    }
    // Subtle center aisle carpet & recessed step-light strips
    addBox(scene, 1.5, 0.025, boundsD * 0.55, 0, 0.01, 4, carpetMat, disposables);
    addBox(scene, 0.08, 0.03, boundsD * 0.55, -0.78, 0.015, 4, sconceMat, disposables);
    addBox(scene, 0.08, 0.03, boundsD * 0.55, 0.78, 0.015, 4, sconceMat, disposables);

    const screenBounce = new THREE.PointLight(0xe0f2fe, 3.5, 28, 1.4);
    screenBounce.position.set(stagePos.x, stagePos.y + 4.2, stagePos.z + 2.5);
    scene.add(screenBounce);
  } else if (envType === "outdoor_stadium") {
    // Reference Video 2 aesthetic: bright sky, lush turf with crisp white markings, multi-tier curved stands, outer plaza
    const turfMat = new THREE.MeshStandardMaterial({ color: 0x2f6b3f, roughness: 0.9, metalness: 0.02 });
    const lineMat = new THREE.MeshBasicMaterial({ color: 0xf8fafc, transparent: true, opacity: 0.75 });
    const trussMat = new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.3, metalness: 0.75 });
    const bowlMat = new THREE.MeshStandardMaterial({ color: 0x475569, roughness: 0.8, metalness: 0.1 });
    const plazaMat = new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.9 });
    disposables.push(turfMat, lineMat, trussMat, bowlMat, plazaMat);

    // Outer landscaped concrete concourse + inner green turf pitch
    addBox(scene, 82, 0.08, 92, 0, 0.0, 8, plazaMat, disposables);
    addBox(scene, 42, 0.1, 52, 0, 0.04, 6, turfMat, disposables);
    // Crisp white pitch perimeter markings
    addBox(scene, 36, 0.11, 0.25, 0, 0.05, -16, lineMat, disposables);
    addBox(scene, 36, 0.11, 0.25, 0, 0.05, 28, lineMat, disposables);
    addBox(scene, 0.25, 0.11, 44, -18, 0.05, 6, lineMat, disposables);
    addBox(scene, 0.25, 0.11, 44, 18, 0.05, 6, lineMat, disposables);

    // Stadium concert stage + truss roof
    addBox(scene, 18, 1.4, 7.5, stagePos.x, 0.7, stagePos.z, stageDeckMat, disposables, { castShadow: true });
    addBox(scene, 19, 0.14, 7.8, stagePos.x, 1.42, stagePos.z, trimMat, disposables);
    addBox(scene, 0.65, 9.5, 0.65, stagePos.x - 8.8, 5.2, stagePos.z - 2.5, trussMat, disposables);
    addBox(scene, 0.65, 9.5, 0.65, stagePos.x + 8.8, 5.2, stagePos.z - 2.5, trussMat, disposables);
    addBox(scene, 18.8, 0.7, 6.5, stagePos.x, 9.8, stagePos.z, trussMat, disposables);

    // 4 Corner stadium floodlight pylons
    const pylonCoords = [
      [-30, -18],
      [30, -18],
      [-30, 32],
      [30, 32],
    ];
    pylonCoords.forEach(([px, pz]) => {
      addBox(scene, 0.9, 22, 0.9, px, 11, pz, trussMat, disposables);
      const bankMat = new THREE.MeshBasicMaterial({ color: 0xfef9c3 });
      disposables.push(bankMat);
      addBox(scene, 3.4, 1.5, 0.5, px, 22.2, pz, bankMat, disposables);
    });

    // Multi-tiered stadium grandstands (lower + upper concrete bowls)
    addBox(scene, 6.5, 5.5, 54, -24, 2.75, 8, bowlMat, disposables);
    addBox(scene, 5.0, 4.5, 54, -29.5, 7.2, 8, bowlMat, disposables);
    addBox(scene, 6.5, 5.5, 54, 24, 2.75, 8, bowlMat, disposables);
    addBox(scene, 5.0, 4.5, 54, 29.5, 7.2, 8, bowlMat, disposables);
    addBox(scene, 56, 6.5, 6.5, 0, 3.25, 36, bowlMat, disposables);
    addBox(scene, 58, 5.0, 5.0, 0, 8.2, 41.5, bowlMat, disposables);
  } else if (envType === "open_air_amphitheatre") {
    // Reference visual: curved stone/travertine amphitheatre bowl, landscaped pathways, roofed stage with LED wall & speakers
    const stoneMat = new THREE.MeshStandardMaterial({
      color: stoneTex ? 0xe7e0d6 : 0x78716c,
      map: stoneTex || undefined,
      roughness: 0.82,
      metalness: 0.05,
    });
    const trussMat = new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.35, metalness: 0.75 });
    const canopyMat = new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.5, metalness: 0.3 });
    const ledMat = new THREE.MeshStandardMaterial({
      color: 0xffffff,
      map: stageLedTex || undefined,
      emissive: 0x7e22ce,
      emissiveMap: stageLedTex || undefined,
      emissiveIntensity: 0.85,
    });
    const railMat = new THREE.MeshStandardMaterial({ color: 0xcbd5e1, roughness: 0.25, metalness: 0.8 });
    const monitorMat = new THREE.MeshStandardMaterial({ color: 0x111827, roughness: 0.6 });
    disposables.push(stoneMat, trussMat, canopyMat, ledMat, railMat, monitorMat);

    // Stone plaza promenade in front of stage & paved side walkways
    addBox(scene, 34, 0.06, 36, 0, 0.03, 10, stoneMat, disposables);
    // Stage deck + wood floor + fascia + footlight strip
    addBox(scene, 15.6, 1.15, 7.2, stagePos.x, 0.57, stagePos.z, stageDeckMat, disposables, { castShadow: true });
    addBox(scene, 16.0, 0.14, 7.5, stagePos.x, 1.18, stagePos.z, trimMat, disposables);
    // Stage roof canopy + truss columns + hanging speaker line arrays + LED backdrop + side IMAG screens
    addBox(scene, 0.5, 7.2, 0.5, stagePos.x - 7.4, 4.2, stagePos.z - 2.6, trussMat, disposables);
    addBox(scene, 0.5, 7.2, 0.5, stagePos.x + 7.4, 4.2, stagePos.z - 2.6, trussMat, disposables);
    addBox(scene, 0.5, 7.6, 0.5, stagePos.x - 7.4, 4.4, stagePos.z + 2.4, trussMat, disposables);
    addBox(scene, 0.5, 7.6, 0.5, stagePos.x + 7.4, 4.4, stagePos.z + 2.4, trussMat, disposables);
    addBox(scene, 16.4, 0.45, 7.2, stagePos.x, 8.2, stagePos.z, canopyMat, disposables, { rotX: -0.08 });
    addBox(scene, 9.6, 4.8, 0.25, stagePos.x, 4.4, stagePos.z - 2.9, ledMat, disposables);
    addBox(scene, 3.2, 3.6, 0.22, stagePos.x - 8.8, 4.2, stagePos.z + 1.2, ledMat, disposables);
    addBox(scene, 3.2, 3.6, 0.22, stagePos.x + 8.8, 4.2, stagePos.z + 1.2, ledMat, disposables);
    // Line-array speakers & floor monitors
    addBox(scene, 0.9, 2.4, 0.7, stagePos.x - 6.2, 5.4, stagePos.z + 1.8, monitorMat, disposables);
    addBox(scene, 0.9, 2.4, 0.7, stagePos.x + 6.2, 5.4, stagePos.z + 1.8, monitorMat, disposables);
    for (let mx = -4.5; mx <= 4.5; mx += 3.0) {
      addBox(scene, 0.65, 0.32, 0.45, stagePos.x + mx, 1.4, stagePos.z + 2.8, monitorMat, disposables);
    }

    // Center & side aisle handrails
    addBox(scene, 0.08, 0.85, 18, -1.1, 0.45, 10, railMat, disposables);
    addBox(scene, 0.08, 0.85, 18, 1.1, 0.45, 10, railMat, disposables);

    const ampStageSpot = new THREE.SpotLight(0xfde68a, 5.2, 36, Math.PI / 3, 0.45, 1.0);
    ampStageSpot.position.set(stagePos.x, 7.8, stagePos.z + 2.5);
    ampStageSpot.target.position.set(stagePos.x, 1.2, stagePos.z);
    scene.add(ampStageSpot, ampStageSpot.target);

    for (let t = 0; t < 4; t++) {
      const radius = 15.5 + t * 4.2;
      const arcGeo = new THREE.RingGeometry(radius, radius + 2.2, 44, 1, Math.PI * 0.12, Math.PI * 0.76);
      disposables.push(arcGeo);
      const arc = new THREE.Mesh(arcGeo, stoneMat);
      arc.rotation.x = -Math.PI / 2;
      arc.position.set(stagePos.x, 0.35 + t * 0.95, stagePos.z + 2);
      scene.add(arc);
    }
  } else if (envType === "outdoor_concert_ground") {
    // Twilight festival ground: main truss stage, STAGE LED wall, IMAG screens, speaker stacks, FOH tent
    const trussMat = new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.35, metalness: 0.75 });
    const tentMat = new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.75 });
    const ledMat = new THREE.MeshStandardMaterial({
      color: 0xffffff,
      map: stageLedTex || undefined,
      emissive: 0x7e22ce,
      emissiveMap: stageLedTex || undefined,
      emissiveIntensity: 0.9,
    });
    const monitorMat = new THREE.MeshStandardMaterial({ color: 0x111827, roughness: 0.6 });
    disposables.push(trussMat, tentMat, ledMat, monitorMat);

    addBox(scene, 16.5, 1.4, 7.2, stagePos.x, 0.7, stagePos.z, stageDeckMat, disposables, { castShadow: true });
    addBox(scene, 0.55, 8.8, 0.55, stagePos.x - 8, 5.0, stagePos.z - 2.6, trussMat, disposables);
    addBox(scene, 0.55, 8.8, 0.55, stagePos.x + 8, 5.0, stagePos.z - 2.6, trussMat, disposables);
    addBox(scene, 17.2, 0.65, 6.2, stagePos.x, 9.3, stagePos.z, trussMat, disposables);
    addBox(scene, 10.5, 5.2, 0.25, stagePos.x, 4.8, stagePos.z - 2.7, ledMat, disposables);
    addBox(scene, 3.8, 4.8, 0.28, stagePos.x - 10.8, 4.6, stagePos.z + 0.4, ledMat, disposables);
    addBox(scene, 3.8, 4.8, 0.28, stagePos.x + 10.8, 4.6, stagePos.z + 0.4, ledMat, disposables);
    addBox(scene, 0.9, 2.5, 0.7, stagePos.x - 6.8, 5.5, stagePos.z + 1.6, monitorMat, disposables);
    addBox(scene, 0.9, 2.5, 0.7, stagePos.x + 6.8, 5.5, stagePos.z + 1.6, monitorMat, disposables);
    addBox(scene, 4.8, 2.8, 3.6, 0, 1.4, 19.5, tentMat, disposables);

    const festSpot = new THREE.SpotLight(0x38bdf8, 4.5, 42, Math.PI / 3, 0.5, 1.0);
    festSpot.position.set(stagePos.x, 8.8, stagePos.z + 1.5);
    festSpot.target.position.set(stagePos.x, 1.4, stagePos.z + 4);
    scene.add(festSpot, festSpot.target);
  } else if (envType === "community_space") {
    // Warm sunlit oak-floored hall with low timber stage, gallery walls, sconces & exposed ceiling trusses
    const timberMat = new THREE.MeshStandardMaterial({ color: 0x7c4a27, roughness: 0.65, metalness: 0.05 });
    const wallMat = new THREE.MeshStandardMaterial({ color: 0x3b3532, roughness: 0.8 });
    const sconceMat = new THREE.MeshStandardMaterial({
      color: 0xfef3c7,
      emissive: 0xf59e0b,
      emissiveIntensity: 0.85,
    });
    disposables.push(timberMat, wallMat, sconceMat);

    addBox(scene, 10.5, 0.48, 4.8, stagePos.x, 0.24, stagePos.z, timberMat, disposables, { castShadow: true });
    addBox(scene, 0.35, 7.0, 26, -10.5, 3.5, 4, wallMat, disposables);
    addBox(scene, 0.35, 7.0, 26, 10.5, 3.5, 4, wallMat, disposables);
    addBox(scene, 21.4, 7.0, 0.35, 0, 3.5, stagePos.z - 3.2, wallMat, disposables);
    for (let b = -2; b <= 14; b += 4) {
      addBox(scene, 21, 0.32, 0.32, 0, 6.8, b, timberMat, disposables);
      addBox(scene, 0.16, 0.4, 0.2, -10.2, 4.0, b, sconceMat, disposables);
      addBox(scene, 0.16, 0.4, 0.2, 10.2, 4.0, b, sconceMat, disposables);
    }
  } else {
    // indoor_theatre: Warm architectural auditorium — charcoal-plum walls, illuminated pilasters & sconces,
    // coffered ceiling with acoustic clouds, proscenium arch, velvet curtains, warm stage wash, carpeted aisles
    const prosceniumMat = new THREE.MeshStandardMaterial({ color: 0x3f2e36, roughness: 0.55, metalness: 0.22 });
    const curtainMat = new THREE.MeshStandardMaterial({ color: 0x881337, roughness: 0.82, metalness: 0.05 });
    const wallMat = new THREE.MeshStandardMaterial({ color: 0x2d2429, roughness: 0.85, metalness: 0.05 });
    const pilasterMat = new THREE.MeshStandardMaterial({ color: 0x43353c, roughness: 0.65, metalness: 0.15 });
    const sconceMat = new THREE.MeshStandardMaterial({
      color: 0xfef3c7,
      emissive: 0xfbbf24,
      emissiveIntensity: 0.95,
      roughness: 0.25,
    });
    const carpetMat = new THREE.MeshStandardMaterial({ color: 0x4c1d24, roughness: 0.95 });
    const ceilingCloudMat = new THREE.MeshStandardMaterial({ color: 0x3a2f35, roughness: 0.7, metalness: 0.1 });
    const stageFloorMat = new THREE.MeshStandardMaterial({
      color: woodTex ? 0xd6c3b3 : 0x4a3121,
      map: woodTex || undefined,
      roughness: 0.52,
      metalness: 0.08,
    });
    const backdropMat = new THREE.MeshStandardMaterial({
      color: 0xffffff,
      map: stageLedTex || undefined,
      emissive: 0x4c1d95,
      emissiveMap: stageLedTex || undefined,
      emissiveIntensity: 0.65,
      roughness: 0.75,
    });
    disposables.push(
      prosceniumMat,
      curtainMat,
      wallMat,
      pilasterMat,
      sconceMat,
      carpetMat,
      ceilingCloudMat,
      stageFloorMat,
      backdropMat
    );

    // Stage deck, curved apron, stage steps & illuminated cyclorama backdrop
    addBox(scene, 14.8, 1.15, 6.8, stagePos.x, 0.57, stagePos.z, stageFloorMat, disposables, { castShadow: true });
    addBox(scene, 15.2, 0.14, 7.1, stagePos.x, 1.18, stagePos.z, trimMat, disposables);
    addBox(scene, 14.0, 0.06, 0.14, stagePos.x, 1.26, stagePos.z + 3.42, sconceMat, disposables); // footlight strip
    addBox(scene, 13.6, 6.8, 0.25, stagePos.x, 4.6, stagePos.z - 3.1, backdropMat, disposables);

    // Proscenium pillars + gilded header + velvet stage drapes
    addBox(scene, 1.5, 8.8, 1.2, stagePos.x - 7.6, 4.4, stagePos.z + 2.5, prosceniumMat, disposables);
    addBox(scene, 1.5, 8.8, 1.2, stagePos.x + 7.6, 4.4, stagePos.z + 2.5, prosceniumMat, disposables);
    addBox(scene, 16.7, 1.6, 1.3, stagePos.x, 9.0, stagePos.z + 2.5, prosceniumMat, disposables);
    addBox(scene, 16.7, 0.18, 1.38, stagePos.x, 8.22, stagePos.z + 2.5, trimMat, disposables);
    addBox(scene, 1.8, 7.2, 0.55, stagePos.x - 6.1, 4.7, stagePos.z + 1.9, curtainMat, disposables);
    addBox(scene, 1.8, 7.2, 0.55, stagePos.x + 6.1, 4.7, stagePos.z + 1.9, curtainMat, disposables);
    addBox(scene, 13.4, 1.2, 0.45, stagePos.x, 7.7, stagePos.z + 1.9, curtainMat, disposables);

    // Auditorium enclosure walls (left, right, rear) + architectural pilasters & warm wall sconces
    addBox(scene, 0.5, 11.8, boundsD, -halfW, 5.9, 6, wallMat, disposables);
    addBox(scene, 0.5, 11.8, boundsD, halfW, 5.9, 6, wallMat, disposables);
    addBox(scene, halfW * 2, 11.8, 0.5, 0, 5.9, boundsD * 0.5 + 6, wallMat, disposables);

    for (let z = -3; z <= 18; z += 5.2) {
      addBox(scene, 0.45, 10.6, 0.65, -halfW + 0.42, 5.3, z, pilasterMat, disposables);
      addBox(scene, 0.45, 10.6, 0.65, halfW - 0.42, 5.3, z, pilasterMat, disposables);
      addBox(scene, 0.22, 0.65, 0.28, -halfW + 0.72, 5.0, z, sconceMat, disposables);
      addBox(scene, 0.22, 0.65, 0.28, halfW - 0.72, 5.0, z, sconceMat, disposables);
    }

    // Coffered acoustic ceiling clouds with warm recessed light strips
    for (let cz = -1; cz <= 15; cz += 5.5) {
      addBox(scene, halfW * 1.65, 0.28, 3.2, 0, 10.8, cz, ceilingCloudMat, disposables);
      addBox(scene, halfW * 1.4, 0.06, 0.14, 0, 10.64, cz + 1.5, sconceMat, disposables);
    }

    // Crimson center aisle carpet runner
    addBox(scene, 1.6, 0.025, boundsD * 0.55, 0, 0.01, 4.5, carpetMat, disposables);

    // Dedicated warm stage spotlight + auditorium house-glow point lights
    const stageWash = new THREE.SpotLight(0xffe8c2, 5.5, 36, Math.PI / 3.4, 0.45, 1.0);
    stageWash.position.set(stagePos.x, 9.2, stagePos.z + 5.5);
    stageWash.target.position.set(stagePos.x, 1.2, stagePos.z);
    scene.add(stageWash, stageWash.target);

    const houseWarmL = new THREE.PointLight(0xfde68a, 2.2, 26, 1.3);
    houseWarmL.position.set(-halfW + 2.2, 6.2, 5);
    const houseWarmR = new THREE.PointLight(0xfde68a, 2.2, 26, 1.3);
    houseWarmR.position.set(halfW - 2.2, 6.2, 5);
    scene.add(houseWarmL, houseWarmR);
  }

  // Balcony slabs for multi-level venues
  const upperLevels = viewer.levels.filter((l) => l.level_index > 0);
  if (upperLevels.length > 0 && envType !== "cinema_auditorium") {
    const slabMat = new THREE.MeshStandardMaterial({ color: 0x262936, roughness: 0.75, metalness: 0.15 });
    disposables.push(slabMat);
    upperLevels.forEach((lvl) => {
      if (activeLevelId !== "all" && lvl.id !== activeLevelId) return;
      const lvlSeats = viewer.seats.filter((s) => {
        const sec = viewer.sections.find((sc) => sc.id === s.section_id);
        return sec?.level_id === lvl.id;
      });
      if (lvlSeats.length === 0) return;
      const xs = lvlSeats.map((s) => canonicalToThree(s.x_m, s.y_m, s.z_m, transform).x);
      const zs = lvlSeats.map((s) => canonicalToThree(s.x_m, s.y_m, s.z_m, transform).z);
      const ys = lvlSeats.map((s) => canonicalToThree(s.x_m, s.y_m, s.z_m, transform).y);
      const minX = Math.min(...xs) - 1.2;
      const maxX = Math.max(...xs) + 1.2;
      const minZ = Math.min(...zs) - 1.0;
      const maxZ = Math.max(...zs) + 1.4;
      const minY = Math.min(...ys) - 0.18;
      addBox(
        scene,
        Math.max(4, maxX - minX),
        0.28,
        Math.max(3, maxZ - minZ),
        (minX + maxX) / 2,
        minY,
        (minZ + maxZ) / 2,
        slabMat,
        disposables
      );
      // Balcony front safety rail
      addBox(
        scene,
        Math.max(4, maxX - minX),
        0.7,
        0.1,
        (minX + maxX) / 2,
        minY + 0.45,
        minZ,
        trimMat,
        disposables
      );
    });
  }

  // Interactive standing/open-seating zone pads
  addZonePads(scene, viewer, activeLevelId, activeSectionId, disposables);

  return envType;
}
