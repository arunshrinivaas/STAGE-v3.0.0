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

export interface SeatMediaResolution {
  asset: VenueGeometryAsset | null;
  kind: "panorama_360" | "photo" | "none";
  resolvedUrl: string | null;
  isExactSeatMatch: boolean;
  reason: string | null;
}

export interface OutdoorViewpoint {
  id: string;
  name: string;
  x_m: number;
  y_m: number;
  z_m: number;
  yaw_deg: number;
  resolvedUrl: string;
  neighbors: string[];
  source: string;
}

export interface StreetViewRef {
  id: string;
  lat: number;
  lng: number;
  pano_id?: string;
  heading: number;
  pitch: number;
  label: string;
}

/**
 * Validate whether a media/panorama asset URI is browser-loadable and authorized.
 */
export function validateMediaAssetUri(asset?: VenueGeometryAsset | null): AssetValidationResult {
  if (!asset) {
    return { isLoadable: false, resolvedUrl: null, reason: "No media asset provided." };
  }
  if (asset.metadata_json?.authorized === false) {
    return { isLoadable: false, resolvedUrl: null, reason: "Media asset is not authorized for display." };
  }
  const uri = (asset.storage_uri || "").trim();
  if (!uri) {
    return { isLoadable: false, resolvedUrl: null, reason: "Media storage_uri is empty." };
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
        reason: `Media URI protocol '${parsed.protocol}' is not permitted.`,
      };
    }
    return { isLoadable: true, resolvedUrl: parsed.toString(), reason: null };
  } catch {
    return { isLoadable: false, resolvedUrl: null, reason: "Invalid media URI format." };
  }
}

/**
 * Resolve an authorized seat-view photograph or 360-degree panorama from registered layout assets.
 * Never fabricates imagery when no asset exists.
 */
export function resolveSeatMediaAsset(
  seat: Pick<VenueSeat, "id" | "section_id" | "row_id">,
  assets: VenueGeometryAsset[] = [],
  rowLabel?: string
): SeatMediaResolution {
  const candidates = assets.filter(
    (a) =>
      a.asset_type === "seat_panorama_360" ||
      a.asset_type === "seat_photo" ||
      a.metadata_json?.seat_id === seat.id
  );

  const exactPano = candidates.find(
    (a) => a.metadata_json?.seat_id === seat.id && (a.asset_type === "seat_panorama_360" || a.metadata_json?.is_360 === true)
  );
  if (exactPano) {
    const check = validateMediaAssetUri(exactPano);
    if (check.isLoadable && check.resolvedUrl) {
      return { asset: exactPano, kind: "panorama_360", resolvedUrl: check.resolvedUrl, isExactSeatMatch: true, reason: null };
    }
    return { asset: exactPano, kind: "none", resolvedUrl: null, isExactSeatMatch: true, reason: check.reason };
  }

  const exactPhoto = candidates.find((a) => a.metadata_json?.seat_id === seat.id);
  if (exactPhoto) {
    const check = validateMediaAssetUri(exactPhoto);
    if (check.isLoadable && check.resolvedUrl) {
      return { asset: exactPhoto, kind: "photo", resolvedUrl: check.resolvedUrl, isExactSeatMatch: true, reason: null };
    }
    return { asset: exactPhoto, kind: "none", resolvedUrl: null, isExactSeatMatch: true, reason: check.reason };
  }

  const rowMatch = candidates.find(
    (a) =>
      a.metadata_json?.section_id === seat.section_id &&
      (!a.metadata_json?.row_label || (rowLabel && a.metadata_json?.row_label === rowLabel))
  );
  if (rowMatch) {
    const check = validateMediaAssetUri(rowMatch);
    const is360 = rowMatch.asset_type === "seat_panorama_360" || rowMatch.metadata_json?.is_360 === true;
    if (check.isLoadable && check.resolvedUrl) {
      return {
        asset: rowMatch,
        kind: is360 ? "panorama_360" : "photo",
        resolvedUrl: check.resolvedUrl,
        isExactSeatMatch: false,
        reason: null,
      };
    }
    return { asset: rowMatch, kind: "none", resolvedUrl: null, isExactSeatMatch: false, reason: check.reason };
  }

  return {
    asset: null,
    kind: "none",
    resolvedUrl: null,
    isExactSeatMatch: false,
    reason: "No verified seat-view photograph or 360° panorama has been uploaded for this seat or section.",
  };
}

/**
 * Extract authorized outdoor 360 viewpoints and Street View references from layout assets.
 */
export function resolveOutdoorExploreAssets(assets: VenueGeometryAsset[] = []): {
  viewpoints: OutdoorViewpoint[];
  streetViewRefs: StreetViewRef[];
} {
  const viewpoints: OutdoorViewpoint[] = [];
  const streetViewRefs: StreetViewRef[] = [];

  for (const a of assets) {
    if (a.metadata_json?.authorized === false) continue;
    if (a.asset_type === "outdoor_panorama_360") {
      const check = validateMediaAssetUri(a);
      if (check.isLoadable && check.resolvedUrl) {
        viewpoints.push({
          id: a.id,
          name: String(a.metadata_json?.viewpoint_name || a.asset_version || "Outdoor Viewpoint"),
          x_m: Number(a.metadata_json?.x_m ?? 0),
          y_m: Number(a.metadata_json?.y_m ?? 1.6),
          z_m: Number(a.metadata_json?.z_m ?? 0),
          yaw_deg: Number(a.metadata_json?.yaw_deg ?? 0),
          resolvedUrl: check.resolvedUrl,
          neighbors: Array.isArray(a.metadata_json?.neighbors)
            ? a.metadata_json.neighbors.map(String)
            : [],
          source: String(a.metadata_json?.source || "Venue-supplied 360° Panorama"),
        });
      }
    } else if (a.asset_type === "street_view_ref") {
      const lat = Number(a.metadata_json?.lat);
      const lng = Number(a.metadata_json?.lng);
      if (Number.isFinite(lat) && Number.isFinite(lng)) {
        streetViewRefs.push({
          id: a.id,
          lat,
          lng,
          pano_id: a.metadata_json?.pano_id ? String(a.metadata_json.pano_id) : undefined,
          heading: Number(a.metadata_json?.heading ?? 0),
          pitch: Number(a.metadata_json?.pitch ?? 0),
          label: String(a.metadata_json?.viewpoint_name || "Street View Point"),
        });
      }
    }
  }
  return { viewpoints, streetViewRefs };
}

/**
 * Compute stage-facing yaw angle (degrees) for a seat when explicit yaw_deg is 0/unset.
 */
export function computeSeatYawTowardStage(
  seat: Pick<VenueSeat, "x_m" | "y_m" | "z_m" | "yaw_deg">,
  features: VenueSpatialFeature[],
  transform?: LayoutTransform | null
): number {
  if (seat.yaw_deg && Math.abs(seat.yaw_deg) > 0.01) {
    return seat.yaw_deg;
  }
  const { target } = resolveStageTarget(features);
  const sPos = canonicalToThree(seat.x_m, seat.y_m, seat.z_m, transform);
  const tPos = canonicalToThree(target.x, target.y, target.z, transform);
  const dx = tPos.x - sPos.x;
  const dz = tPos.z - sPos.z;
  return Number(((Math.atan2(-dx, -dz) * 180) / Math.PI).toFixed(2));
}
