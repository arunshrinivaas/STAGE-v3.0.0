"use client";

import React, { useCallback, useEffect, useState } from "react";
import { api } from "@/services/api";
import { useStageStore } from "@/context/StageStoreContext";
import {
  StageVenue,
  VenueCapacityReport,
  VenueLayoutDetail,
  VenueLayoutVersion,
  VenueViewAdmissionMode,
} from "@/types";
import {
  CanvasViewport,
  DEFAULT_PIXELS_PER_METER,
} from "@/lib/venueview/coordinates";
import {
  EditorTool,
  SelectedEntity,
  VenueViewCanvas,
} from "./VenueViewCanvas";

const PALETTE_TOOLS: Array<{ id: EditorTool; label: string; group: string }> = [
  { id: "select", label: "Select / Move", group: "nav" },
  { id: "pan", label: "Pan Canvas", group: "nav" },
  { id: "place_stage", label: "Stage Area", group: "component" },
  { id: "place_section", label: "Seating Section", group: "component" },
  { id: "place_zone", label: "Standing Zone", group: "component" },
  { id: "place_seat", label: "Single Seat", group: "component" },
  { id: "place_entrance", label: "Entrance", group: "facility" },
  { id: "place_exit", label: "Exit", group: "facility" },
  { id: "place_accessible", label: "Accessible Facility", group: "facility" },
  { id: "place_restroom", label: "Restroom", group: "facility" },
  { id: "place_feature", label: "Spatial Feature", group: "facility" },
];

