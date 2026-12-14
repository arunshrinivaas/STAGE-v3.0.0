"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  VenueLayoutDetail,
  VenueSeat,
  VenueSection,
  VenueSpatialFeature,
  VenueZone,
} from "@/types";
import {
  CanvasViewport,
  canvasToWorld,
  isPointWithinBounds,
  snapToGrid,
  worldToCanvas,
} from "@/lib/venueview/coordinates";

export type EditorTool =
  | "select"
  | "pan"
  | "place_stage"
  | "place_section"
  | "place_zone"
  | "place_seat"
  | "place_entrance"
  | "place_exit"
  | "place_accessible"
  | "place_restroom"
  | "place_feature";

export type SelectedEntity =
  | { kind: "section"; item: VenueSection }
  | { kind: "zone"; item: VenueZone }
  | { kind: "seat"; item: VenueSeat }
  | { kind: "feature"; item: VenueSpatialFeature }
  | null;

interface VenueViewCanvasProps {
  detail: VenueLayoutDetail | null;
  activeTool: EditorTool;
  selected: SelectedEntity;
  viewport: CanvasViewport;
  showGrid: boolean;
  gridSpacingM: number;
  snapEnabled: boolean;
  activeLevelId: string | "all";
  isReadOnly: boolean;
  onViewportChange: (next: CanvasViewport) => void;
  onSelect: (entity: SelectedEntity) => void;
  onPlaceAt: (tool: EditorTool, x_m: number, z_m: number) => void;
  onMoveEntity: (
    kind: "section" | "zone" | "seat" | "feature",
    id: string,
    x_m: number,
    z_m: number
  ) => void;
}

const FEATURE_COLORS: Record<string, { fill: string; stroke: string; label: string }> = {
  stage: { fill: "rgba(200, 90, 50, 0.22)", stroke: "#C85A32", label: "STAGE" },
  entrance: { fill: "rgba(16, 185, 129, 0.22)", stroke: "#059669", label: "IN" },
  exit: { fill: "rgba(239, 68, 68, 0.20)", stroke: "#DC2626", label: "EXIT" },
  accessible_facility: { fill: "rgba(37, 99, 235, 0.22)", stroke: "#2563EB", label: "ADA" },
  restroom: { fill: "rgba(107, 114, 128, 0.20)", stroke: "#4B5563", label: "WC" },
  spatial_feature: { fill: "rgba(139, 92, 246, 0.18)", stroke: "#7C3AED", label: "FEAT" },
};

