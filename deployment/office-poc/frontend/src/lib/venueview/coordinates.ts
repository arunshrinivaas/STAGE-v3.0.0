import { VenueViewBounds } from "@/types";

export interface CanvasViewport {
  width: number;
  height: number;
  panX: number;
  panY: number;
  zoom: number;
  pixelsPerMeter: number;
}

export interface WorldPoint {
  x_m: number;
  z_m: number;
}

export interface CanvasPoint {
  px: number;
  py: number;
}

export const DEFAULT_PIXELS_PER_METER = 18;

/**
 * Convert canonical right-handed Y-up world coordinates (x_m, z_m in metres)
 * into 2D canvas pixel coordinates (px, py).
 * World origin (0, 0) is the center-front of the stage lip.
 */
export function worldToCanvas(
  x_m: number,
  z_m: number,
  viewport: CanvasViewport
): CanvasPoint {
  const scale = viewport.pixelsPerMeter * viewport.zoom;
  return {
    px: viewport.width / 2 + viewport.panX + x_m * scale,
    py: viewport.height / 2 + viewport.panY + z_m * scale,
  };
}

/**
 * Exact inverse of worldToCanvas: convert canvas pixel coordinates (px, py)
 * back into canonical world metres (x_m, z_m).
 */
export function canvasToWorld(
  px: number,
  py: number,
  viewport: CanvasViewport
): WorldPoint {
  const scale = viewport.pixelsPerMeter * viewport.zoom;
  if (scale <= 0) {
    return { x_m: 0, z_m: 0 };
  }
  return {
    x_m: Number(((px - viewport.width / 2 - viewport.panX) / scale).toFixed(4)),
    z_m: Number(((py - viewport.height / 2 - viewport.panY) / scale).toFixed(4)),
  };
}

/**
 * Snap a metric coordinate to the nearest grid interval when enabled.
 */
export function snapToGrid(
  valueM: number,
  gridSpacingM: number,
  enabled: boolean
): number {
  if (!enabled || gridSpacingM <= 0) {
    return Number(valueM.toFixed(4));
  }
  const snapped = Math.round(valueM / gridSpacingM) * gridSpacingM;
  return Number(snapped.toFixed(4));
}

/**
 * Check whether a world coordinate (x_m, z_m) lies within centered layout bounds.
 */
export function isPointWithinBounds(
  x_m: number,
  z_m: number,
  bounds?: Partial<VenueViewBounds> | null
): boolean {
  if (!bounds || !bounds.width_m || !bounds.depth_m || bounds.width_m <= 0 || bounds.depth_m <= 0) {
    return true;
  }
  return Math.abs(x_m) <= bounds.width_m / 2 && Math.abs(z_m) <= bounds.depth_m / 2;
}

/**
 * Compute world coordinates (x_m, z_m) for a linear row of seats centered at (originX, originZ).
 */
export function computeSeatRowPositions(
  originX: number,
  originZ: number,
  seatCount: number,
  spacingM: number,
  orientationDeg: number
): WorldPoint[] {
  const rad = (orientationDeg * Math.PI) / 180;
  const cosA = Math.cos(rad);
  const sinA = Math.sin(rad);
  const points: WorldPoint[] = [];
  for (let i = 0; i < seatCount; i += 1) {
    const offset = (i - (seatCount - 1) / 2) * spacingM;
    points.push({
      x_m: Number((originX + offset * cosA).toFixed(4)),
      z_m: Number((originZ + offset * sinA).toFixed(4)),
    });
  }
  return points;
}