export function VenueViewEditor() {
  const { currentUser, venues: storeVenues } = useStageStore();

  const [venues, setVenues] = useState<StageVenue[]>([]);
  const [selectedVenueId, setSelectedVenueId] = useState<string>("");
  const [versions, setVersions] = useState<VenueLayoutVersion[]>([]);
  const [selectedLayoutId, setSelectedLayoutId] = useState<string>("");
  const [detail, setDetail] = useState<VenueLayoutDetail | null>(null);
  const [capacityReport, setCapacityReport] = useState<VenueCapacityReport | null>(null);

  // Draft header form
  const [draftName, setDraftName] = useState("");
  const [admissionMode, setAdmissionMode] = useState<VenueViewAdmissionMode>("hybrid");
  const [calibrationStatus, setCalibrationStatus] = useState("architectural_plan");
  const [boundsW, setBoundsW] = useState(40);
  const [boundsD, setBoundsD] = useState(50);
  const [boundsH, setBoundsH] = useState(15);

  // Canvas & Tool state
  const [activeTool, setActiveTool] = useState<EditorTool>("select");
  const [selectedEntity, setSelectedEntity] = useState<SelectedEntity>(null);
  const [activeLevelId, setActiveLevelId] = useState<string | "all">("all");
  const [showGrid, setShowGrid] = useState(true);
  const [gridSpacingM, setGridSpacingM] = useState(1);
  const [snapEnabled, setSnapEnabled] = useState(true);
  const [viewport, setViewport] = useState<CanvasViewport>({
    width: 820,
    height: 600,
    panX: 0,
    panY: 0,
    zoom: 1,
    pixelsPerMeter: DEFAULT_PIXELS_PER_METER,
  });

  // Level creator
  const [newLevelName, setNewLevelName] = useState("");
  const [newLevelElevation, setNewLevelElevation] = useState(0);

  // Seat row generator
  const [genSectionId, setGenSectionId] = useState("");
  const [genRowLabel, setGenRowLabel] = useState("A");
  const [genSeatCount, setGenSeatCount] = useState(10);
  const [genSeatSpacing, setGenSeatSpacing] = useState(0.75);
  const [genRowSpacing, setGenRowSpacing] = useState(1.2);
  const [genStartNum, setGenStartNum] = useState(1);
  const [genOrientation, setGenOrientation] = useState(0);
  const [genOriginX, setGenOriginX] = useState(0);
  const [genOriginZ, setGenOriginZ] = useState(6);
  const [genAccessible, setGenAccessible] = useState(false);

  // Selected entity property editor state
  const [propForm, setPropForm] = useState<Record<string, any>>({});

  // Status & loading
  const [isBusy, setIsBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const isReadOnly = detail?.layout.status !== "DRAFT";

  const loadVenues = useCallback(async () => {
    try {
      const myVenues = await api.listMyVenuesV3();
      const list = myVenues.length > 0 ? myVenues : storeVenues;
      setVenues(list);
      if (list.length > 0 && !selectedVenueId) {
        setSelectedVenueId(list[0].id);
      }
    } catch {
      setVenues(storeVenues);
      if (storeVenues.length > 0 && !selectedVenueId) {
        setSelectedVenueId(storeVenues[0].id);
      }
    }
  }, [storeVenues, selectedVenueId]);

  useEffect(() => {
    if (currentUser) {
      loadVenues();
    }
  }, [currentUser, loadVenues]);

  const loadLayoutDetail = useCallback(async (layoutId: string) => {
    if (!layoutId) {
      setDetail(null);
      setCapacityReport(null);
      return;
    }
    setIsBusy(true);
    setErrorMsg(null);
    try {
      const [d, cap] = await Promise.all([
        api.getVenueLayoutDetail(layoutId),
        api.validateVenueLayoutCapacity(layoutId),
      ]);
      setDetail(d);
      setCapacityReport(cap);
      setDraftName(d.layout.name);
      setAdmissionMode(d.layout.admission_mode);
      setCalibrationStatus(d.layout.calibration_status);
      setBoundsW(Number(d.layout.bounds_json?.width_m ?? 40));
      setBoundsD(Number(d.layout.bounds_json?.depth_m ?? 50));
      setBoundsH(Number(d.layout.bounds_json?.height_m ?? 15));
      if (d.sections.length > 0) {
        setGenSectionId((prev) => (d.sections.some((s) => s.id === prev) ? prev : d.sections[0].id));
      } else {
        setGenSectionId("");
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to load layout.");
    } finally {
      setIsBusy(false);
    }
  }, []);

  const loadVenueVersions = useCallback(
    async (venueId: string, preferredLayoutId?: string) => {
      if (!venueId) return;
      setErrorMsg(null);
      try {
        const list = await api.listVenueLayouts(venueId);
        setVersions(list);
        if (list.length > 0) {
          const targetId =
            preferredLayoutId && list.some((v) => v.id === preferredLayoutId)
              ? preferredLayoutId
              : list[0].id;
          setSelectedLayoutId(targetId);
          await loadLayoutDetail(targetId);
        } else {
          setSelectedLayoutId("");
          setDetail(null);
          setCapacityReport(null);
        }
      } catch (err: any) {
        setErrorMsg(err?.message || "Failed to load layout versions.");
      }
    },
    [loadLayoutDetail]
  );

  useEffect(() => {
    if (selectedVenueId) {
      loadVenueVersions(selectedVenueId);
    }
  }, [selectedVenueId, loadVenueVersions]);

  // Sync property panel when selection changes
  useEffect(() => {
    if (!selectedEntity) {
      setPropForm({});
      return;
    }
    if (selectedEntity.kind === "section") {
      const s = selectedEntity.item;
      setPropForm({
        name: s.name,
        code: s.code,
        admission_type: s.admission_type,
        capacity: s.capacity,
        x_m: Number(s.position_json?.x ?? 0),
        y_m: Number(s.position_json?.y ?? 0),
        z_m: Number(s.position_json?.z ?? 0),
        rotation_deg: Number(s.position_json?.rotation_deg ?? 0),
        width_m: Number(s.dimensions_json?.width_m ?? 10),
        depth_m: Number(s.dimensions_json?.depth_m ?? 8),
        is_accessible: s.is_accessible,
        display_order: s.display_order,
        is_active: s.is_active,
      });
    } else if (selectedEntity.kind === "zone") {
      const z = selectedEntity.item;
      setPropForm({
        name: z.name,
        zone_type: z.zone_type,
        capacity: z.capacity,
        area_sqm: z.area_sqm,
        x_m: Number(z.position_json?.x ?? 0),
        y_m: Number(z.position_json?.y ?? 0),
        z_m: Number(z.position_json?.z ?? 0),
        rotation_deg: Number(z.position_json?.rotation_deg ?? 0),
        width_m: Number(z.dimensions_json?.width_m ?? 6),
        depth_m: Number(z.dimensions_json?.depth_m ?? 4),
        is_accessible: z.is_accessible,
        is_active: z.is_active,
      });
    } else if (selectedEntity.kind === "seat") {
      const seat = selectedEntity.item;
      setPropForm({
        seat_label: seat.seat_label,
        seat_code: seat.seat_code,
        x_m: seat.x_m,
        y_m: seat.y_m,
        z_m: seat.z_m,
        yaw_deg: seat.yaw_deg,
        is_accessible: seat.is_accessible,
        restricted_view: seat.restricted_view,
        is_active: seat.is_active,
      });
    } else if (selectedEntity.kind === "feature") {
      const f = selectedEntity.item;
      setPropForm({
        name: f.name,
        feature_type: f.feature_type,
        x_m: f.x_m,
        y_m: f.y_m,
        z_m: f.z_m,
        width_m: Number(f.dimensions_json?.width_m ?? 4),
        depth_m: Number(f.dimensions_json?.depth_m ?? 3),
        rotation_deg: Number(f.metadata_json?.rotation_deg ?? 0),
      });
    }
  }, [selectedEntity]);

  const handleCreateNewDraft = async () => {
    if (!selectedVenueId) return;
    setIsBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const created = await api.createVenueLayoutDraft({
        venue_id: selectedVenueId,
        name: `Layout Draft v${versions.length + 1}`,
        admission_mode: "hybrid",
        calibration_status: "architectural_plan",
        bounds_json: { width_m: 40, depth_m: 50, height_m: 15 },
      });
      await loadVenueVersions(selectedVenueId, created.id);
      setStatusMsg(`Created draft v${created.version_number}.`);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to create draft.");
    } finally {
      setIsBusy(false);
    }
  };

  const handleCloneToDraft = async () => {
    if (!selectedLayoutId) return;
    setIsBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const cloned = await api.cloneVenueLayoutToDraft(selectedLayoutId);
      await loadVenueVersions(selectedVenueId, cloned.id);
      setStatusMsg(`Cloned into editable draft v${cloned.version_number}.`);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to clone layout.");
    } finally {
      setIsBusy(false);
    }
  };

  const handleSaveDraftMeta = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedLayoutId || isReadOnly) return;
    setIsBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await api.updateVenueLayoutDraft(selectedLayoutId, {
        name: draftName,
        admission_mode: admissionMode,
        calibration_status: calibrationStatus,
        bounds_json: { width_m: boundsW, depth_m: boundsD, height_m: boundsH },
      });
      await loadLayoutDetail(selectedLayoutId);
      setStatusMsg("Draft metadata saved to PostgreSQL.");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to save draft.");
    } finally {
      setIsBusy(false);
    }
  };

  const handleValidate = async () => {
    if (!selectedLayoutId) return;
    setIsBusy(true);
    setErrorMsg(null);
    try {
      const report = await api.validateVenueLayoutCapacity(selectedLayoutId);
      setCapacityReport(report);
      setStatusMsg(
        report.is_valid
          ? `Validation passed: ${report.total_capacity} total capacity.`
          : `Validation found ${report.errors.length} issue(s).`
      );
    } catch (err: any) {
      setErrorMsg(err?.message || "Validation request failed.");
    } finally {
      setIsBusy(false);
    }
  };

  const handlePublish = async () => {
    if (!selectedLayoutId || isReadOnly) return;
    setIsBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const pub = await api.publishVenueLayout(selectedLayoutId);
      await loadVenueVersions(selectedVenueId, pub.id);
      setStatusMsg(`Published immutable layout v${pub.version_number} (${pub.validated_capacity} capacity).`);
    } catch (err: any) {
      setErrorMsg(err?.message || "Publish failed.");
    } finally {
      setIsBusy(false);
    }
  };

  const handleAddLevel = async () => {
    if (!selectedLayoutId || isReadOnly || !newLevelName.trim()) return;
    setIsBusy(true);
    setErrorMsg(null);
    try {
      const nextIdx = detail?.levels.length ?? 0;
      await api.addVenueLevel(selectedLayoutId, {
        name: newLevelName.trim(),
        level_index: nextIdx,
        elevation_m: newLevelElevation,
      });
      setNewLevelName("");
      await loadLayoutDetail(selectedLayoutId);
      setStatusMsg("Added level.");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to add level.");
    } finally {
      setIsBusy(false);
    }
  };

  const handlePlaceAt = async (tool: EditorTool, x_m: number, z_m: number) => {
    if (!selectedLayoutId || isReadOnly) return;
    setIsBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const suffix = Math.random().toString(36).slice(2, 6).toUpperCase();
      if (tool === "place_section") {
        const count = (detail?.sections.length ?? 0) + 1;
        const created = await api.addVenueSection(selectedLayoutId, {
          name: `Section ${count}`,
          code: `SEC-${count}-${suffix}`,
          admission_type: "reserved_seating",
          capacity: 0,
          level_id: activeLevelId === "all" ? null : activeLevelId,
          position_json: { x: x_m, y: 0, z: z_m, rotation_deg: 0 },
          dimensions_json: { width_m: 10, depth_m: 8, height_m: 3 },
          display_order: count,
        });
        setSelectedEntity({ kind: "section", item: created });
      } else if (tool === "place_zone") {
        let targetSecId = genSectionId || detail?.sections[0]?.id;
        if (!targetSecId) {
          const gaSec = await api.addVenueSection(selectedLayoutId, {
            name: "GA Floor",
            code: `GA-${suffix}`,
            admission_type: "general_admission",
            capacity: 40,
            position_json: { x: x_m, y: 0, z: z_m, rotation_deg: 0 },
            dimensions_json: { width_m: 12, depth_m: 8, height_m: 3 },
          });
          targetSecId = gaSec.id;
        }
        const created = await api.addVenueZone(selectedLayoutId, {
          section_id: targetSecId,
          name: `Zone ${suffix}`,
          zone_type: "standing",
          capacity: 40,
          area_sqm: 20,
          position_json: { x: x_m, y: 0, z: z_m, rotation_deg: 0 },
          dimensions_json: { width_m: 5, depth_m: 4 },
        });
        setSelectedEntity({ kind: "zone", item: created });
      } else if (tool === "place_seat") {
        let targetSec = detail?.sections.find((s) => s.id === genSectionId) || detail?.sections[0];
        if (!targetSec) {
          targetSec = await api.addVenueSection(selectedLayoutId, {
            name: "Main Seating",
            code: `MAIN-${suffix}`,
            admission_type: "reserved_seating",
            capacity: 1,
            position_json: { x: x_m, y: 0, z: z_m, rotation_deg: 0 },
            dimensions_json: { width_m: 12, depth_m: 10, height_m: 3 },
          });
        }
        let targetRow = detail?.rows.find((r) => r.section_id === targetSec!.id);
        if (!targetRow) {
          targetRow = await api.addVenueRow(selectedLayoutId, {
            section_id: targetSec.id,
            row_label: "A",
            row_order: 1,
            elevation_m: 0,
          });
        }
        const seatNum = (detail?.seats.length ?? 0) + 1;
        const created = await api.addVenueSeat(selectedLayoutId, {
          section_id: targetSec.id,
          row_id: targetRow.id,
          seat_label: String(seatNum),
          seat_code: `${targetSec.code}-${targetRow.row_label}-${seatNum}-${suffix}`,
          x_m,
          y_m: 0,
          z_m,
          yaw_deg: 0,
        });
        setSelectedEntity({ kind: "seat", item: created });
      } else {
        const featureMap: Record<string, { ftype: string; name: string; w: number; d: number }> = {
          place_stage: { ftype: "stage", name: "Main Stage", w: 14, d: 6 },
          place_entrance: { ftype: "entrance", name: `Entrance ${suffix}`, w: 3, d: 1.5 },
          place_exit: { ftype: "exit", name: `Exit ${suffix}`, w: 3, d: 1.5 },
          place_accessible: { ftype: "accessible_facility", name: `Accessible Lift ${suffix}`, w: 2.5, d: 2.5 },
          place_restroom: { ftype: "restroom", name: `Restroom ${suffix}`, w: 4, d: 3 },
          place_feature: { ftype: "spatial_feature", name: `Feature ${suffix}`, w: 2, d: 2 },
        };
        const cfg = featureMap[tool];
        if (cfg) {
          const created = await api.addVenueSpatialFeature(selectedLayoutId, {
            feature_type: cfg.ftype,
            name: cfg.name,
            x_m,
            y_m: 0,
            z_m,
            level_id: activeLevelId === "all" ? null : activeLevelId,
            dimensions_json: { width_m: cfg.w, depth_m: cfg.d, height_m: 1 },
            metadata_json: { rotation_deg: 0 },
          });
          setSelectedEntity({ kind: "feature", item: created });
        }
      }
      setActiveTool("select");
      await loadLayoutDetail(selectedLayoutId);
      setStatusMsg(`Placed component at (${x_m}m, ${z_m}m).`);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to place component.");
    } finally {
      setIsBusy(false);
    }
  };

  const handleMoveEntity = async (
    kind: "section" | "zone" | "seat" | "feature",
    id: string,
    x_m: number,
    z_m: number
  ) => {
    if (!selectedLayoutId || isReadOnly) return;
    setErrorMsg(null);
    try {
      if (kind === "section") {
        const sec = detail?.sections.find((s) => s.id === id);
        await api.updateVenueSection(selectedLayoutId, id, {
          position_json: { ...(sec?.position_json || { y: 0 }), x: x_m, z: z_m },
        });
      } else if (kind === "zone") {
        const zone = detail?.zones.find((z) => z.id === id);
        await api.updateVenueZone(selectedLayoutId, id, {
          position_json: { ...(zone?.position_json || { y: 0 }), x: x_m, z: z_m },
        });
      } else if (kind === "seat") {
        await api.updateVenueSeat(selectedLayoutId, id, { x_m, z_m });
      } else if (kind === "feature") {
        await api.updateVenueSpatialFeature(selectedLayoutId, id, { x_m, z_m });
      }
      await loadLayoutDetail(selectedLayoutId);
      setStatusMsg(`Moved ${kind} to (${x_m}m, ${z_m}m).`);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to move object.");
    }
  };

  const handleGenerateRowSeats = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedLayoutId || isReadOnly || !genSectionId) return;
    setIsBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await api.generateVenueSeats(selectedLayoutId, {
        section_id: genSectionId,
        row_label: genRowLabel.trim(),
        row_order: (detail?.rows.length ?? 0) + 1,
        seat_count: genSeatCount,
        starting_seat_number: genStartNum,
        seat_spacing_m: genSeatSpacing,
        origin_x_m: genOriginX,
        origin_z_m: genOriginZ,
        orientation_deg: genOrientation,
        is_accessible: genAccessible,
      });
      await loadLayoutDetail(selectedLayoutId);
      // Advance next row Z & label automatically for rapid multi-row creation
      setGenOriginZ((prev) => Number((prev + genRowSpacing).toFixed(2)));
      if (/^[A-Z]$/.test(genRowLabel.trim())) {
        setGenRowLabel(String.fromCharCode(genRowLabel.trim().charCodeAt(0) + 1));
      }
      setStatusMsg(`Generated ${res.seats.length} seats in Row ${res.row.row_label}.`);
    } catch (err: any) {
      setErrorMsg(err?.message || "Seat generation failed.");
    } finally {
      setIsBusy(false);
    }
  };

  const handleSaveSelectedProps = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedLayoutId || !selectedEntity || isReadOnly) return;
    setIsBusy(true);
    setErrorMsg(null);
    try {
      if (selectedEntity.kind === "section") {
        const updated = await api.updateVenueSection(selectedLayoutId, selectedEntity.item.id, {
          name: propForm.name,
          code: propForm.code,
          admission_type: propForm.admission_type,
          capacity: Number(propForm.capacity),
          is_accessible: Boolean(propForm.is_accessible),
          display_order: Number(propForm.display_order),
          is_active: Boolean(propForm.is_active),
          position_json: {
            x: Number(propForm.x_m),
            y: Number(propForm.y_m),
            z: Number(propForm.z_m),
            rotation_deg: Number(propForm.rotation_deg),
          },
          dimensions_json: {
            width_m: Number(propForm.width_m),
            depth_m: Number(propForm.depth_m),
            height_m: 3,
          },
        });
        setSelectedEntity({ kind: "section", item: updated });
      } else if (selectedEntity.kind === "zone") {
        const updated = await api.updateVenueZone(selectedLayoutId, selectedEntity.item.id, {
          name: propForm.name,
          zone_type: propForm.zone_type,
          capacity: Number(propForm.capacity),
          area_sqm: Number(propForm.area_sqm),
          is_accessible: Boolean(propForm.is_accessible),
          is_active: Boolean(propForm.is_active),
          position_json: {
            x: Number(propForm.x_m),
            y: Number(propForm.y_m),
            z: Number(propForm.z_m),
            rotation_deg: Number(propForm.rotation_deg),
          },
          dimensions_json: {
            width_m: Number(propForm.width_m),
            depth_m: Number(propForm.depth_m),
          },
        });
        setSelectedEntity({ kind: "zone", item: updated });
      } else if (selectedEntity.kind === "seat") {
        const updated = await api.updateVenueSeat(selectedLayoutId, selectedEntity.item.id, {
          seat_label: propForm.seat_label,
          seat_code: propForm.seat_code,
          x_m: Number(propForm.x_m),
          y_m: Number(propForm.y_m),
          z_m: Number(propForm.z_m),
          yaw_deg: Number(propForm.yaw_deg),
          is_accessible: Boolean(propForm.is_accessible),
          restricted_view: Boolean(propForm.restricted_view),
          is_active: Boolean(propForm.is_active),
        });
        setSelectedEntity({ kind: "seat", item: updated });
      } else if (selectedEntity.kind === "feature") {
        const updated = await api.updateVenueSpatialFeature(selectedLayoutId, selectedEntity.item.id, {
          name: propForm.name,
          feature_type: propForm.feature_type,
          x_m: Number(propForm.x_m),
          y_m: Number(propForm.y_m),
          z_m: Number(propForm.z_m),
          dimensions_json: {
            width_m: Number(propForm.width_m),
            depth_m: Number(propForm.depth_m),
            height_m: 1,
          },
          metadata_json: { rotation_deg: Number(propForm.rotation_deg) },
        });
        setSelectedEntity({ kind: "feature", item: updated });
      }
      await loadLayoutDetail(selectedLayoutId);
      setStatusMsg("Updated component properties.");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to update component.");
    } finally {
      setIsBusy(false);
    }
  };

  const handleDeleteSelected = async () => {
    if (!selectedLayoutId || !selectedEntity || isReadOnly) return;
    setIsBusy(true);
    setErrorMsg(null);
    try {
      if (selectedEntity.kind === "section") {
        await api.deleteVenueSection(selectedLayoutId, selectedEntity.item.id);
      } else if (selectedEntity.kind === "zone") {
        await api.deleteVenueZone(selectedLayoutId, selectedEntity.item.id);
      } else if (selectedEntity.kind === "seat") {
        await api.deleteVenueSeat(selectedLayoutId, selectedEntity.item.id);
      } else if (selectedEntity.kind === "feature") {
        await api.deleteVenueSpatialFeature(selectedLayoutId, selectedEntity.item.id);
      }
      setSelectedEntity(null);
      await loadLayoutDetail(selectedLayoutId);
      setStatusMsg("Deleted component.");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to delete component.");
    } finally {
      setIsBusy(false);
    }
  };

  return (
    <div className="max-w-[1440px] mx-auto px-4 sm:px-6 py-6 space-y-4">
      {/* Header & Lifecycle Bar */}
      <header className="bg-white border border-[#E8E5DC] rounded-xl p-4 flex flex-wrap items-end justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-bold text-[#191817]">VenueView Visual Layout Editor</h1>
            {detail?.layout && (
              <span
                className={`text-xs font-mono px-2 py-0.5 rounded-full ${
                  detail.layout.status === "PUBLISHED"
                    ? "bg-emerald-100 text-emerald-800"
                    : "bg-amber-100 text-amber-800"
                }`}
              >
                v{detail.layout.version_number} · {detail.layout.status}
              </span>
            )}
          </div>
          <p className="text-xs text-[#6B655B]">
            Right-handed Y-up metric coordinates (1 unit = 1m). Origin (0, 0) at center-front of stage lip.
          </p>
        </div>

        <div className="flex flex-wrap items-end gap-3">
          <div>
            <label htmlFor="vv-venue-select" className="block text-xs font-medium text-[#4A463F] mb-1">
              Venue
            </label>
            <select
              id="vv-venue-select"
              value={selectedVenueId}
              onChange={(e) => setSelectedVenueId(e.target.value)}
              className="border border-[#D6CFC2] rounded-lg px-2.5 py-1.5 text-sm bg-white"
            >
              {venues.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="vv-version-select" className="block text-xs font-medium text-[#4A463F] mb-1">
              Layout Version
            </label>
            <select
              id="vv-version-select"
              value={selectedLayoutId}
              onChange={(e) => {
                setSelectedLayoutId(e.target.value);
                loadLayoutDetail(e.target.value);
              }}
              className="border border-[#D6CFC2] rounded-lg px-2.5 py-1.5 text-sm bg-white"
            >
              {versions.length === 0 && <option value="">No layouts yet</option>}
              {versions.map((ver) => (
                <option key={ver.id} value={ver.id}>
                  v{ver.version_number} — {ver.name} ({ver.status})
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            onClick={handleCreateNewDraft}
            disabled={isBusy || !selectedVenueId}
            className="px-3 py-1.5 rounded-lg text-sm font-medium bg-[#191817] text-white hover:bg-[#33312E] disabled:opacity-50"
          >
            New Draft
          </button>

          {detail?.layout.status === "PUBLISHED" && (
            <button
              type="button"
              onClick={handleCloneToDraft}
              disabled={isBusy}
              className="px-3 py-1.5 rounded-lg text-sm font-medium bg-[#C85A32] text-white hover:bg-[#B24D28] disabled:opacity-50"
            >
              Edit as New Draft
            </button>
          )}

          <button
            type="button"
            onClick={handleValidate}
            disabled={isBusy || !selectedLayoutId}
            className="px-3 py-1.5 rounded-lg text-sm font-medium border border-[#D6CFC2] bg-white hover:bg-[#F4F2EC] disabled:opacity-50"
          >
            Validate
          </button>

          <button
            type="button"
            onClick={() => selectedLayoutId && loadLayoutDetail(selectedLayoutId)}
            disabled={isBusy || !selectedLayoutId}
            className="px-3 py-1.5 rounded-lg text-sm font-medium border border-[#D6CFC2] bg-white hover:bg-[#F4F2EC] disabled:opacity-50"
          >
            Reload
          </button>

          <button
            type="button"
            onClick={handlePublish}
            disabled={isBusy || !selectedLayoutId || isReadOnly || !capacityReport?.is_valid}
            className="px-3 py-1.5 rounded-lg text-sm font-semibold bg-emerald-700 text-white hover:bg-emerald-800 disabled:opacity-40"
          >
            Publish Layout
          </button>
        </div>
      </header>

      {/* Accessible Live Status / Error Region */}
      <div aria-live="polite" className="min-h-[24px]">
        {errorMsg && (
          <div role="alert" className="px-4 py-2 rounded-lg bg-red-50 border border-red-200 text-sm text-red-800">
            {errorMsg}
          </div>
        )}
        {statusMsg && !errorMsg && (
          <div role="status" className="px-4 py-2 rounded-lg bg-emerald-50 border border-emerald-200 text-sm text-emerald-800">
            {statusMsg}
          </div>
        )}
      </div>

      {/* Draft Metadata Form */}
      {detail && (
        <form
          onSubmit={handleSaveDraftMeta}
          className="bg-white border border-[#E8E5DC] rounded-xl p-3 flex flex-wrap items-end gap-3"
        >
          <div className="min-w-[180px] flex-1">
            <label htmlFor="vv-draft-name" className="block text-xs font-medium text-[#4A463F] mb-1">
              Layout Name
            </label>
            <input
              id="vv-draft-name"
              type="text"
              required
              disabled={isReadOnly}
              value={draftName}
              onChange={(e) => setDraftName(e.target.value)}
              className="w-full border border-[#D6CFC2] rounded-lg px-2.5 py-1.5 text-sm disabled:bg-[#F4F2EC]"
            />
          </div>

          <div>
            <label htmlFor="vv-admission-mode" className="block text-xs font-medium text-[#4A463F] mb-1">
              Admission Mode
            </label>
            <select
              id="vv-admission-mode"
              disabled={isReadOnly}
              value={admissionMode}
              onChange={(e) => setAdmissionMode(e.target.value as VenueViewAdmissionMode)}
              className="border border-[#D6CFC2] rounded-lg px-2.5 py-1.5 text-sm bg-white disabled:bg-[#F4F2EC]"
            >
              <option value="reserved_seating">Reserved Seating</option>
              <option value="general_admission">General Admission</option>
              <option value="hybrid">Hybrid</option>
            </select>
          </div>

          <div>
            <label htmlFor="vv-calibration" className="block text-xs font-medium text-[#4A463F] mb-1">
              Calibration
            </label>
            <select
              id="vv-calibration"
              disabled={isReadOnly}
              value={calibrationStatus}
              onChange={(e) => setCalibrationStatus(e.target.value)}
              className="border border-[#D6CFC2] rounded-lg px-2.5 py-1.5 text-sm bg-white disabled:bg-[#F4F2EC]"
            >
              <option value="architectural_plan">Architectural Plan</option>
              <option value="calibrated_lidar">Calibrated LiDAR</option>
              <option value="manual_tape">Manual Survey</option>
            </select>
          </div>

          <div className="w-24">
            <label htmlFor="vv-bounds-w" className="block text-xs font-medium text-[#4A463F] mb-1">
              Width (m)
            </label>
            <input
              id="vv-bounds-w"
              type="number"
              step="0.5"
              min="1"
              disabled={isReadOnly}
              value={boundsW}
              onChange={(e) => setBoundsW(Number(e.target.value))}
              className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1.5 text-sm disabled:bg-[#F4F2EC]"
            />
          </div>

          <div className="w-24">
            <label htmlFor="vv-bounds-d" className="block text-xs font-medium text-[#4A463F] mb-1">
              Depth (m)
            </label>
            <input
              id="vv-bounds-d"
              type="number"
              step="0.5"
              min="1"
              disabled={isReadOnly}
              value={boundsD}
              onChange={(e) => setBoundsD(Number(e.target.value))}
              className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1.5 text-sm disabled:bg-[#F4F2EC]"
            />
          </div>

          <button
            type="submit"
            disabled={isBusy || isReadOnly}
            className="px-3.5 py-1.5 rounded-lg text-sm font-medium bg-[#C85A32] text-white hover:bg-[#B24D28] disabled:opacity-40"
          >
            Save Draft
          </button>
        </form>
      )}

      {/* Main 3-Column Editor Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* Left Palette & Seat Generator */}
        <aside className="lg:col-span-3 space-y-4">
          <section className="bg-white border border-[#E8E5DC] rounded-xl p-3 space-y-2">
            <h2 className="text-xs font-bold uppercase tracking-wider text-[#6B655B]">
              Component Palette
            </h2>
            <div className="grid grid-cols-2 gap-1.5">
              {PALETTE_TOOLS.map((tool) => {
                const isNav = tool.group === "nav";
                const disabled = !isNav && (isReadOnly || !selectedLayoutId);
                return (
                  <button
                    key={tool.id}
                    type="button"
                    disabled={disabled}
                    aria-pressed={activeTool === tool.id}
                    onClick={() => setActiveTool(tool.id)}
                    className={`text-left px-2.5 py-1.5 rounded-lg text-xs font-medium border transition ${
                      activeTool === tool.id
                        ? "bg-[#191817] text-white border-[#191817]"
                        : "bg-[#FAFAF7] text-[#191817] border-[#E2DDD2] hover:bg-[#F0ECE3]"
                    } disabled:opacity-40`}
                  >
                    {tool.label}
                  </button>
                );
              })}
            </div>
          </section>

          {/* Levels Manager */}
          <section className="bg-white border border-[#E8E5DC] rounded-xl p-3 space-y-2">
            <h2 className="text-xs font-bold uppercase tracking-wider text-[#6B655B]">
              Levels / Floors
            </h2>
            <div className="flex items-center gap-1.5">
              <label htmlFor="vv-level-filter" className="sr-only">
                Filter by level
              </label>
              <select
                id="vv-level-filter"
                value={activeLevelId}
                onChange={(e) => setActiveLevelId(e.target.value)}
                className="flex-1 border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs bg-white"
              >
                <option value="all">All Levels ({detail?.levels.length ?? 0})</option>
                {(detail?.levels || []).map((lvl) => (
                  <option key={lvl.id} value={lvl.id}>
                    {lvl.name} ({lvl.elevation_m}m)
                  </option>
                ))}
              </select>
            </div>
            {!isReadOnly && selectedLayoutId && (
              <div className="flex gap-1.5">
                <input
                  type="text"
                  aria-label="New level name"
                  placeholder="Level name (e.g. Balcony)"
                  value={newLevelName}
                  onChange={(e) => setNewLevelName(e.target.value)}
                  className="flex-1 border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs"
                />
                <input
                  type="number"
                  aria-label="Level elevation in metres"
                  step="0.5"
                  value={newLevelElevation}
                  onChange={(e) => setNewLevelElevation(Number(e.target.value))}
                  className="w-16 border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs"
                />
                <button
                  type="button"
                  onClick={handleAddLevel}
                  className="px-2.5 py-1 rounded-lg text-xs font-medium bg-[#191817] text-white"
                >
                  Add
                </button>
              </div>
            )}
          </section>

          {/* Seating Row Generator */}
          <form
            onSubmit={handleGenerateRowSeats}
            className="bg-white border border-[#E8E5DC] rounded-xl p-3 space-y-2"
          >
            <h2 className="text-xs font-bold uppercase tracking-wider text-[#6B655B]">
              Seat Row Generator
            </h2>
            <div>
              <label htmlFor="vv-gen-section" className="block text-xs text-[#4A463F] mb-0.5">
                Section
              </label>
              <select
                id="vv-gen-section"
                disabled={isReadOnly}
                value={genSectionId}
                onChange={(e) => setGenSectionId(e.target.value)}
                className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs bg-white"
              >
                {(detail?.sections || []).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.code} — {s.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label htmlFor="vv-gen-row" className="block text-xs text-[#4A463F]">
                  Row Label
                </label>
                <input
                  id="vv-gen-row"
                  type="text"
                  required
                  disabled={isReadOnly}
                  value={genRowLabel}
                  onChange={(e) => setGenRowLabel(e.target.value)}
                  className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs"
                />
              </div>
              <div>
                <label htmlFor="vv-gen-count" className="block text-xs text-[#4A463F]">
                  Seat Count
                </label>
                <input
                  id="vv-gen-count"
                  type="number"
                  min="1"
                  max="200"
                  required
                  disabled={isReadOnly}
                  value={genSeatCount}
                  onChange={(e) => setGenSeatCount(Number(e.target.value))}
                  className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs"
                />
              </div>
              <div>
                <label htmlFor="vv-gen-spacing" className="block text-xs text-[#4A463F]">
                  Seat Spacing (m)
                </label>
                <input
                  id="vv-gen-spacing"
                  type="number"
                  step="0.05"
                  min="0.3"
                  disabled={isReadOnly}
                  value={genSeatSpacing}
                  onChange={(e) => setGenSeatSpacing(Number(e.target.value))}
                  className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs"
                />
              </div>
              <div>
                <label htmlFor="vv-gen-row-spacing" className="block text-xs text-[#4A463F]">
                  Row Spacing (m)
                </label>
                <input
                  id="vv-gen-row-spacing"
                  type="number"
                  step="0.1"
                  min="0.5"
                  disabled={isReadOnly}
                  value={genRowSpacing}
                  onChange={(e) => setGenRowSpacing(Number(e.target.value))}
                  className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs"
                />
              </div>
              <div>
                <label htmlFor="vv-gen-start" className="block text-xs text-[#4A463F]">
                  Start #
                </label>
                <input
                  id="vv-gen-start"
                  type="number"
                  min="1"
                  disabled={isReadOnly}
                  value={genStartNum}
                  onChange={(e) => setGenStartNum(Number(e.target.value))}
                  className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs"
                />
              </div>
              <div>
                <label htmlFor="vv-gen-rot" className="block text-xs text-[#4A463F]">
                  Rotation (°)
                </label>
                <input
                  id="vv-gen-rot"
                  type="number"
                  step="5"
                  disabled={isReadOnly}
                  value={genOrientation}
                  onChange={(e) => setGenOrientation(Number(e.target.value))}
                  className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs"
                />
              </div>
              <div>
                <label htmlFor="vv-gen-x" className="block text-xs text-[#4A463F]">
                  Center X (m)
                </label>
                <input
                  id="vv-gen-x"
                  type="number"
                  step="0.5"
                  disabled={isReadOnly}
                  value={genOriginX}
                  onChange={(e) => setGenOriginX(Number(e.target.value))}
                  className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs"
                />
              </div>
              <div>
                <label htmlFor="vv-gen-z" className="block text-xs text-[#4A463F]">
                  Center Z (m)
                </label>
                <input
                  id="vv-gen-z"
                  type="number"
                  step="0.5"
                  disabled={isReadOnly}
                  value={genOriginZ}
                  onChange={(e) => setGenOriginZ(Number(e.target.value))}
                  className="w-full border border-[#D6CFC2] rounded-lg px-2 py-1 text-xs"
                />
              </div>
            </div>
            <div className="flex items-center gap-2 pt-1">
              <input
                id="vv-gen-acc"
                type="checkbox"
                disabled={isReadOnly}
                checked={genAccessible}
                onChange={(e) => setGenAccessible(e.target.checked)}
              />
              <label htmlFor="vv-gen-acc" className="text-xs text-[#4A463F]">
                Accessible row
              </label>
            </div>
            <button
              type="submit"
              disabled={isBusy || isReadOnly || !genSectionId}
              className="w-full py-1.5 rounded-lg text-xs font-semibold bg-[#191817] text-white hover:bg-[#33312E] disabled:opacity-40"
            >
              Generate Seats
            </button>
          </form>
        </aside>

        {/* Center Canvas & Viewport Controls */}
        <section className="lg:col-span-6 space-y-2">
          <div className="bg-white border border-[#E8E5DC] rounded-xl px-3 py-2 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() =>
                  setViewport((v) => ({ ...v, zoom: Math.max(0.25, Number((v.zoom - 0.15).toFixed(2))) }))
                }
                className="px-2 py-1 text-xs border border-[#D6CFC2] rounded hover:bg-[#F4F2EC]"
              >
                Zoom -
              </button>
              <button
                type="button"
                onClick={() => setViewport((v) => ({ ...v, zoom: 1, panX: 0, panY: 0 }))}
                className="px-2 py-1 text-xs border border-[#D6CFC2] rounded hover:bg-[#F4F2EC]"
              >
                Reset View
              </button>
              <button
                type="button"
                onClick={() =>
                  setViewport((v) => ({ ...v, zoom: Math.min(4.0, Number((v.zoom + 0.15).toFixed(2))) }))
                }
                className="px-2 py-1 text-xs border border-[#D6CFC2] rounded hover:bg-[#F4F2EC]"
              >
                Zoom +
              </button>
            </div>

            <div className="flex items-center gap-3 text-xs">
              <label className="flex items-center gap-1 cursor-pointer">
                <input
                  type="checkbox"
                  checked={showGrid}
                  onChange={(e) => setShowGrid(e.target.checked)}
                />
                Grid
              </label>
              <label className="flex items-center gap-1 cursor-pointer">
                <input
                  type="checkbox"
                  checked={snapEnabled}
                  onChange={(e) => setSnapEnabled(e.target.checked)}
                />
                Snap
              </label>
              <label htmlFor="vv-grid-spacing" className="sr-only">
                Grid spacing
              </label>
              <select
                id="vv-grid-spacing"
                value={gridSpacingM}
                onChange={(e) => setGridSpacingM(Number(e.target.value))}
                className="border border-[#D6CFC2] rounded px-1.5 py-0.5 text-xs bg-white"
              >
                <option value={0.5}>0.5m</option>
                <option value={1}>1m</option>
                <option value={2}>2m</option>
                <option value={5}>5m</option>
              </select>
            </div>
          </div>

          <VenueViewCanvas
            detail={detail}
            activeTool={activeTool}
            selected={selectedEntity}
            viewport={viewport}
            showGrid={showGrid}
            gridSpacingM={gridSpacingM}
            snapEnabled={snapEnabled}
            activeLevelId={activeLevelId}
            isReadOnly={isReadOnly}
            onViewportChange={setViewport}
            onSelect={setSelectedEntity}
            onPlaceAt={handlePlaceAt}
            onMoveEntity={handleMoveEntity}
          />
        </section>

        {/* Right Sidebar: Properties, Capacity & Validation, Version History */}
        <aside className="lg:col-span-3 space-y-4">
          {/* Selected Object Properties */}
          <section className="bg-white border border-[#E8E5DC] rounded-xl p-3 space-y-2">
            <h2 className="text-xs font-bold uppercase tracking-wider text-[#6B655B]">
              Selected Properties
            </h2>
            {!selectedEntity ? (
              <p className="text-xs text-[#8E897F]">
                Click any stage, section, zone, seat, or facility on the canvas to inspect or edit.
              </p>
            ) : (
              <form onSubmit={handleSaveSelectedProps} className="space-y-2">
                <div className="text-xs font-mono text-[#6B655B]">
                  {selectedEntity.kind.toUpperCase()} · {selectedEntity.item.id}
                </div>

                {selectedEntity.kind === "seat" ? (
                  <>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label htmlFor="prop-seat-lbl" className="block text-xs text-[#4A463F]">
                          Label
                        </label>
                        <input
                          id="prop-seat-lbl"
                          type="text"
                          disabled={isReadOnly}
                          value={propForm.seat_label ?? ""}
                          onChange={(e) => setPropForm({ ...propForm, seat_label: e.target.value })}
                          className="w-full border border-[#D6CFC2] rounded px-2 py-1 text-xs"
                        />
                      </div>
                      <div>
                        <label htmlFor="prop-seat-code" className="block text-xs text-[#4A463F]">
                          Code
                        </label>
                        <input
                          id="prop-seat-code"
                          type="text"
                          disabled={isReadOnly}
                          value={propForm.seat_code ?? ""}
                          onChange={(e) => setPropForm({ ...propForm, seat_code: e.target.value })}
                          className="w-full border border-[#D6CFC2] rounded px-2 py-1 text-xs"
                        />
                      </div>
                    </div>
                  </>
                ) : (
                  <div>
                    <label htmlFor="prop-name" className="block text-xs text-[#4A463F]">
                      Name
                    </label>
                    <input
                      id="prop-name"
                      type="text"
                      disabled={isReadOnly}
                      value={propForm.name ?? ""}
                      onChange={(e) => setPropForm({ ...propForm, name: e.target.value })}
                      className="w-full border border-[#D6CFC2] rounded px-2 py-1 text-xs"
                    />
                  </div>
                )}

                {selectedEntity.kind === "section" && (
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label htmlFor="prop-sec-code" className="block text-xs text-[#4A463F]">
                        Code
                      </label>
                      <input
                        id="prop-sec-code"
                        type="text"
                        disabled={isReadOnly}
                        value={propForm.code ?? ""}
                        onChange={(e) => setPropForm({ ...propForm, code: e.target.value })}
                        className="w-full border border-[#D6CFC2] rounded px-2 py-1 text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="prop-sec-adm" className="block text-xs text-[#4A463F]">
                        Admission
                      </label>
                      <select
                        id="prop-sec-adm"
                        disabled={isReadOnly}
                        value={propForm.admission_type ?? "reserved_seating"}
                        onChange={(e) => setPropForm({ ...propForm, admission_type: e.target.value })}
                        className="w-full border border-[#D6CFC2] rounded px-2 py-1 text-xs bg-white"
                      >
                        <option value="reserved_seating">Reserved</option>
                        <option value="general_admission">GA</option>
                        <option value="hybrid">Hybrid</option>
                      </select>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-3 gap-1.5">
                  <div>
                    <label htmlFor="prop-x" className="block text-xs text-[#4A463F]">
                      X (m)
                    </label>
                    <input
                      id="prop-x"
                      type="number"
                      step="0.1"
                      disabled={isReadOnly}
                      value={propForm.x_m ?? 0}
                      onChange={(e) => setPropForm({ ...propForm, x_m: Number(e.target.value) })}
                      className="w-full border border-[#D6CFC2] rounded px-1.5 py-1 text-xs"
                    />
                  </div>
                  <div>
                    <label htmlFor="prop-z" className="block text-xs text-[#4A463F]">
                      Z (m)
                    </label>
                    <input
                      id="prop-z"
                      type="number"
                      step="0.1"
                      disabled={isReadOnly}
                      value={propForm.z_m ?? 0}
                      onChange={(e) => setPropForm({ ...propForm, z_m: Number(e.target.value) })}
                      className="w-full border border-[#D6CFC2] rounded px-1.5 py-1 text-xs"
                    />
                  </div>
                  <div>
                    <label htmlFor="prop-rot" className="block text-xs text-[#4A463F]">
                      Rot (°)
                    </label>
                    <input
                      id="prop-rot"
                      type="number"
                      step="5"
                      disabled={isReadOnly}
                      value={
                        selectedEntity.kind === "seat"
                          ? propForm.yaw_deg ?? 0
                          : propForm.rotation_deg ?? 0
                      }
                      onChange={(e) =>
                        setPropForm({
                          ...propForm,
                          [selectedEntity.kind === "seat" ? "yaw_deg" : "rotation_deg"]: Number(
                            e.target.value
                          ),
                        })
                      }
                      className="w-full border border-[#D6CFC2] rounded px-1.5 py-1 text-xs"
                    />
                  </div>
                </div>

                {selectedEntity.kind !== "seat" && (
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label htmlFor="prop-w" className="block text-xs text-[#4A463F]">
                        Width (m)
                      </label>
                      <input
                        id="prop-w"
                        type="number"
                        step="0.5"
                        min="0.5"
                        disabled={isReadOnly}
                        value={propForm.width_m ?? 4}
                        onChange={(e) => setPropForm({ ...propForm, width_m: Number(e.target.value) })}
                        className="w-full border border-[#D6CFC2] rounded px-2 py-1 text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="prop-d" className="block text-xs text-[#4A463F]">
                        Depth (m)
                      </label>
                      <input
                        id="prop-d"
                        type="number"
                        step="0.5"
                        min="0.5"
                        disabled={isReadOnly}
                        value={propForm.depth_m ?? 4}
                        onChange={(e) => setPropForm({ ...propForm, depth_m: Number(e.target.value) })}
                        className="w-full border border-[#D6CFC2] rounded px-2 py-1 text-xs"
                      />
                    </div>
                  </div>
                )}

                {(selectedEntity.kind === "section" || selectedEntity.kind === "zone") && (
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label htmlFor="prop-cap" className="block text-xs text-[#4A463F]">
                        Capacity
                      </label>
                      <input
                        id="prop-cap"
                        type="number"
                        min="0"
                        disabled={isReadOnly}
                        value={propForm.capacity ?? 0}
                        onChange={(e) => setPropForm({ ...propForm, capacity: Number(e.target.value) })}
                        className="w-full border border-[#D6CFC2] rounded px-2 py-1 text-xs"
                      />
                    </div>
                    {selectedEntity.kind === "zone" && (
                      <div>
                        <label htmlFor="prop-area" className="block text-xs text-[#4A463F]">
                          Area (m²)
                        </label>
                        <input
                          id="prop-area"
                          type="number"
                          step="0.5"
                          min="0.5"
                          disabled={isReadOnly}
                          value={propForm.area_sqm ?? 10}
                          onChange={(e) => setPropForm({ ...propForm, area_sqm: Number(e.target.value) })}
                          className="w-full border border-[#D6CFC2] rounded px-2 py-1 text-xs"
                        />
                      </div>
                    )}
                  </div>
                )}

                {selectedEntity.kind !== "feature" && (
                  <div className="flex flex-wrap gap-3 text-xs pt-1">
                    <label className="flex items-center gap-1">
                      <input
                        type="checkbox"
                        disabled={isReadOnly}
                        checked={Boolean(propForm.is_accessible)}
                        onChange={(e) => setPropForm({ ...propForm, is_accessible: e.target.checked })}
                      />
                      Accessible
                    </label>
                    <label className="flex items-center gap-1">
                      <input
                        type="checkbox"
                        disabled={isReadOnly}
                        checked={Boolean(propForm.is_active)}
                        onChange={(e) => setPropForm({ ...propForm, is_active: e.target.checked })}
                      />
                      Active
                    </label>
                  </div>
                )}

                {!isReadOnly && (
                  <div className="flex gap-2 pt-1">
                    <button
                      type="submit"
                      disabled={isBusy}
                      className="flex-1 py-1.5 rounded-lg text-xs font-medium bg-[#C85A32] text-white hover:bg-[#B24D28]"
                    >
                      Apply
                    </button>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={handleDeleteSelected}
                      className="px-3 py-1.5 rounded-lg text-xs font-medium border border-red-300 text-red-700 hover:bg-red-50"
                    >
                      Delete
                    </button>
                  </div>
                )}
              </form>
            )}
          </section>

          {/* Capacity & Validation Panel */}
          <section className="bg-white border border-[#E8E5DC] rounded-xl p-3 space-y-2">
            <h2 className="text-xs font-bold uppercase tracking-wider text-[#6B655B]">
              Capacity & Validation
            </h2>
            {capacityReport ? (
              <div className="space-y-2 text-xs">
                <div className="grid grid-cols-3 gap-2 text-center">
                  <div className="bg-[#FAF8F4] p-2 rounded-lg">
                    <div className="text-[#6B655B]">Reserved</div>
                    <div className="font-bold text-sm">{capacityReport.reserved_capacity}</div>
                  </div>
                  <div className="bg-[#FAF8F4] p-2 rounded-lg">
                    <div className="text-[#6B655B]">Standing</div>
                    <div className="font-bold text-sm">{capacityReport.general_admission_capacity}</div>
                  </div>
                  <div className="bg-[#FAF8F4] p-2 rounded-lg">
                    <div className="text-[#6B655B]">Total</div>
                    <div className="font-bold text-sm">{capacityReport.total_capacity}</div>
                  </div>
                </div>

                {capacityReport.sections.length > 0 && (
                  <ul className="space-y-1">
                    {capacityReport.sections.map((s) => (
                      <li key={s.section_id} className="flex justify-between text-[#4A463F]">
                        <span>{s.code}</span>
                        <span className="font-mono">{s.validated_capacity}</span>
                      </li>
                    ))}
                  </ul>
                )}

                {capacityReport.errors.length > 0 && (
                  <ul className="bg-red-50 border border-red-200 rounded-lg p-2 space-y-1 text-red-800">
                    {capacityReport.errors.map((err, i) => (
                      <li key={i}>• {err}</li>
                    ))}
                  </ul>
                )}

                {(capacityReport.missing_geometry_warnings || []).length > 0 && (
                  <ul className="bg-amber-50 border border-amber-200 rounded-lg p-2 space-y-1 text-amber-800">
                    {capacityReport.missing_geometry_warnings!.map((w, i) => (
                      <li key={i}>• {w}</li>
                    ))}
                  </ul>
                )}
              </div>
            ) : (
              <p className="text-xs text-[#8E897F]">Select or create a layout to compute capacity.</p>
            )}
          </section>

          {/* Version History */}
          <section className="bg-white border border-[#E8E5DC] rounded-xl p-3 space-y-2">
            <h2 className="text-xs font-bold uppercase tracking-wider text-[#6B655B]">
              Version History
            </h2>
            {versions.length === 0 ? (
              <p className="text-xs text-[#8E897F]">No versions created yet.</p>
            ) : (
              <ul className="space-y-1.5 text-xs">
                {versions.map((ver) => (
                  <li key={ver.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedLayoutId(ver.id);
                        loadLayoutDetail(ver.id);
                      }}
                      className={`w-full text-left px-2.5 py-1.5 rounded-lg border flex items-center justify-between ${
                        ver.id === selectedLayoutId
                          ? "border-[#191817] bg-[#FAF8F4] font-semibold"
                          : "border-[#E8E5DC] hover:bg-[#FAFAF7]"
                      }`}
                    >
                      <span>
                        v{ver.version_number} · {ver.name}
                      </span>
                      <span className="font-mono text-[10px]">{ver.status}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