export function VenueViewCanvas({
  detail,
  activeTool,
  selected,
  viewport,
  showGrid,
  gridSpacingM,
  snapEnabled,
  activeLevelId,
  isReadOnly,
  onViewportChange,
  onSelect,
  onPlaceAt,
  onMoveEntity,
}: VenueViewCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [cursorWorld, setCursorWorld] = useState<{ x_m: number; z_m: number }>({ x_m: 0, z_m: 0 });

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (rect && rect.width > 0 && rect.height > 0) {
        onViewportChange({
          ...viewport,
          width: Math.round(rect.width),
          height: Math.round(rect.height),
        });
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [viewport.panX, viewport.panY, viewport.zoom, viewport.pixelsPerMeter]);
  const [dragState, setDragState] = useState<
    | { mode: "pan"; startPx: number; startPy: number; origPanX: number; origPanY: number }
    | {
        mode: "move";
        kind: "section" | "zone" | "seat" | "feature";
        id: string;
        origX: number;
        origZ: number;
        curX: number;
        curZ: number;
        startWorldX: number;
        startWorldZ: number;
      }
    | null
  >(null);

  const scale = viewport.pixelsPerMeter * viewport.zoom;
  const bounds = detail?.layout.bounds_json;

  const gridLines = useMemo(() => {
    if (!showGrid || gridSpacingM <= 0) return { vertical: [], horizontal: [] };
    const topLeft = canvasToWorld(0, 0, viewport);
    const bottomRight = canvasToWorld(viewport.width, viewport.height, viewport);
    const minX = Math.floor(topLeft.x_m / gridSpacingM) * gridSpacingM;
    const maxX = Math.ceil(bottomRight.x_m / gridSpacingM) * gridSpacingM;
    const minZ = Math.floor(topLeft.z_m / gridSpacingM) * gridSpacingM;
    const maxZ = Math.ceil(bottomRight.z_m / gridSpacingM) * gridSpacingM;

    const vertical: Array<{ x_m: number; px: number }> = [];
    for (let x = minX; x <= maxX && vertical.length < 180; x += gridSpacingM) {
      const xr = Number(x.toFixed(4));
      vertical.push({ x_m: xr, px: worldToCanvas(xr, 0, viewport).px });
    }

    const horizontal: Array<{ z_m: number; py: number }> = [];
    for (let z = minZ; z <= maxZ && horizontal.length < 180; z += gridSpacingM) {
      const zr = Number(z.toFixed(4));
      horizontal.push({ z_m: zr, py: worldToCanvas(0, zr, viewport).py });
    }
    return { vertical, horizontal };
  }, [showGrid, gridSpacingM, viewport]);

  const getLocalCoords = (e: React.PointerEvent<SVGSVGElement>) => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect) return { px: 0, py: 0 };
    return { px: e.clientX - rect.left, py: e.clientY - rect.top };
  };

  const handlePointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    const { px, py } = getLocalCoords(e);
    const world = canvasToWorld(px, py, viewport);

    if (activeTool === "pan" || e.button === 1) {
      e.currentTarget.setPointerCapture(e.pointerId);
      setDragState({
        mode: "pan",
        startPx: px,
        startPy: py,
        origPanX: viewport.panX,
        origPanY: viewport.panY,
      });
      return;
    }

    if (activeTool !== "select") {
      if (isReadOnly) return;
      const sx = snapToGrid(world.x_m, gridSpacingM, snapEnabled);
      const sz = snapToGrid(world.z_m, gridSpacingM, snapEnabled);
      onPlaceAt(activeTool, sx, sz);
      return;
    }

    // Clicked empty canvas in select mode
    if (e.target === svgRef.current || (e.target as Element).getAttribute("data-canvas-bg") === "true") {
      onSelect(null);
    }
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const { px, py } = getLocalCoords(e);
    const world = canvasToWorld(px, py, viewport);
    setCursorWorld({
      x_m: snapToGrid(world.x_m, gridSpacingM, snapEnabled),
      z_m: snapToGrid(world.z_m, gridSpacingM, snapEnabled),
    });

    if (!dragState) return;
    if (dragState.mode === "pan") {
      onViewportChange({
        ...viewport,
        panX: dragState.origPanX + (px - dragState.startPx),
        panY: dragState.origPanY + (py - dragState.startPy),
      });
    } else if (dragState.mode === "move") {
      const dx = world.x_m - dragState.startWorldX;
      const dz = world.z_m - dragState.startWorldZ;
      setDragState({
        ...dragState,
        curX: snapToGrid(dragState.origX + dx, gridSpacingM, snapEnabled),
        curZ: snapToGrid(dragState.origZ + dz, gridSpacingM, snapEnabled),
      });
    }
  };

  const handlePointerUp = () => {
    if (dragState?.mode === "move") {
      if (dragState.curX !== dragState.origX || dragState.curZ !== dragState.origZ) {
        onMoveEntity(dragState.kind, dragState.id, dragState.curX, dragState.curZ);
      }
    }
    setDragState(null);
  };

  const handleWheel = (e: React.WheelEvent<SVGSVGElement>) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.1 : 0.9;
    const nextZoom = Math.min(4.0, Math.max(0.25, Number((viewport.zoom * factor).toFixed(3))));
    onViewportChange({ ...viewport, zoom: nextZoom });
  };

  const startEntityDrag = (
    e: React.PointerEvent,
    kind: "section" | "zone" | "seat" | "feature",
    id: string,
    origX: number,
    origZ: number,
    entity: SelectedEntity
  ) => {
    if (activeTool !== "select") return;
    e.stopPropagation();
    onSelect(entity);
    if (isReadOnly) return;
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect) return;
    const px = e.clientX - rect.left;
    const py = e.clientY - rect.top;
    const w = canvasToWorld(px, py, viewport);
    setDragState({
      mode: "move",
      kind,
      id,
      origX,
      origZ,
      curX: origX,
      curZ: origZ,
      startWorldX: w.x_m,
      startWorldZ: w.z_m,
    });
  };

  const origin = worldToCanvas(0, 0, viewport);
  const boundsW = (bounds?.width_m || 40) * scale;
  const boundsD = (bounds?.depth_m || 50) * scale;

  const visibleSections = (detail?.sections || []).filter(
    (s) => activeLevelId === "all" || !s.level_id || s.level_id === activeLevelId
  );
  const visibleSectionIds = new Set(visibleSections.map((s) => s.id));
  const visibleZones = (detail?.zones || []).filter((z) => visibleSectionIds.has(z.section_id));
  const visibleSeats = (detail?.seats || []).filter((s) => visibleSectionIds.has(s.section_id));
  const visibleFeatures = (detail?.spatial_features || []).filter(
    (f) => activeLevelId === "all" || !f.level_id || f.level_id === activeLevelId
  );

  return (
    <div
      ref={containerRef}
      className="relative w-full h-[clamp(340px,55vh,600px)] bg-[#FAF8F4] border border-[#E2DDD2] rounded-xl overflow-hidden select-none"
    >
      <svg
        ref={svgRef}
        data-testid="venueview-canvas"
        role="application"
        aria-label="VenueView 2D spatial layout canvas in metres"
        className={`w-full h-full ${
          activeTool === "pan"
            ? "cursor-grab active:cursor-grabbing"
            : activeTool === "select"
            ? "cursor-default"
            : "cursor-crosshair"
        }`}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onWheel={handleWheel}
      >
        <rect
          data-canvas-bg="true"
          x={0}
          y={0}
          width={viewport.width}
          height={viewport.height}
          fill="#FAF8F4"
        />

        {/* Metric Grid */}
        {gridLines.vertical.map((g) => (
          <line
            key={`vx-${g.x_m}`}
            x1={g.px}
            y1={0}
            x2={g.px}
            y2={viewport.height}
            stroke={g.x_m === 0 ? "#D6CFC2" : "#ECE7DC"}
            strokeWidth={g.x_m === 0 ? 1.5 : 1}
          />
        ))}
        {gridLines.horizontal.map((g) => (
          <line
            key={`hz-${g.z_m}`}
            x1={0}
            y1={g.py}
            x2={viewport.width}
            y2={g.py}
            stroke={g.z_m === 0 ? "#D6CFC2" : "#ECE7DC"}
            strokeWidth={g.z_m === 0 ? 1.5 : 1}
          />
        ))}

        {/* Venue Bounds Rectangle */}
        {bounds?.width_m && bounds?.depth_m ? (
          <rect
            data-canvas-bg="true"
            x={origin.px - boundsW / 2}
            y={origin.py - boundsD / 2}
            width={boundsW}
            height={boundsD}
            fill="rgba(255,255,255,0.45)"
            stroke="#9C9588"
            strokeWidth={1.5}
            strokeDasharray="6 4"
          />
        ) : null}

        {/* Stage Lip Origin (0,0) */}
        <g pointerEvents="none">
          <circle cx={origin.px} cy={origin.py} r={4} fill="#C85A32" />
          <text
            x={origin.px + 8}
            y={origin.py - 6}
            fontSize={10}
            fill="#8E897F"
            fontFamily="monospace"
          >
            Origin (0,0)
          </text>
        </g>

        {/* Sections */}
        {visibleSections.map((sec) => {
          const isMoving = dragState?.mode === "move" && dragState.kind === "section" && dragState.id === sec.id;
          const x_m = isMoving ? dragState.curX : Number(sec.position_json?.x ?? 0);
          const z_m = isMoving ? dragState.curZ : Number(sec.position_json?.z ?? 0);
          const rot = Number(sec.position_json?.rotation_deg ?? 0);
          const wPx = Number(sec.dimensions_json?.width_m ?? 10) * scale;
          const dPx = Number(sec.dimensions_json?.depth_m ?? 8) * scale;
          const c = worldToCanvas(x_m, z_m, viewport);
          const isSel = selected?.kind === "section" && selected.item.id === sec.id;
          const oob = !isPointWithinBounds(x_m, z_m, bounds);

          return (
            <g
              key={sec.id}
              data-entity-id={sec.id}
              transform={`translate(${c.px}, ${c.py}) rotate(${rot})`}
              onPointerDown={(e) =>
                startEntityDrag(e, "section", sec.id, x_m, z_m, { kind: "section", item: sec })
              }
              className="cursor-pointer"
            >
              <rect
                x={-wPx / 2}
                y={-dPx / 2}
                width={wPx}
                height={dPx}
                rx={4}
                fill={sec.is_active ? "rgba(59, 130, 246, 0.10)" : "rgba(156, 163, 175, 0.15)"}
                stroke={oob ? "#DC2626" : isSel ? "#191817" : "#3B82F6"}
                strokeWidth={isSel ? 2.5 : 1.5}
              />
              <text
                x={0}
                y={-dPx / 2 + 14}
                textAnchor="middle"
                fontSize={11}
                fontWeight={600}
                fill="#191817"
              >
                {sec.code} ({sec.name})
              </text>
            </g>
          );
        })}

        {/* Standing / GA Zones */}
        {visibleZones.map((zone) => {
          const isMoving = dragState?.mode === "move" && dragState.kind === "zone" && dragState.id === zone.id;
          const x_m = isMoving ? dragState.curX : Number(zone.position_json?.x ?? 0);
          const z_m = isMoving ? dragState.curZ : Number(zone.position_json?.z ?? 0);
          const rot = Number(zone.position_json?.rotation_deg ?? 0);
          const wPx = Number(zone.dimensions_json?.width_m ?? 6) * scale;
          const dPx = Number(zone.dimensions_json?.depth_m ?? 4) * scale;
          const c = worldToCanvas(x_m, z_m, viewport);
          const isSel = selected?.kind === "zone" && selected.item.id === zone.id;
          const oob = !isPointWithinBounds(x_m, z_m, bounds);

          return (
            <g
              key={zone.id}
              data-entity-id={zone.id}
              transform={`translate(${c.px}, ${c.py}) rotate(${rot})`}
              onPointerDown={(e) =>
                startEntityDrag(e, "zone", zone.id, x_m, z_m, { kind: "zone", item: zone })
              }
              className="cursor-pointer"
            >
              <rect
                x={-wPx / 2}
                y={-dPx / 2}
                width={wPx}
                height={dPx}
                rx={4}
                fill={zone.is_active ? "rgba(16, 185, 129, 0.18)" : "rgba(156, 163, 175, 0.15)"}
                stroke={oob ? "#DC2626" : isSel ? "#191817" : "#059669"}
                strokeWidth={isSel ? 2.5 : 1.5}
                strokeDasharray="4 2"
              />
              <text x={0} y={4} textAnchor="middle" fontSize={10} fontWeight={600} fill="#065F46">
                {zone.name} · {zone.capacity} GA
              </text>
            </g>
          );
        })}

        {/* Spatial Features (Stage, Entrances, Exits, Facilities) */}
        {visibleFeatures.map((feat) => {
          const isMoving = dragState?.mode === "move" && dragState.kind === "feature" && dragState.id === feat.id;
          const x_m = isMoving ? dragState.curX : feat.x_m;
          const z_m = isMoving ? dragState.curZ : feat.z_m;
          const rot = Number(feat.metadata_json?.rotation_deg ?? 0);
          const wPx = Number(feat.dimensions_json?.width_m ?? 2) * scale;
          const dPx = Number(feat.dimensions_json?.depth_m ?? 2) * scale;
          const c = worldToCanvas(x_m, z_m, viewport);
          const isSel = selected?.kind === "feature" && selected.item.id === feat.id;
          const oob = !isPointWithinBounds(x_m, z_m, bounds);
          const style = FEATURE_COLORS[feat.feature_type] || FEATURE_COLORS.spatial_feature;

          return (
            <g
              key={feat.id}
              data-entity-id={feat.id}
              transform={`translate(${c.px}, ${c.py}) rotate(${rot})`}
              onPointerDown={(e) =>
                startEntityDrag(e, "feature", feat.id, x_m, z_m, { kind: "feature", item: feat })
              }
              className="cursor-pointer"
            >
              <rect
                x={-wPx / 2}
                y={-dPx / 2}
                width={wPx}
                height={dPx}
                rx={3}
                fill={style.fill}
                stroke={oob ? "#DC2626" : isSel ? "#191817" : style.stroke}
                strokeWidth={isSel ? 2.5 : 1.5}
              />
              <text x={0} y={4} textAnchor="middle" fontSize={10} fontWeight={700} fill="#191817">
                {feat.name}
              </text>
            </g>
          );
        })}

        {/* Individual Seats */}
        {visibleSeats.map((seat) => {
          const isMoving = dragState?.mode === "move" && dragState.kind === "seat" && dragState.id === seat.id;
          const x_m = isMoving ? dragState.curX : seat.x_m;
          const z_m = isMoving ? dragState.curZ : seat.z_m;
          const c = worldToCanvas(x_m, z_m, viewport);
          const r = Math.max(4.5, Math.min(9, scale * 0.25));
          const isSel = selected?.kind === "seat" && selected.item.id === seat.id;
          const oob = !isPointWithinBounds(x_m, z_m, bounds);

          return (
            <g
              key={seat.id}
              data-entity-id={seat.id}
              data-seat-code={seat.seat_code}
              transform={`translate(${c.px}, ${c.py}) rotate(${seat.yaw_deg})`}
              onPointerDown={(e) =>
                startEntityDrag(e, "seat", seat.id, x_m, z_m, { kind: "seat", item: seat })
              }
              className="cursor-pointer"
            >
              <circle
                cx={0}
                cy={0}
                r={r}
                fill={
                  !seat.is_active
                    ? "#D1D5DB"
                    : seat.is_accessible
                    ? "#2563EB"
                    : "#C85A32"
                }
                stroke={oob ? "#DC2626" : isSel ? "#191817" : "#FFFFFF"}
                strokeWidth={isSel ? 2.5 : 1}
              />
              {viewport.zoom >= 0.9 && (
                <text
                  x={0}
                  y={3}
                  textAnchor="middle"
                  fontSize={8}
                  fill="#FFFFFF"
                  fontWeight={700}
                  pointerEvents="none"
                >
                  {seat.seat_label}
                </text>
              )}
            </g>
          );
        })}
      </svg>

      {/* World Coordinate HUD */}
      <div className="pointer-events-none absolute bottom-3 left-3 bg-[#191817]/85 text-[#FAFAF7] text-xs font-mono px-3 py-1.5 rounded-md flex items-center gap-3">
        <span>X: {cursorWorld.x_m.toFixed(2)}m</span>
        <span>Z: {cursorWorld.z_m.toFixed(2)}m</span>
        <span>Zoom: {Math.round(viewport.zoom * 100)}%</span>
        <span>Grid: {gridSpacingM}m {snapEnabled ? "(Snap)" : ""}</span>
      </div>
    </div>
  );
}
