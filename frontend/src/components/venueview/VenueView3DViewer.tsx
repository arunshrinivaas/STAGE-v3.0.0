"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import {
  EventSeatInventoryItem,
  EventVenueViewerData,
  SeatDisplayStatus,
  VenueSeat,
} from "@/types";
import {
  canonicalToThree,
  computeSeatCameraAndSightline,
  SightlinePreview,
  validateGlbAssetUri,
} from "@/lib/venueview/spatial3d";

interface VenueView3DViewerProps {
  viewer: EventVenueViewerData;
  selectedSeatIds: string[];
  activeSectionId: string;
  activeLevelId: string | "all";
  onToggleSeat: (seat: VenueSeat, inv?: EventSeatInventoryItem) => void;
  onFallbackTo2D: () => void;
}

const SEAT_COLORS: Record<SeatDisplayStatus, number> = {
  available: 0x10b981,
  selected_by_user: 0xc85a32,
  held: 0xf59e0b,
  booked: 0x64748b,
  unavailable: 0xd1d5db,
  restricted: 0xfb923c,
};

export function VenueView3DViewer({
  viewer,
  selectedSeatIds,
  activeSectionId,
  activeLevelId,
  onToggleSeat,
  onFallbackTo2D,
}: VenueView3DViewerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const seatMeshesRef = useRef<Map<string, THREE.Mesh>>(new Map());
  const sightlineGroupRef = useRef<THREE.Group | null>(null);

  const [webglError, setWebglError] = useState<string | null>(null);
  const [assetStatus, setAssetStatus] = useState<"loading" | "loaded_glb" | "procedural" | "error">("procedural");
  const [assetMessage, setAssetMessage] = useState<string>("Procedural 3D geometry generated from published layout.");
  const [focusedSeatId, setFocusedSeatId] = useState<string | null>(null);
  const [sightlineInfo, setSightlineInfo] = useState<SightlinePreview | null>(null);
  const [cameraMode, setCameraMode] = useState<"orbit" | "seat_pov">("orbit");

  const seatInvMap = useMemo(() => {
    const map = new Map<string, EventSeatInventoryItem>();
    for (const item of viewer.seat_inventory || []) {
      map.set(item.seat_id, item);
    }
    return map;
  }, [viewer.seat_inventory]);

  const onToggleSeatRef = useRef(onToggleSeat);
  onToggleSeatRef.current = onToggleSeat;
  const seatInvMapRef = useRef(seatInvMap);
  seatInvMapRef.current = seatInvMap;

  // Keep focusedSeatId synced with latest selected seat
  useEffect(() => {
    if (selectedSeatIds.length > 0) {
      setFocusedSeatId(selectedSeatIds[selectedSeatIds.length - 1]);
    } else {
      setFocusedSeatId(null);
      setSightlineInfo(null);
      setCameraMode("orbit");
    }
  }, [selectedSeatIds]);

  const resetCameraToFit = () => {
    const cam = cameraRef.current;
    const ctrl = controlsRef.current;
    if (!cam || !ctrl) return;
    const w = Number(viewer.layout?.bounds_json?.width_m ?? 40);
    const d = Number(viewer.layout?.bounds_json?.depth_m ?? 50);
    const dist = Math.max(w, d) * 0.75;
    cam.position.set(0, dist * 0.65, dist);
    ctrl.target.set(0, 0.5, 0);
    ctrl.update();
    setCameraMode("orbit");
  };

  const focusOnSection = () => {
    const cam = cameraRef.current;
    const ctrl = controlsRef.current;
    if (!cam || !ctrl) return;
    const sec = viewer.sections.find((s) => s.id === activeSectionId);
    if (!sec) return;
    const pos = canonicalToThree(
      Number(sec.position_json?.x ?? 0),
      Number(sec.position_json?.y ?? 0),
      Number(sec.position_json?.z ?? 0),
      viewer.layout?.transform_json
    );
    cam.position.set(pos.x, pos.y + 8, pos.z + 12);
    ctrl.target.set(pos.x, pos.y, pos.z);
    ctrl.update();
    setCameraMode("orbit");
  };

  const inspectSelectedSeatSightline = () => {
    const targetSeatId = focusedSeatId || selectedSeatIds[0];
    if (!targetSeatId) return;
    const seat = viewer.seats.find((s) => s.id === targetSeatId);
    if (!seat) return;
    const preview = computeSeatCameraAndSightline(
      seat,
      viewer.spatial_features,
      viewer.layout?.transform_json
    );
    setSightlineInfo(preview);

    const cam = cameraRef.current;
    const ctrl = controlsRef.current;
    if (cam && ctrl) {
      cam.position.set(preview.eyePosition.x, preview.eyePosition.y, preview.eyePosition.z);
      ctrl.target.set(preview.stageTarget.x, preview.stageTarget.y, preview.stageTarget.z);
      ctrl.update();
      setCameraMode("seat_pov");
    }
  };

  // Build Three.js scene
  useEffect(() => {
    const container = containerRef.current;
    if (!container || !viewer.layout) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    } catch {
      setWebglError("WebGL is unavailable in this browser/device. Falling back to 2D map.");
      return;
    }

    const width = container.clientWidth || 640;
    const height = container.clientHeight || 420;
    renderer.setSize(width, height);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0xfaf8f4);
    container.innerHTML = "";
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(50, width / height, 0.1, 500);
    const boundsW = Number(viewer.layout.bounds_json?.width_m ?? 40);
    const boundsD = Number(viewer.layout.bounds_json?.depth_m ?? 50);
    const initDist = Math.max(boundsW, boundsD) * 0.75;
    camera.position.set(0, initDist * 0.65, initDist);
    cameraRef.current = camera;

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.maxPolarAngle = Math.PI / 2 - 0.03;
    controls.target.set(0, 0.5, 0);
    controls.update();
    controlsRef.current = controls;

    // Lighting
    const ambient = new THREE.AmbientLight(0xffffff, 0.75);
    scene.add(ambient);
    const dirLight = new THREE.DirectionalLight(0xffffff, 0.85);
    dirLight.position.set(18, 32, 24);
    scene.add(dirLight);

    const disposables: Array<{ dispose: () => void }> = [];
    const transform = viewer.layout.transform_json;

    // 1. Check GLB/GLTF asset metadata
    const glbAsset = (viewer.assets || []).find(
      (a) => a.format?.toLowerCase() === "glb" || a.format?.toLowerCase() === "gltf"
    );
    const assetCheck = validateGlbAssetUri(glbAsset);

    if (assetCheck.isLoadable && assetCheck.resolvedUrl) {
      setAssetStatus("loading");
      setAssetMessage(`Loading 3D asset (${glbAsset?.format.toUpperCase()})...`);
      const loader = new GLTFLoader();
      loader.load(
        assetCheck.resolvedUrl,
        (gltf) => {
          scene.add(gltf.scene);
          setAssetStatus("loaded_glb");
          setAssetMessage(`Loaded GLB/GLTF venue model (${glbAsset?.asset_version || "1.0.0"}).`);
        },
        undefined,
        () => {
          setAssetStatus("error");
          setAssetMessage("GLB/GLTF asset failed to load; showing procedural geometry fallback.");
        }
      );
    } else {
      setAssetStatus("procedural");
      setAssetMessage(
        assetCheck.reason
          ? `Procedural 3D Fallback: ${assetCheck.reason}`
          : "Procedural 3D geometry generated from published layout."
      );
    }

    // 2. Procedural Venue Floor & Levels
    const floorGeo = new THREE.PlaneGeometry(boundsW, boundsD);
    const floorMat = new THREE.MeshStandardMaterial({ color: 0xebe6dc, side: THREE.DoubleSide });
    const floorMesh = new THREE.Mesh(floorGeo, floorMat);
    floorMesh.rotation.x = -Math.PI / 2;
    floorMesh.position.y = -0.02;
    scene.add(floorMesh);
    disposables.push(floorGeo, floorMat);

    for (const lvl of viewer.levels) {
      if (lvl.elevation_m > 0.05) {
        const slabGeo = new THREE.BoxGeometry(boundsW * 0.85, 0.2, boundsD * 0.45);
        const slabMat = new THREE.MeshStandardMaterial({
          color: 0xd6cfc2,
          transparent: true,
          opacity: 0.35,
        });
        const slab = new THREE.Mesh(slabGeo, slabMat);
        const p = canonicalToThree(0, lvl.elevation_m - 0.1, boundsD * 0.2, transform);
        slab.position.set(p.x, p.y, p.z);
        scene.add(slab);
        disposables.push(slabGeo, slabMat);
      }
    }

    // 3. Spatial Features (Stage, Entrances, Exits, Facilities)
    const visibleFeatures = viewer.spatial_features.filter(
      (f) => activeLevelId === "all" || !f.level_id || f.level_id === activeLevelId
    );
    for (const feat of visibleFeatures) {
      const w = Number(feat.dimensions_json?.width_m ?? 2);
      const d = Number(feat.dimensions_json?.depth_m ?? 2);
      const h = Number(feat.dimensions_json?.height_m ?? (feat.feature_type === "stage" ? 1.0 : 0.4));
      const geo = new THREE.BoxGeometry(w, h, d);
      const color =
        feat.feature_type === "stage"
          ? 0x191817
          : feat.feature_type === "entrance"
          ? 0x059669
          : feat.feature_type === "exit"
          ? 0xdc2626
          : feat.feature_type === "accessible_facility"
          ? 0x2563eb
          : 0x7c3aed;
      const mat = new THREE.MeshStandardMaterial({ color });
      const mesh = new THREE.Mesh(geo, mat);
      const pos = canonicalToThree(feat.x_m, feat.y_m + h / 2, feat.z_m, transform);
      mesh.position.set(pos.x, pos.y, pos.z);
      const rotDeg = Number(feat.metadata_json?.rotation_deg ?? 0);
      mesh.rotation.y = THREE.MathUtils.degToRad(-rotDeg);
      scene.add(mesh);
      disposables.push(geo, mat);
    }

    // 4. Sections & GA Zones
    const visibleSections = viewer.sections.filter(
      (s) => activeLevelId === "all" || !s.level_id || s.level_id === activeLevelId
    );
    const visibleSectionIds = new Set(visibleSections.map((s) => s.id));

    for (const sec of visibleSections) {
      const w = Number(sec.dimensions_json?.width_m ?? 10);
      const d = Number(sec.dimensions_json?.depth_m ?? 8);
      const geo = new THREE.BoxGeometry(w, 0.08, d);
      const mat = new THREE.MeshStandardMaterial({
        color: sec.id === activeSectionId ? 0xc85a32 : 0x3b82f6,
        transparent: true,
        opacity: 0.22,
      });
      const mesh = new THREE.Mesh(geo, mat);
      const pos = canonicalToThree(
        Number(sec.position_json?.x ?? 0),
        Number(sec.position_json?.y ?? 0) + 0.04,
        Number(sec.position_json?.z ?? 0),
        transform
      );
      mesh.position.set(pos.x, pos.y, pos.z);
      mesh.rotation.y = THREE.MathUtils.degToRad(-Number(sec.position_json?.rotation_deg ?? 0));
      scene.add(mesh);
      disposables.push(geo, mat);
    }

    for (const zone of viewer.zones.filter((z) => visibleSectionIds.has(z.section_id))) {
      const w = Number(zone.dimensions_json?.width_m ?? 6);
      const d = Number(zone.dimensions_json?.depth_m ?? 4);
      const geo = new THREE.BoxGeometry(w, 0.14, d);
      const mat = new THREE.MeshStandardMaterial({
        color: 0x10b981,
        transparent: true,
        opacity: 0.35,
      });
      const mesh = new THREE.Mesh(geo, mat);
      const pos = canonicalToThree(
        Number(zone.position_json?.x ?? 0),
        Number(zone.position_json?.y ?? 0) + 0.07,
        Number(zone.position_json?.z ?? 0),
        transform
      );
      mesh.position.set(pos.x, pos.y, pos.z);
      scene.add(mesh);
      disposables.push(geo, mat);
    }

    // 5. Individual Seats
    const seatGeo = new THREE.BoxGeometry(0.48, 0.45, 0.48);
    disposables.push(seatGeo);
    const seatMeshMap = new Map<string, THREE.Mesh>();

    for (const seat of viewer.seats.filter((s) => visibleSectionIds.has(s.section_id))) {
      const inv = seatInvMapRef.current.get(seat.id);
      const status: SeatDisplayStatus = inv?.display_status || "unavailable";
      const mat = new THREE.MeshStandardMaterial({ color: SEAT_COLORS[status] });
      const mesh = new THREE.Mesh(seatGeo, mat);
      const pos = canonicalToThree(seat.x_m, seat.y_m + 0.25, seat.z_m, transform);
      mesh.position.set(pos.x, pos.y, pos.z);
      mesh.rotation.y = THREE.MathUtils.degToRad(-seat.yaw_deg);
      mesh.userData = { seat };
      scene.add(mesh);
      seatMeshMap.set(seat.id, mesh);
      disposables.push(mat);
    }
    seatMeshesRef.current = seatMeshMap;

    // Sightline group
    const sightGroup = new THREE.Group();
    scene.add(sightGroup);
    sightlineGroupRef.current = sightGroup;

    // Pointer seat picking
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    let downX = 0;
    let downY = 0;

    const handlePointerDown = (e: PointerEvent) => {
      downX = e.clientX;
      downY = e.clientY;
    };

    const handlePointerUp = (e: PointerEvent) => {
      if (Math.hypot(e.clientX - downX, e.clientY - downY) > 6) return; // Was a drag/orbit
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(Array.from(seatMeshMap.values()), false);
      if (hits.length > 0) {
        const seat = hits[0].object.userData?.seat as VenueSeat | undefined;
        if (seat) {
          onToggleSeatRef.current(seat, seatInvMapRef.current.get(seat.id));
        }
      }
    };

    renderer.domElement.addEventListener("pointerdown", handlePointerDown);
    renderer.domElement.addEventListener("pointerup", handlePointerUp);

    const handleResize = () => {
      if (!container) return;
      const w = container.clientWidth || 640;
      const h = container.clientHeight || 420;
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    };
    window.addEventListener("resize", handleResize);
    const resizeObserver =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => handleResize())
        : null;
    if (resizeObserver) resizeObserver.observe(container);

    let animId = 0;
    const animate = () => {
      animId = requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
    };
    animate();

    return () => {
      cancelAnimationFrame(animId);
      window.removeEventListener("resize", handleResize);
      resizeObserver?.disconnect();
      renderer.domElement.removeEventListener("pointerdown", handlePointerDown);
      renderer.domElement.removeEventListener("pointerup", handlePointerUp);
      controls.dispose();
      for (const d of disposables) d.dispose();
      renderer.dispose();
    };
  }, [viewer, activeLevelId, activeSectionId]);

  // Synchronize seat highlight colors whenever selectedSeatIds or seat_inventory changes
  useEffect(() => {
    for (const [seatId, mesh] of seatMeshesRef.current.entries()) {
      const inv = seatInvMap.get(seatId);
      const status: SeatDisplayStatus = selectedSeatIds.includes(seatId)
        ? "selected_by_user"
        : inv?.display_status || "unavailable";
      const mat = mesh.material as THREE.MeshStandardMaterial;
      mat.color.setHex(SEAT_COLORS[status]);
      mesh.scale.setScalar(selectedSeatIds.includes(seatId) ? 1.2 : 1.0);
    }
  }, [selectedSeatIds, seatInvMap]);

  // Render visible sightline ray when inspecting seat POV
  useEffect(() => {
    const group = sightlineGroupRef.current;
    if (!group) return;
    group.clear();
    if (!sightlineInfo) return;
    const pts = [
      new THREE.Vector3(sightlineInfo.eyePosition.x, sightlineInfo.eyePosition.y, sightlineInfo.eyePosition.z),
      new THREE.Vector3(sightlineInfo.stageTarget.x, sightlineInfo.stageTarget.y, sightlineInfo.stageTarget.z),
    ];
    const lineGeo = new THREE.BufferGeometry().setFromPoints(pts);
    const lineMat = new THREE.LineBasicMaterial({ color: 0xc85a32 });
    const line = new THREE.Line(lineGeo, lineMat);
    group.add(line);
  }, [sightlineInfo]);

  if (webglError) {
    return (
      <div className="p-6 bg-amber-50 border border-amber-200 rounded-xl space-y-3 text-sm text-amber-900">
        <p>{webglError}</p>
        <button
          type="button"
          onClick={onFallbackTo2D}
          className="px-4 py-2 rounded-lg bg-[#191817] text-white text-xs font-semibold"
        >
          Switch to 2D Seating Map
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      {/* 3D Status & Camera Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2 bg-[#FAF8F4] border border-[#E8E5DC] rounded-xl p-2.5 text-xs">
        <span
          data-testid="venueview-3d-source-badge"
          className={`px-2.5 py-1 rounded-full font-medium ${
            assetStatus === "loaded_glb"
              ? "bg-emerald-100 text-emerald-900"
              : "bg-amber-100 text-amber-900"
          }`}
        >
          {assetMessage}
        </span>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={resetCameraToFit}
            className="px-2.5 py-1 border border-[#D6CFC2] rounded bg-white hover:bg-[#F4F2EC]"
          >
            Fit Venue
          </button>
          <button
            type="button"
            onClick={focusOnSection}
            className="px-2.5 py-1 border border-[#D6CFC2] rounded bg-white hover:bg-[#F4F2EC]"
          >
            Focus Section
          </button>
          <button
            type="button"
            disabled={!focusedSeatId && selectedSeatIds.length === 0}
            onClick={inspectSelectedSeatSightline}
            className="px-2.5 py-1 rounded bg-[#C85A32] text-white hover:bg-[#B24D28] disabled:opacity-40"
          >
            Inspect Seat Sightline
          </button>
        </div>
      </div>

      {/* Sightline Preview Readout */}
      {sightlineInfo && (
        <div
          data-testid="venueview-sightline-info"
          className="px-3 py-2 rounded-lg bg-[#191817] text-[#FAFAF7] text-xs flex flex-wrap items-center justify-between gap-2"
        >
          <span>
            <strong>{cameraMode === "seat_pov" ? "Seat POV Active" : "Sightline"}:</strong>{" "}
            {sightlineInfo.note} (Yaw: {sightlineInfo.yawDeg}°, Pitch: {sightlineInfo.pitchDeg}°)
          </span>
          <button
            type="button"
            onClick={resetCameraToFit}
            className="underline text-amber-300 hover:text-amber-200"
          >
            Exit Seat POV
          </button>
        </div>
      )}

      {/* WebGL Canvas Container */}
      <div
        ref={containerRef}
        data-testid="venueview-3d-canvas"
        role="img"
        aria-label="Interactive 3D VenueView Digital Twin"
        className="w-full h-[clamp(300px,45vh,420px)] border border-[#E2DDD2] rounded-xl overflow-hidden bg-[#FAF8F4]"
      />
    </div>
  );
}
