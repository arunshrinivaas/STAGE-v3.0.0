"use client";

import React from "react";
import {
  EventSeatInventoryItem,
  EventVenueViewerData,
  VenueSeat,
} from "@/types";
import {
  computeSeatCameraAndSightline,
  resolveSeatMediaAsset,
} from "@/lib/venueview/spatial3d";
import { Panorama360Canvas } from "./Panorama360Canvas";

interface SeatViewExplorerProps {
  viewer: EventVenueViewerData;
  seat: VenueSeat;
  inv?: EventSeatInventoryItem;
  onBackTo3D: () => void;
  onBackTo2D: () => void;
}

export function SeatViewExplorer({
  viewer,
  seat,
  inv,
  onBackTo3D,
  onBackTo2D,
}: SeatViewExplorerProps) {
  const section = viewer.sections.find((s) => s.id === seat.section_id);
  const row = viewer.rows.find((r) => r.id === seat.row_id);
  const rowLabel = row?.row_label?.trim() || null;
  const rowDisplay = rowLabel ? `Row ${rowLabel}` : "Row Unassigned";
  const sightline = computeSeatCameraAndSightline(
    seat,
    viewer.spatial_features,
    viewer.layout?.transform_json
  );
  const persistedSightline = (viewer.sightlines || []).find(
    (sl) => sl.seat_id === seat.id || (sl.section_id === seat.section_id && !sl.seat_id)
  );
  const media = resolveSeatMediaAsset(seat, viewer.assets || [], rowLabel ?? undefined);

  const obstructionLabel =
    persistedSightline?.obstruction_level && persistedSightline.obstruction_level !== "none"
      ? `${persistedSightline.obstruction_level}${seat.obstruction_note ? ` — ${seat.obstruction_note}` : ""}`
      : seat.restricted_view
      ? seat.obstruction_note || "Restricted view reported"
      : "None reported";

  const visibilityDisplay = persistedSightline
    ? `${Math.round(persistedSightline.visibility_score * 100)}% (layout sightline record)`
    : seat.restricted_view
    ? "Partially obstructed (geometric estimate)"
    : "Clear stage line-of-sight (geometric estimate)";

  return (
    <div data-testid="venueview-seat-view-panel" className="space-y-3">
      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 bg-[#FAF8F4] border border-[#E8E5DC] rounded-xl p-3 text-xs">
        <div>
          <span className="font-semibold text-[#191817] text-sm">
            Seat View: {section?.name || "Section"} • {rowDisplay} • {seat.seat_code}
          </span>
          <span className="ml-2 px-2 py-0.5 rounded-full bg-white border border-[#D6CFC2] text-[#4A463F]">
            {inv?.display_status?.replace(/_/g, " ") || "Selected"}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onBackTo3D}
            className="px-3 py-1.5 rounded-lg bg-[#191817] text-white font-medium hover:bg-[#333]"
          >
            Return to 3D Twin
          </button>
          <button
            type="button"
            onClick={onBackTo2D}
            className="px-3 py-1.5 rounded-lg border border-[#D6CFC2] bg-white text-[#4A463F] hover:bg-[#F4F2EC]"
          >
            Return to 2D Map
          </button>
        </div>
      </div>

      {/* Authorized Seat Media OR Honest Unavailable State */}
      {media.kind === "panorama_360" && media.resolvedUrl ? (
        <div className="space-y-1.5">
          <div className="text-[11px] text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-1.5">
            {media.isExactSeatMatch
              ? "Verified 360° panorama captured from this exact seat."
              : `Verified 360° panorama from ${section?.name || "section"} ${rowDisplay} viewpoint.`}
          </div>
          <Panorama360Canvas
            imageUrl={media.resolvedUrl}
            initialYawDeg={sightline.yawDeg}
            label={`${section?.name || "Section"} ${rowDisplay} ${seat.seat_code}`}
          />
        </div>
      ) : media.kind === "photo" && media.resolvedUrl ? (
        <div className="space-y-1.5">
          <div className="text-[11px] text-blue-900 bg-blue-50 border border-blue-200 rounded-lg px-3 py-1.5">
            Conventional Seat-View Photograph ({media.isExactSeatMatch ? "exact seat" : "section/row viewpoint"} — flat image, not a 360° panorama).
          </div>
          <div className="rounded-xl overflow-hidden border border-[#E2DDD2] bg-[#131110]">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={media.resolvedUrl}
              alt={`Photograph from ${section?.name || "Section"} ${rowDisplay} Seat ${seat.seat_code}`}
              className="w-full max-h-[460px] object-contain mx-auto"
            />
          </div>
        </div>
      ) : (
        <div
          data-testid="seat-view-photo-unavailable"
          className="rounded-xl border border-amber-200 bg-amber-50 p-5 space-y-3 text-xs text-amber-950"
        >
          <div className="font-semibold text-sm">Seat-View Photograph Unavailable</div>
          <p className="text-amber-900">
            {media.reason || "No verified venue photograph or 360° panorama exists for this seat."} STAGE does not fabricate synthetic seat photographs.
          </p>
          <div className="rounded-lg bg-white border border-amber-200 p-3 text-[#4A463F]">
            <div className="font-semibold text-[#191817] mb-1">
              3D Geometric Sightline Fallback (Approximate Estimate)
            </div>
            <p>{sightline.note}</p>
            <button
              type="button"
              onClick={onBackTo3D}
              className="mt-2 px-3 py-1.5 rounded bg-[#C85A32] text-white font-medium hover:bg-[#B24D28]"
            >
              Inspect Interactive 3D Seat POV
            </button>
          </div>
        </div>
      )}

      {/* Sightline & Viewing Telemetry */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
        <div className="p-3 rounded-xl bg-[#FAF8F4] border border-[#E8E5DC]">
          <div className="text-[#6B655B]">Viewing Distance</div>
          <div className="font-semibold text-[#191817] mt-0.5">{sightline.distanceMeters} m</div>
        </div>
        <div className="p-3 rounded-xl bg-[#FAF8F4] border border-[#E8E5DC]">
          <div className="text-[#6B655B]">Horizontal / Vertical Angle</div>
          <div className="font-semibold text-[#191817] mt-0.5">
            {sightline.yawDeg}° / {sightline.pitchDeg}°
          </div>
        </div>
        <div className="p-3 rounded-xl bg-[#FAF8F4] border border-[#E8E5DC]">
          <div className="text-[#6B655B]">Stage Visibility</div>
          <div className="font-semibold text-[#191817] mt-0.5">{visibilityDisplay}</div>
        </div>
        <div className="p-3 rounded-xl bg-[#FAF8F4] border border-[#E8E5DC]">
          <div className="text-[#6B655B]">Obstructions</div>
          <div className="font-semibold text-[#191817] mt-0.5">{obstructionLabel}</div>
        </div>
      </div>
    </div>
  );
}

