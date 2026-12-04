"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/services/api";
import {
  EventSeatInventoryItem,
  EventSectionInventoryItem,
  EventVenueViewerData,
  SeatDisplayStatus,
  VenueSeat,
  VenueViewHold,
} from "@/types";
import {
  CanvasViewport,
  DEFAULT_PIXELS_PER_METER,
  worldToCanvas,
} from "@/lib/venueview/coordinates";
import { VenueView3DViewer } from "./VenueView3DViewer";

interface VenueViewAudienceViewerProps {
  eventId: string;
  onHoldConfirmedForCheckout?: (hold: VenueViewHold, seatLabels: string[]) => void;
  onNoLayoutFallback?: () => void;
}

const STATUS_STYLE: Record<
  SeatDisplayStatus,
  { fill: string; stroke: string; label: string; selectable: boolean }
> = {
  available: { fill: "#10B981", stroke: "#047857", label: "Available", selectable: true },
  selected_by_user: { fill: "#C85A32", stroke: "#191817", label: "Selected / Held by You", selectable: true },
  held: { fill: "#F59E0B", stroke: "#B45309", label: "Temporarily Held", selectable: false },
  booked: { fill: "#64748B", stroke: "#334155", label: "Booked", selectable: false },
  unavailable: { fill: "#D1D5DB", stroke: "#9CA3AF", label: "Unavailable", selectable: false },
  restricted: { fill: "#FB923C", stroke: "#C2410C", label: "Restricted View", selectable: false },
};

