import { EventVenueViewerData } from "@/types";
import { canonicalToThree, resolveStageTarget } from "./spatial3d";

export interface OutdoorViewpoint {
  id: "entrance" | "rear_seating" | "audience_floor" | "stage_front" | "overview";
  label: string;
  description: string;
  position: [number, number, number];
  lookAt: [number, number, number];
}

export interface OutdoorBounds {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
  minZ: number;
  maxZ: number;
}

const EYE_HEIGHT_M = 1.72;

/**
 * Derive 5 geometry-accurate Outdoor Explore viewpoints from the persisted
 * venue layout bounds, stage position, seats, and standing zones.
 */
export function deriveOutdoorExploreViewpoints(viewer: EventVenueViewerData): OutdoorViewpoint[] {
  const transform = viewer.layout?.transform_json;
  const stageInfo = resolveStageTarget(viewer.spatial_features);
  const stagePos = canonicalToThree(
    stageInfo.target.x,
    Math.max(1.2, stageInfo.target.y),
    stageInfo.target.z,
    transform
  );

  const boundsW = Math.max(30, Number(viewer.layout?.bounds_json?.width_m ?? 48));
  const boundsD = Math.max(34, Number(viewer.layout?.bounds_json?.depth_m ?? 54));

  let minSeatZ = stagePos.z + 8;
  let maxSeatZ = stagePos.z + boundsD * 0.55;
  let minSeatY = 0.0;
  let maxSeatY = 2.0;

  if (viewer.seats.length > 0) {
    let sMinZ = Infinity;
    let sMaxZ = -Infinity;
    let sMinY = Infinity;
    let sMaxY = 0;
    for (const s of viewer.seats) {
      const p = canonicalToThree(s.x_m, s.y_m, s.z_m, transform);
      if (p.z < sMinZ) sMinZ = p.z;
      if (p.z > sMaxZ) sMaxZ = p.z;
      if (p.y < sMinY) sMinY = p.y;
      if (p.y > sMaxY) sMaxY = p.y;
    }
    minSeatZ = sMinZ;
    maxSeatZ = sMaxZ;
    minSeatY = sMinY;
    maxSeatY = sMaxY;
  }

  let floorZ = minSeatZ + 2.5;
  let floorY = minSeatY + EYE_HEIGHT_M;
  if (viewer.zones.length > 0) {
    const z0 = viewer.zones[0];
    const zp = canonicalToThree(
      Number(z0.position_json?.x ?? 0),
      Number(z0.position_json?.y ?? 0),
      Number(z0.position_json?.z ?? (stagePos.z + 12)),
      transform
    );
    // Keep audience_floor in the central aisle / open floor rather than inside a tall rear riser
    floorZ = Math.min(zp.z, minSeatZ + 3.0);
    floorY = Math.max(0, zp.y) + EYE_HEIGHT_M;
  }

  const stageFeature = viewer.spatial_features.find((f) => f.feature_type === "stage");
  const stageDepth = Number(stageFeature?.dimensions_json?.depth_m ?? 8);
  const stageFrontZ = Math.max(stagePos.z + stageDepth * 0.5 + 5.2, minSeatZ - 2.0);
  const entranceZ = Math.min(boundsD * 0.62, maxSeatZ + 12.5);
  const overviewY = Math.max(12.0, maxSeatY + 9.0, boundsD * 0.18);

  return [
    {
      id: "entrance",
      label: "Venue Entrance",
      description: "Ground-level approach from the main venue entrance looking toward the stage.",
      position: [0, EYE_HEIGHT_M + 0.35, entranceZ],
      lookAt: [stagePos.x, stagePos.y + 1.5, stagePos.z],
    },
    {
      id: "rear_seating",
      label: "Rear Seating Area",
      description: "Elevated rear-tier vista across the full seating bowl.",
      position: [0, maxSeatY + EYE_HEIGHT_M, maxSeatZ + 2.2],
      lookAt: [stagePos.x, stagePos.y + 1.2, stagePos.z],
    },
    {
      id: "audience_floor",
      label: "Main Audience Floor",
      description: "Central audience perspective surrounded by seating and standing zones.",
      position: [0, floorY, floorZ],
      lookAt: [stagePos.x, stagePos.y + 1.4, stagePos.z],
    },
    {
      id: "stage_front",
      label: "Stage-Facing Front",
      description: "Close-up ground-level view facing the main performance stage.",
      position: [0, EYE_HEIGHT_M, stageFrontZ],
      lookAt: [stagePos.x, stagePos.y + 2.2, stagePos.z],
    },
    {
      id: "overview",
      label: "Elevated Overview",
      description: "High-angle architectural overview of the venue, terrain, and walkways.",
      position: [boundsW * 0.24, overviewY, maxSeatZ + 12.0],
      lookAt: [stagePos.x, stagePos.y + 0.8, (stagePos.z + maxSeatZ) * 0.4],
    },
  ];
}

/**
 * Compute safe movement bounds for Outdoor Explore so keyboard/touch walking
 * stays inside the venue perimeter and above terrain.
 */
export function computeOutdoorExploreBounds(viewer: EventVenueViewerData): OutdoorBounds {
  const boundsW = Math.max(36, Number(viewer.layout?.bounds_json?.width_m ?? 48));
  const boundsD = Math.max(40, Number(viewer.layout?.bounds_json?.depth_m ?? 54));
  const halfW = Math.max(22, boundsW * 0.65);
  const halfD = Math.max(24, boundsD * 0.68);
  return {
    minX: -halfW,
    maxX: halfW,
    minY: 1.5,
    maxY: Math.max(24, boundsD * 0.35),
    minZ: -halfD,
    maxZ: halfD,
  };
}

export function clampOutdoorExplorePosition(
  x: number,
  y: number,
  z: number,
  bounds: OutdoorBounds
): [number, number, number] {
  return [
    Math.max(bounds.minX, Math.min(bounds.maxX, x)),
    Math.max(bounds.minY, Math.min(bounds.maxY, y)),
    Math.max(bounds.minZ, Math.min(bounds.maxZ, z)),
  ];
}
