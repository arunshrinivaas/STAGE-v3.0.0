import { VenueGeometryAsset, VenueSeat, VenueSpatialFeature } from "@/types";

export interface Vector3Metres {
  x: number;
  y: number;
  z: number;
}

export interface LayoutTransform {
  offset_x?: number;
  offset_y?: number;
  offset_z?: number;
  scale?: number;
}

export interface AssetValidationResult {
  isLoadable: boolean;
  resolvedUrl: string | null;
  reason: string | null;
}

export interface SightlinePreview {
  eyePosition: Vector3Metres;
  stageTarget: Vector3Metres;
  direction: Vector3Metres;
  distanceMeters: number;
  yawDeg: number;
  pitchDeg: number;
  isApproximate: boolean;
  note: string;
}

/**
 * Transform canonical VenueView coordinates (right-handed Y-up, metres)
 * into Three.js world coordinates (also right-handed Y-up, metres).
 */
export function canonicalToThree(
  x_m: number,
  y_m: number,
  z_m: number,
  transform?: LayoutTransform | null
): Vector3Metres {
  const s = transform?.scale && transform.scale > 0 ? transform.scale : 1;
  return {
    x: Number(((x_m + (transform?.offset_x ?? 0)) * s).toFixed(4)),
    y: Number(((y_m + (transform?.offset_y ?? 0)) * s).toFixed(4)),
    z: Number(((z_m + (transform?.offset_z ?? 0)) * s).toFixed(4)),
  };
}

/**
 * Validate whether a registered VenueGeometryAsset URI is safe and browser-loadable
 * as a GLB/GLTF 3D model. Rejects untrusted or non-HTTP schemes (e.g., s3://, javascript:, file:).
 */
export function validateGlbAssetUri(asset?: VenueGeometryAsset | null): AssetValidationResult {
  if (!asset) {
    return {
      isLoadable: false,
      resolvedUrl: null,
      reason: "No 3D geometry asset registered for this layout version.",
    };
  }
  const fmt = (asset.format || "").toLowerCase();
  if (fmt !== "glb" && fmt !== "gltf") {
    return {
      isLoadable: false,
      resolvedUrl: null,
      reason: `Asset format '${asset.format}' is not a GLB/GLTF 3D mesh.`,
    };
  }
  const uri = (asset.storage_uri || "").trim();
  if (!uri) {
    return { isLoadable: false, resolvedUrl: null, reason: "Asset storage_uri is empty." };
  }

  if (uri.startsWith("/") && !uri.startsWith("//")) {
    return { isLoadable: true, resolvedUrl: uri, reason: null };
  }

  try {
    const parsed = new URL(uri);
    const isSafeProtocol =
      parsed.protocol === "https:" ||
      (parsed.protocol === "http:" &&
        (parsed.hostname === "localhost" || parsed.hostname === "127.0.0.1"));
    if (!isSafeProtocol) {
      return {
        isLoadable: false,
        resolvedUrl: null,
        reason: `Asset URI '${parsed.protocol}' requires an HTTP/HTTPS gateway; using procedural geometry.`,
      };
    }
    return { isLoadable: true, resolvedUrl: parsed.toString(), reason: null };
  } catch {
    return {
      isLoadable: false,
      resolvedUrl: null,
      reason: "Invalid asset storage_uri format.",
    };
  }
}

/**
 * Resolve stage focal target in canonical metres from spatial features,
 * falling back to stage lip origin (0, 1.0, 0) when no stage feature is defined.
 */
export function resolveStageTarget(features: VenueSpatialFeature[]): {
  target: Vector3Metres;
  hasExplicitStage: boolean;
} {
  const stage = features.find((f) => f.feature_type === "stage");
  if (!stage) {
    return {
      target: { x: 0, y: 1.0, z: 0 },
      hasExplicitStage: false,
    };
  }
  const stageHeight = Number(stage.dimensions_json?.height_m ?? 1.0);
  return {
    target: {
      x: stage.x_m,
      y: stage.y_m + stageHeight + 0.6,
      z: stage.z_m,
    },
    hasExplicitStage: true,
  };
}

/**
 * Compute deterministic seat camera placement and geometric sightline ray toward stage target.
 */
export function computeSeatCameraAndSightline(
  seat: Pick<VenueSeat, "x_m" | "y_m" | "z_m" | "yaw_deg" | "restricted_view">,
  features: VenueSpatialFeature[],
  transform?: LayoutTransform | null
): SightlinePreview {
  const eyeHeightM = 1.15;
  const eyePosition = canonicalToThree(seat.x_m, seat.y_m + eyeHeightM, seat.z_m, transform);
  const { target: rawTarget, hasExplicitStage } = resolveStageTarget(features);
  const stageTarget = canonicalToThree(rawTarget.x, rawTarget.y, rawTarget.z, transform);

  const dx = stageTarget.x - eyePosition.x;
  const dy = stageTarget.y - eyePosition.y;
  const dz = stageTarget.z - eyePosition.z;
  const distanceMeters = Number(Math.sqrt(dx * dx + dy * dy + dz * dz).toFixed(3));

  const norm = distanceMeters > 0 ? distanceMeters : 1;
  const direction = {
    x: Number((dx / norm).toFixed(4)),
    y: Number((dy / norm).toFixed(4)),
    z: Number((dz / norm).toFixed(4)),
  };

  const yawDeg = Number(((Math.atan2(dx, -dz) * 180) / Math.PI).toFixed(2));
  const horiz = Math.sqrt(dx * dx + dz * dz) || 1;
  const pitchDeg = Number(((Math.atan2(dy, horiz) * 180) / Math.PI).toFixed(2));

  const isApproximate = true; // Procedural/no ray-traced occlusion mesh validation
  const note = hasExplicitStage
    ? `Approximate geometric sightline (${distanceMeters}m to stage).`
    : `Approximate geometric sightline (${distanceMeters}m to default stage origin; no stage feature configured).`;

  return {
    eyePosition,
    stageTarget,
    direction,
    distanceMeters,
    yawDeg,
    pitchDeg,
    isApproximate,
    note,
  };
}