export function VenueViewAudienceViewer({
  eventId,
  onHoldConfirmedForCheckout,
  onNoLayoutFallback,
}: VenueViewAudienceViewerProps) {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const canvasContainerRef = useRef<HTMLDivElement | null>(null);
  const [viewer, setViewer] = useState<EventVenueViewerData | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  const [activeLevelId, setActiveLevelId] = useState<string | "all">("all");
  const [viewMode, setViewMode] = useState<"2d" | "3d">("2d");
  const [activeSectionId, setActiveSectionId] = useState<string>("");
  const [selectedSeatIds, setSelectedSeatIds] = useState<string[]>([]);
  const [gaQuantity, setGaQuantity] = useState<number>(1);
  const [hoveredSeat, setHoveredSeat] = useState<{
    seat: VenueSeat;
    inv?: EventSeatInventoryItem;
  } | null>(null);

  const [viewport, setViewport] = useState<CanvasViewport>({
    width: 640,
    height: 420,
    panX: 0,
    panY: 0,
    zoom: 1,
    pixelsPerMeter: DEFAULT_PIXELS_PER_METER,
  });
  const [panDrag, setPanDrag] = useState<{
    startPx: number;
    startPy: number;
    origPanX: number;
    origPanY: number;
  } | null>(null);

  const loadViewer = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const data = await api.getEventVenueViewer(eventId);
      setViewer(data);
      if (!data.has_venue_layout) {
        onNoLayoutFallback?.();
      } else if (data.sections.length > 0) {
        setActiveSectionId((prev) =>
          data.sections.some((s) => s.id === prev) ? prev : data.sections[0].id
        );
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to load venue map.");
    } finally {
      setLoading(false);
    }
  }, [eventId, onNoLayoutFallback]);

  useEffect(() => {
    loadViewer();
  }, [loadViewer]);

  useEffect(() => {
    const el = canvasContainerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const updateSize = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        setViewport((v) => ({
          ...v,
          width: Math.round(rect.width),
          height: Math.round(rect.height),
        }));
      }
    };
    updateSize();
    const ro = new ResizeObserver(() => updateSize());
    ro.observe(el);
    return () => ro.disconnect();
  }, [viewer, viewMode]);

  const seatInvMap = useMemo(() => {
    const map = new Map<string, EventSeatInventoryItem>();
    for (const item of viewer?.seat_inventory || []) {
      map.set(item.seat_id, item);
    }
    return map;
  }, [viewer]);

  const secInvMap = useMemo(() => {
    const map = new Map<string, EventSectionInventoryItem>();
    for (const item of viewer?.section_inventory || []) {
      map.set(item.section_id, item);
    }
    return map;
  }, [viewer]);

  const activeHold: VenueViewHold | null = viewer?.my_holds?.[0] ?? null;

  const toggleSeatSelection = (seat: VenueSeat, inv?: EventSeatInventoryItem) => {
    if (activeHold) {
      setStatusMsg("Release your active hold first to modify seat selection.");
      return;
    }
    if (!inv || !inv.is_bookable || inv.display_status !== "available") {
      setStatusMsg(`Seat ${seat.seat_code} is ${inv?.display_status || "unavailable"}.`);
      return;
    }
    setActiveSectionId(seat.section_id);
    setSelectedSeatIds((prev) => {
      if (prev.includes(seat.id)) {
        return prev.filter((id) => id !== seat.id);
      }
      if (prev.length >= 10) {
        setErrorMsg("Maximum 10 seats per reservation.");
        return prev;
      }
      // Keep selection within a single section per hold
      const filtered = prev.filter((id) => {
        const s = viewer?.seats.find((x) => x.id === id);
        return s?.section_id === seat.section_id;
      });
      return [...filtered, seat.id];
    });
  };

  const handleHoldSelection = async () => {
    if (!viewer || !activeSectionId) return;
    setIsBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const secInv = secInvMap.get(activeSectionId);
      const isReserved = secInv?.admission_type === "reserved_seating" || selectedSeatIds.length > 0;
      const idemKey = `hold-${eventId}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const hold = await api.createEventSeatHold(eventId, {
        section_id: activeSectionId,
        seat_ids: isReserved ? selectedSeatIds : undefined,
        quantity: isReserved ? selectedSeatIds.length : gaQuantity,
        idempotency_key: idemKey,
      });
      setSelectedSeatIds([]);
      await loadViewer();
      setStatusMsg(`Held ${hold.quantity} pass(es) until ${new Date(hold.expires_at).toLocaleTimeString()}.`);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to hold selected seats.");
      await loadViewer();
    } finally {
      setIsBusy(false);
    }
  };

  const handleReleaseHold = async (holdId: string) => {
    setIsBusy(true);
    setErrorMsg(null);
    try {
      await api.releaseEventSeatHold(holdId);
      await loadViewer();
      setStatusMsg("Seat hold released.");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to release hold.");
    } finally {
      setIsBusy(false);
    }
  };

  const handleProceedWithHold = () => {
    if (!activeHold || !viewer || !onHoldConfirmedForCheckout) return;
    const labels = activeHold.seat_ids_json.map(
      (sid) => viewer.seats.find((s) => s.id === sid)?.seat_code || sid
    );
    onHoldConfirmedForCheckout(activeHold, labels);
  };

  if (loading) {
    return (
      <div className="p-6 text-center text-sm text-[#6B655B]">
        Loading interactive venue layout & live availability...
      </div>
    );
  }

  if (!viewer || !viewer.has_venue_layout || !viewer.layout) {
    return null;
  }

  const scale = viewport.pixelsPerMeter * viewport.zoom;
  const origin = worldToCanvas(0, 0, viewport);
  const bounds = viewer.layout.bounds_json;
  const boundsW = (bounds?.width_m || 40) * scale;
  const boundsD = (bounds?.depth_m || 50) * scale;

  const activeSection = viewer.sections.find((s) => s.id === activeSectionId) || viewer.sections[0];
  const activeSecInv = activeSection ? secInvMap.get(activeSection.id) : undefined;
  const sectionSeats = viewer.seats.filter((s) => s.section_id === activeSection?.id);
  const visibleSections = viewer.sections.filter(
    (s) => activeLevelId === "all" || !s.level_id || s.level_id === activeLevelId
  );
  const visibleSectionIds = new Set(visibleSections.map((s) => s.id));
  const visibleSeats = viewer.seats.filter((s) => visibleSectionIds.has(s.section_id));
  const visibleZones = viewer.zones.filter((z) => visibleSectionIds.has(z.section_id));
  const visibleFeatures = viewer.spatial_features.filter(
    (f) => activeLevelId === "all" || !f.level_id || f.level_id === activeLevelId
  );

  return (
    <div className="space-y-4">
      {/* Live Status / Error Region */}
      <div aria-live="polite">
        {errorMsg && (
          <div role="alert" className="px-3 py-2 rounded-lg bg-red-50 border border-red-200 text-xs text-red-800">
            {errorMsg}
          </div>
        )}
        {statusMsg && !errorMsg && (
          <div role="status" className="px-3 py-2 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800">
            {statusMsg}
          </div>
        )}
        {!viewer.pricing.is_bookable && (
          <div role="alert" className="px-3 py-2 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-900">
            {viewer.pricing.reason || "Pricing is not configured for this event; seats cannot be booked yet."}
          </div>
        )}
      </div>

      {/* Availability Legend & Viewport Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2 bg-[#FAF8F4] border border-[#E8E5DC] rounded-xl p-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          {(Object.keys(STATUS_STYLE) as SeatDisplayStatus[]).map((key) => (
            <span key={key} className="inline-flex items-center gap-1.5">
              <span
                className="w-3 h-3 rounded-full inline-block border"
                style={{ backgroundColor: STATUS_STYLE[key].fill, borderColor: STATUS_STYLE[key].stroke }}
              />
              <span className="text-[#4A463F]">{STATUS_STYLE[key].label}</span>
            </span>
          ))}
        </div>

        <div className="flex items-center gap-1.5">
          <div className="inline-flex rounded-lg border border-[#D6CFC2] bg-white overflow-hidden mr-1" role="group" aria-label="View mode">
            <button
              type="button"
              aria-pressed={viewMode === "2d"}
              onClick={() => setViewMode("2d")}
              className={`px-2.5 py-1 text-xs font-medium ${
                viewMode === "2d" ? "bg-[#191817] text-white" : "text-[#4A463F] hover:bg-[#F4F2EC]"
              }`}
            >
              2D Map
            </button>
            <button
              type="button"
              aria-pressed={viewMode === "3d"}
              onClick={() => setViewMode("3d")}
              className={`px-2.5 py-1 text-xs font-medium ${
                viewMode === "3d" ? "bg-[#191817] text-white" : "text-[#4A463F] hover:bg-[#F4F2EC]"
              }`}
            >
              3D Digital Twin
            </button>
          </div>
          {viewer.levels.length > 0 && (
            <select
              aria-label="Filter by floor level"
              value={activeLevelId}
              onChange={(e) => setActiveLevelId(e.target.value)}
              className="border border-[#D6CFC2] rounded px-2 py-1 bg-white text-xs"
            >
              <option value="all">All Levels</option>
              {viewer.levels.map((lvl) => (
                <option key={lvl.id} value={lvl.id}>
                  {lvl.name}
                </option>
              ))}
            </select>
          )}
          <button
            type="button"
            onClick={() =>
              setViewport((v) => ({ ...v, zoom: Math.max(0.35, Number((v.zoom - 0.15).toFixed(2))) }))
            }
            className="px-2 py-1 border border-[#D6CFC2] rounded bg-white hover:bg-[#F4F2EC]"
          >
            Zoom -
          </button>
          <button
            type="button"
            onClick={() => setViewport((v) => ({ ...v, zoom: 1, panX: 0, panY: 0 }))}
            className="px-2 py-1 border border-[#D6CFC2] rounded bg-white hover:bg-[#F4F2EC]"
          >
            Reset
          </button>
          <button
            type="button"
            onClick={() =>
              setViewport((v) => ({ ...v, zoom: Math.min(3.5, Number((v.zoom + 0.15).toFixed(2))) }))
            }
            className="px-2 py-1 border border-[#D6CFC2] rounded bg-white hover:bg-[#F4F2EC]"
          >
            Zoom +
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* 2D / 3D Interactive Viewer */}
        <div className="lg:col-span-7 space-y-2">
          {viewMode === "3d" ? (
            <VenueView3DViewer
              viewer={viewer}
              selectedSeatIds={selectedSeatIds}
              activeSectionId={activeSectionId}
              activeLevelId={activeLevelId}
              onToggleSeat={toggleSeatSelection}
              onFallbackTo2D={() => setViewMode("2d")}
            />
          ) : (
          <div ref={canvasContainerRef} className="relative w-full h-[clamp(300px,45vh,420px)] bg-white border border-[#E2DDD2] rounded-xl overflow-hidden select-none">
            <svg
              ref={svgRef}
              data-testid="venueview-audience-canvas"
              role="img"
              aria-label={`Interactive 2D seating map for ${viewer.layout.name}`}
              className="w-full h-full cursor-grab active:cursor-grabbing"
              onPointerDown={(e) => {
                if (e.target === svgRef.current || (e.target as Element).getAttribute("data-bg") === "true") {
                  const rect = svgRef.current?.getBoundingClientRect();
                  if (!rect) return;
                  setPanDrag({
                    startPx: e.clientX - rect.left,
                    startPy: e.clientY - rect.top,
                    origPanX: viewport.panX,
                    origPanY: viewport.panY,
                  });
                }
              }}
              onPointerMove={(e) => {
                if (!panDrag) return;
                const rect = svgRef.current?.getBoundingClientRect();
                if (!rect) return;
                const px = e.clientX - rect.left;
                const py = e.clientY - rect.top;
                setViewport((v) => ({
                  ...v,
                  panX: panDrag.origPanX + (px - panDrag.startPx),
                  panY: panDrag.origPanY + (py - panDrag.startPy),
                }));
              }}
              onPointerUp={() => setPanDrag(null)}
            >
              <rect data-bg="true" x={0} y={0} width={viewport.width} height={viewport.height} fill="#FAF8F4" />

              {/* Venue Bounds */}
              {bounds?.width_m && bounds?.depth_m ? (
                <rect
                  data-bg="true"
                  x={origin.px - boundsW / 2}
                  y={origin.py - boundsD / 2}
                  width={boundsW}
                  height={boundsD}
                  fill="#FFFFFF"
                  stroke="#D6CFC2"
                  strokeWidth={1.5}
                />
              ) : null}

              {/* Sections */}
              {visibleSections.map((sec) => {
                const x_m = Number(sec.position_json?.x ?? 0);
                const z_m = Number(sec.position_json?.z ?? 0);
                const rot = Number(sec.position_json?.rotation_deg ?? 0);
                const wPx = Number(sec.dimensions_json?.width_m ?? 10) * scale;
                const dPx = Number(sec.dimensions_json?.depth_m ?? 8) * scale;
                const c = worldToCanvas(x_m, z_m, viewport);
                const isSel = sec.id === activeSectionId;

                return (
                  <g
                    key={sec.id}
                    transform={`translate(${c.px}, ${c.py}) rotate(${rot})`}
                    onClick={() => setActiveSectionId(sec.id)}
                    className="cursor-pointer"
                  >
                    <rect
                      x={-wPx / 2}
                      y={-dPx / 2}
                      width={wPx}
                      height={dPx}
                      rx={6}
                      fill={isSel ? "rgba(200, 90, 50, 0.08)" : "rgba(59, 130, 246, 0.05)"}
                      stroke={isSel ? "#C85A32" : "#93C5FD"}
                      strokeWidth={isSel ? 2 : 1}
                    />
                    <text x={0} y={-dPx / 2 + 13} textAnchor="middle" fontSize={10} fontWeight={600} fill="#4A463F">
                      {sec.name}
                    </text>
                  </g>
                );
              })}

              {/* GA Standing Zones */}
              {visibleZones.map((zone) => {
                const x_m = Number(zone.position_json?.x ?? 0);
                const z_m = Number(zone.position_json?.z ?? 0);
                const rot = Number(zone.position_json?.rotation_deg ?? 0);
                const wPx = Number(zone.dimensions_json?.width_m ?? 6) * scale;
                const dPx = Number(zone.dimensions_json?.depth_m ?? 4) * scale;
                const c = worldToCanvas(x_m, z_m, viewport);
                return (
                  <g
                    key={zone.id}
                    transform={`translate(${c.px}, ${c.py}) rotate(${rot})`}
                    onClick={() => setActiveSectionId(zone.section_id)}
                    className="cursor-pointer"
                  >
                    <rect
                      x={-wPx / 2}
                      y={-dPx / 2}
                      width={wPx}
                      height={dPx}
                      rx={4}
                      fill="rgba(16, 185, 129, 0.14)"
                      stroke="#059669"
                      strokeDasharray="4 2"
                    />
                    <text x={0} y={4} textAnchor="middle" fontSize={10} fontWeight={600} fill="#065F46">
                      {zone.name} (GA)
                    </text>
                  </g>
                );
              })}

              {/* Spatial Features (Stage, Entrances, Exits, Accessible Facilities) */}
              {visibleFeatures.map((feat) => {
                const c = worldToCanvas(feat.x_m, feat.z_m, viewport);
                const wPx = Number(feat.dimensions_json?.width_m ?? 2) * scale;
                const dPx = Number(feat.dimensions_json?.depth_m ?? 2) * scale;
                const rot = Number(feat.metadata_json?.rotation_deg ?? 0);
                const isStage = feat.feature_type === "stage";
                return (
                  <g key={feat.id} transform={`translate(${c.px}, ${c.py}) rotate(${rot})`} pointerEvents="none">
                    <rect
                      x={-wPx / 2}
                      y={-dPx / 2}
                      width={wPx}
                      height={dPx}
                      rx={4}
                      fill={isStage ? "#191817" : "rgba(107, 114, 128, 0.18)"}
                      stroke={isStage ? "#C85A32" : "#6B7280"}
                    />
                    <text
                      x={0}
                      y={4}
                      textAnchor="middle"
                      fontSize={9}
                      fontWeight={700}
                      fill={isStage ? "#FAFAF7" : "#191817"}
                    >
                      {feat.name}
                    </text>
                  </g>
                );
              })}

              {/* Individual Seats */}
              {visibleSeats.map((seat) => {
                const inv = seatInvMap.get(seat.id);
                const isLocallySelected = selectedSeatIds.includes(seat.id);
                const status: SeatDisplayStatus = isLocallySelected
                  ? "selected_by_user"
                  : inv?.display_status || "unavailable";
                const style = STATUS_STYLE[status];
                const c = worldToCanvas(seat.x_m, seat.z_m, viewport);
                const r = Math.max(5.5, Math.min(10, scale * 0.28));

                return (
                  <g
                    key={seat.id}
                    data-seat-id={seat.id}
                    data-seat-code={seat.seat_code}
                    data-seat-status={status}
                    transform={`translate(${c.px}, ${c.py})`}
                    onClick={() => toggleSeatSelection(seat, inv)}
                    onMouseEnter={() => setHoveredSeat({ seat, inv })}
                    onMouseLeave={() => setHoveredSeat(null)}
                    className={style.selectable ? "cursor-pointer" : "cursor-not-allowed"}
                  >
                    <circle
                      cx={0}
                      cy={0}
                      r={r}
                      fill={style.fill}
                      stroke={style.stroke}
                      strokeWidth={isLocallySelected ? 2.5 : 1}
                    />
                    <text x={0} y={3} textAnchor="middle" fontSize={8} fontWeight={700} fill="#FFFFFF" pointerEvents="none">
                      {seat.is_accessible ? "A" : seat.restricted_view ? "R" : seat.seat_label}
                    </text>
                  </g>
                );
              })}
            </svg>

            {hoveredSeat && (
              <div className="pointer-events-none absolute bottom-2 left-2 bg-[#191817]/90 text-white text-xs px-2.5 py-1.5 rounded-md">
                <span className="font-mono font-semibold">{hoveredSeat.seat.seat_code}</span>
                {" · "}
                <span>{STATUS_STYLE[hoveredSeat.inv?.display_status || "unavailable"].label}</span>
                {hoveredSeat.seat.is_accessible && " · Accessible"}
                {hoveredSeat.seat.restricted_view && " · Restricted View"}
                {hoveredSeat.inv && hoveredSeat.inv.price_amount > 0 && ` · ₹${hoveredSeat.inv.price_amount}`}
              </div>
            )}
          </div>
          )}
        </div>

        {/* Right Side: Section Summary, Accessible Textual Seat Selector & Hold Summary */}
        <div className="lg:col-span-5 space-y-3">
          {/* Section Inventory Summary */}
          <div className="bg-[#FAF8F4] border border-[#E8E5DC] rounded-xl p-3 space-y-2">
            <h3 className="text-xs font-bold uppercase tracking-wider text-[#6B655B]">
              Sections & Availability
            </h3>
            <div className="space-y-1.5">
              {viewer.sections.map((sec) => {
                const inv = secInvMap.get(sec.id);
                const isSel = sec.id === activeSectionId;
                return (
                  <button
                    key={sec.id}
                    type="button"
                    onClick={() => setActiveSectionId(sec.id)}
                    aria-pressed={isSel}
                    className={`w-full text-left p-2 rounded-lg border text-xs transition ${
                      isSel
                        ? "border-[#C85A32] bg-white shadow-2xs"
                        : "border-[#E2DDD2] bg-white/60 hover:bg-white"
                    }`}
                  >
                    <div className="flex items-center justify-between font-semibold text-[#191817]">
                      <span>
                        {sec.name} ({sec.code})
                      </span>
                      <span>
                        {viewer.pricing.is_free_booking
                          ? "Free RSVP"
                          : inv?.is_bookable
                          ? `₹${inv.price_amount}`
                          : "Unpriced"}
                      </span>
                    </div>
                    {inv && (
                      <div className="text-[11px] text-[#6B655B] mt-0.5 flex flex-wrap gap-2">
                        <span>Total: {inv.total_capacity}</span>
                        <span>Avail: {inv.available_capacity}</span>
                        <span>Held: {inv.held_capacity}</span>
                        <span>Booked: {inv.reserved_capacity}</span>
                      </div>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Accessible Textual Seat / GA Selection */}
          {activeSection && !activeHold && (
            <div className="bg-white border border-[#E8E5DC] rounded-xl p-3 space-y-2">
              <h3 className="text-xs font-bold uppercase tracking-wider text-[#6B655B]">
                Accessible Seat & Zone Selector — {activeSection.name}
              </h3>

              {activeSecInv?.admission_type === "general_admission" || sectionSeats.length === 0 ? (
                <div className="space-y-2">
                  <label htmlFor="vv-ga-qty" className="block text-xs text-[#4A463F]">
                    General Admission Passes (Avail: {activeSecInv?.available_capacity ?? 0})
                  </label>
                  <input
                    id="vv-ga-qty"
                    type="number"
                    min={1}
                    max={Math.min(10, Math.max(1, activeSecInv?.available_capacity ?? 1))}
                    value={gaQuantity}
                    onChange={(e) => setGaQuantity(Number(e.target.value))}
                    className="w-24 border border-[#D6CFC2] rounded px-2 py-1 text-sm"
                  />
                </div>
              ) : (
                <div className="max-h-36 overflow-y-auto grid grid-cols-2 gap-1.5 pr-1">
                  {sectionSeats.map((seat) => {
                    const inv = seatInvMap.get(seat.id);
                    const isChecked = selectedSeatIds.includes(seat.id);
                    const canSelect = inv?.is_bookable && inv.display_status === "available";
                    return (
                      <label
                        key={seat.id}
                        className={`flex items-center gap-1.5 px-2 py-1 rounded border text-xs ${
                          isChecked
                            ? "border-[#C85A32] bg-[#C85A32]/10 font-medium"
                            : canSelect
                            ? "border-[#E2DDD2] cursor-pointer hover:bg-[#FAF8F4]"
                            : "border-[#E8E5DC] bg-[#F4F2EC] text-[#8E897F] cursor-not-allowed"
                        }`}
                      >
                        <input
                          type="checkbox"
                          disabled={!canSelect}
                          checked={isChecked}
                          onChange={() => toggleSeatSelection(seat, inv)}
                        />
                        <span className="truncate">{seat.seat_code}</span>
                        {seat.is_accessible && <span className="text-[10px] text-blue-700">(ADA)</span>}
                        {seat.restricted_view && <span className="text-[10px] text-orange-700">(Restr.)</span>}
                      </label>
                    );
                  })}
                </div>
              )}

              <button
                type="button"
                disabled={
                  isBusy ||
                  !viewer.pricing.is_bookable ||
                  (activeSecInv?.admission_type !== "general_admission" &&
                    sectionSeats.length > 0 &&
                    selectedSeatIds.length === 0)
                }
                onClick={handleHoldSelection}
                className="w-full py-2 rounded-lg text-xs font-semibold bg-[#191817] text-white hover:bg-[#C85A32] disabled:opacity-40"
              >
                {selectedSeatIds.length > 0
                  ? `Hold ${selectedSeatIds.length} Selected Seat(s)`
                  : `Hold ${gaQuantity} GA Pass(es)`}
              </button>
            </div>
          )}

          {/* Active Hold Summary */}
          {activeHold && (
            <div className="bg-emerald-50 border border-emerald-200 rounded-xl p-3 space-y-2 text-xs">
              <div className="font-bold text-emerald-900">
                Active Hold: {activeHold.quantity} pass(es) ·{" "}
                {Number(activeHold.total_amount) > 0 ? `₹${activeHold.total_amount}` : "Free RSVP"}
              </div>
              <div className="text-emerald-800">
                Expires at {new Date(activeHold.expires_at).toLocaleTimeString()}
              </div>
              <div className="flex gap-2">
                {onHoldConfirmedForCheckout && (
                  <button
                    type="button"
                    onClick={handleProceedWithHold}
                    className="flex-1 py-2 rounded-lg font-semibold bg-emerald-700 text-white hover:bg-emerald-800"
                  >
                    Proceed to Checkout
                  </button>
                )}
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => handleReleaseHold(activeHold.id)}
                  className="px-3 py-2 rounded-lg font-medium border border-emerald-400 text-emerald-900 hover:bg-emerald-100"
                >
                  Release Hold
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

