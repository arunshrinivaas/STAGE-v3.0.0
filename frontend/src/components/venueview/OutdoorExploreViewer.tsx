"use client";

import React, { useMemo, useState } from "react";
import { EventVenueViewerData } from "@/types";
import { resolveOutdoorExploreAssets } from "@/lib/venueview/spatial3d";
import { Panorama360Canvas } from "./Panorama360Canvas";

interface OutdoorExploreViewerProps {
  viewer: EventVenueViewerData;
  onSwitchTo3D: () => void;
  onSwitchTo2D: () => void;
}

export function OutdoorExploreViewer({
  viewer,
  onSwitchTo3D,
  onSwitchTo2D,
}: OutdoorExploreViewerProps) {
  const { viewpoints, streetViewRefs } = useMemo(
    () => resolveOutdoorExploreAssets(viewer.assets || []),
    [viewer.assets]
  );

  const [activeVpId, setActiveVpId] = useState<string>(() => viewpoints[0]?.id || "");
  const [headingDeg, setHeadingDeg] = useState<number>(0);

  const activeVp = viewpoints.find((v) => v.id === activeVpId) || viewpoints[0] || null;
  const mapsApiKey = process.env.NEXT_PUBLIC_GOOGLE_MAPS_API_KEY || "";
  const activeSv = streetViewRefs[0] || null;

  const neighborViewpoints = useMemo(() => {
    if (!activeVp) return [];
    return viewpoints.filter((v) => activeVp.neighbors.includes(v.id) && v.id !== activeVp.id);
  }, [activeVp, viewpoints]);

  return (
    <div data-testid="venueview-outdoor-explore" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 bg-[#FAF8F4] border border-[#E8E5DC] rounded-xl p-3 text-xs">
        <div>
          <span className="font-semibold text-sm text-[#191817]">
            Outdoor Explore: {viewer.venue_meta?.venue_name || viewer.layout?.name}
          </span>
          {viewer.venue_meta?.venue_type && (
            <span className="ml-2 text-[#6B655B]">({viewer.venue_meta.venue_type})</span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onSwitchTo3D}
            className="px-2.5 py-1 rounded bg-[#191817] text-white font-medium"
          >
            3D Venue Twin
          </button>
          <button
            type="button"
            onClick={onSwitchTo2D}
            className="px-2.5 py-1 rounded border border-[#D6CFC2] bg-white"
          >
            2D Map
          </button>
        </div>
      </div>

      {activeVp ? (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 items-start">
          <div className="lg:col-span-8 space-y-2">
            <Panorama360Canvas
              imageUrl={activeVp.resolvedUrl}
              initialYawDeg={activeVp.yaw_deg}
              label={activeVp.name}
              onHeadingChange={setHeadingDeg}
            />
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs bg-[#FAF8F4] border border-[#E8E5DC] rounded-lg px-3 py-2">
              <span>
                <strong>Viewpoint:</strong> {activeVp.name} ({activeVp.source})
              </span>
              {neighborViewpoints.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[#6B655B]">Move to:</span>
                  {neighborViewpoints.map((n) => (
                    <button
                      key={n.id}
                      type="button"
                      onClick={() => setActiveVpId(n.id)}
                      className="px-2 py-1 rounded bg-white border border-[#D6CFC2] hover:bg-[#F4F2EC] font-medium"
                    >
                      {n.name} →
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Mini-map & Viewpoint Markers */}
          <div className="lg:col-span-4 space-y-2 bg-[#FAF8F4] border border-[#E8E5DC] rounded-xl p-3 text-xs">
            <div className="font-semibold text-[#191817]">Viewpoint Overview Map</div>
            <svg viewBox="-25 -25 50 50" className="w-full h-44 bg-white border border-[#E2DDD2] rounded-lg">
              {viewpoints.map((vp) => {
                const isActive = vp.id === activeVp.id;
                return (
                  <g
                    key={vp.id}
                    className="cursor-pointer"
                    onClick={() => setActiveVpId(vp.id)}
                  >
                    <circle
                      cx={Math.max(-22, Math.min(22, vp.x_m))}
                      cy={Math.max(-22, Math.min(22, vp.z_m))}
                      r={isActive ? 2.4 : 1.7}
                      fill={isActive ? "#C85A32" : "#10B981"}
                      stroke="#191817"
                      strokeWidth={0.4}
                    />
                    {isActive && (
                      <line
                        x1={Math.max(-22, Math.min(22, vp.x_m))}
                        y1={Math.max(-22, Math.min(22, vp.z_m))}
                        x2={Math.max(-22, Math.min(22, vp.x_m)) + Math.sin((headingDeg * Math.PI) / 180) * 5}
                        y2={Math.max(-22, Math.min(22, vp.z_m)) - Math.cos((headingDeg * Math.PI) / 180) * 5}
                        stroke="#C85A32"
                        strokeWidth={0.6}
                      />
                    )}
                  </g>
                );
              })}
            </svg>
            <div className="space-y-1">
              {viewpoints.map((vp) => (
                <button
                  key={vp.id}
                  type="button"
                  onClick={() => setActiveVpId(vp.id)}
                  className={`w-full text-left px-2.5 py-1.5 rounded-lg border ${
                    vp.id === activeVp.id
                      ? "bg-[#191817] text-white border-[#191817]"
                      : "bg-white text-[#4A463F] border-[#E2DDD2] hover:bg-[#F4F2EC]"
                  }`}
                >
                  {vp.name}
                </button>
              ))}
            </div>
          </div>
        </div>
      ) : activeSv && mapsApiKey ? (
        <div className="rounded-xl overflow-hidden border border-[#E2DDD2]">
          <iframe
            title={`Google Street View — ${activeSv.label}`}
            className="w-full h-[420px] border-0"
            loading="lazy"
            allowFullScreen
            src={`https://www.google.com/maps/embed/v1/streetview?key=${encodeURIComponent(
              mapsApiKey
            )}&location=${activeSv.lat},${activeSv.lng}&heading=${activeSv.heading}&pitch=${activeSv.pitch}`}
          />
        </div>
      ) : (
        <div
          data-testid="outdoor-explore-unavailable"
          className="rounded-xl border border-amber-200 bg-amber-50 p-5 space-y-2 text-xs text-amber-950"
        >
          <div className="font-semibold text-sm">Outdoor 360° / Street View Imagery Unavailable</div>
          <p>
            No authorized <code>outdoor_panorama_360</code> assets are registered for this venue, and{" "}
            {mapsApiKey
              ? "no Street View coordinates are configured."
              : "NEXT_PUBLIC_GOOGLE_MAPS_API_KEY is not configured."}
          </p>
          <p className="text-amber-900">
            STAGE does not fabricate Street View imagery. Use the <strong>3D Venue Twin</strong> or{" "}
            <strong>2D Map</strong> to inspect the published outdoor layout and select seats/zones.
          </p>
        </div>
      )}
    </div>
  );
}

