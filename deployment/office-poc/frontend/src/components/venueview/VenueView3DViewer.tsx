"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
  computeSeatYawTowardStage,
  resolveSeatMediaAsset,
  SightlinePreview,
  validateGlbAssetUri,
} from "@/lib/venueview/spatial3d";
import {
  normalizeSeatTier,
  SeatTierClass,
} from "@/lib/venueview/auditorium3d";
import {
  getEnvironmentProfile,
  resolvePlatformEnvironment,
} from "@/lib/venueview/environmentResolver";
import { buildOutdoorAmphitheatreScene } from "@/lib/venueview/amphitheatreBuilder";
import { buildOutdoorStadiumScene } from "@/lib/venueview/stadiumBuilder";
import {
  clampOutdoorExplorePosition,
  computeOutdoorExploreBounds,
  deriveOutdoorExploreViewpoints,
  OutdoorViewpoint,
} from "@/lib/venueview/outdoorExploreViewpoints";
import { buildIndoorAuditoriumScene } from "@/lib/venueview/cinemaAuditoriumBuilder";

const TIER_AVAILABLE_COLORS: Record<SeatTierClass, number> = {
  vip: 0x991b1b, // Rich Crimson / Burgundy Velvet (VIP / Gold)
  premium: 0x1e40af, // Deep Sapphire Velvet (Premium / Silver)
  standard: 0x475569, // Tailored Slate Upholstery (Standard)
  economy: 0x78716c, // Warm Taupe Upholstery (Economy / Bronze)
};

const TIER_SCALES: Record<SeatTierClass, [number, number, number]> = {
  vip: [1.14, 1.12, 1.12],
  premium: [1.06, 1.06, 1.05],
  standard: [1.0, 1.0, 1.0],
  economy: [0.92, 0.92, 0.92],
};

function getAvailableSeatColor(tierLabel?: string | null): number {
  return TIER_AVAILABLE_COLORS[normalizeSeatTier(tierLabel)];
}

interface VenueView3DViewerProps {
  viewer: EventVenueViewerData;
  selectedSeatIds: string[];
  inspectedSeatId: string | null;
  cameraMode: "orbit" | "seat_pov";
  activeSectionId: string;
  activeLevelId: string | "all";
  onSeatClick: (seat: VenueSeat, inv?: EventSeatInventoryItem) => void;
  onZoneClick?: (sectionId: string, zoneId: string) => void;
  onClearInspectedSeat?: () => void;
  onEnterSeatPov?: () => void;
  inspectedZoneId?: string | null;
  onClearInspectedZone?: () => void;
  gaQuantity?: number;
  onGaQuantityChange?: (qty: number) => void;
  onHoldZone?: (sectionId: string, qty: number) => void;
  immersive?: boolean;
  exploreMode?: "digital_twin" | "outdoor_explore";
  onExitPov: () => void;
  onAddInspectedSeat?: (seat: VenueSeat) => void;
  onRemoveInspectedSeat?: (seat: VenueSeat) => void;
  onInspectSeatView?: (seat: VenueSeat) => void;
  onPrevSelectedSeat?: () => void;
  onNextSelectedSeat?: () => void;
  onReviewSelectedSeats?: () => void;
  onFallbackTo2D: () => void;
}

const SEAT_COLORS: Record<SeatDisplayStatus, number> = {
  available: 0x475569,
  selected_by_user: 0xf59e0b,
  held: 0xb45309,
  booked: 0x27272a,
  unavailable: 0x3f3f46,
  restricted: 0x7c3aed,
};

const INSPECTING_HIGHLIGHT_COLOR = 0xf59e0b;

export function VenueView3DViewer({
  viewer,
  selectedSeatIds,
  inspectedSeatId,
  cameraMode,
  activeSectionId,
  activeLevelId,
  onSeatClick,
  onZoneClick,
  onClearInspectedSeat,
  onEnterSeatPov,
  inspectedZoneId,
  onClearInspectedZone,
  gaQuantity = 1,
  onGaQuantityChange,
  onHoldZone,
  immersive = true,
  exploreMode = "digital_twin",
  onExitPov,
  onAddInspectedSeat,
  onRemoveInspectedSeat,
  onInspectSeatView,
  onPrevSelectedSeat,
  onNextSelectedSeat,
  onReviewSelectedSeats,
  onFallbackTo2D,
}: VenueView3DViewerProps) {
  const viewportWrapperRef = useRef<HTMLDivElement | null>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const instancedSeatsRef = useRef<THREE.InstancedMesh | null>(null);
  const instancedFramesRef = useRef<THREE.InstancedMesh | null>(null);
  const gltfSeatMeshesRef = useRef<THREE.InstancedMesh[]>([]);
  const zoneMeshesRef = useRef<THREE.Mesh[]>([]);
  const visibleSeatsRef = useRef<VenueSeat[]>([]);
  const [gltfSeatReadyTick, setGltfSeatReadyTick] = useState(0);
  const sightlineGroupRef = useRef<THREE.Group | null>(null);
  const camAnimRef = useRef<{
    startPos: THREE.Vector3;
    endPos: THREE.Vector3;
    startTarget: THREE.Vector3;
    endTarget: THREE.Vector3;
    startTime: number;
    durationMs: number;
  } | null>(null);

  const [webglError, setWebglError] = useState<string | null>(null);
  const [assetStatus, setAssetStatus] = useState<"loading" | "loaded_glb" | "procedural" | "error">("procedural");
  const [assetMessage, setAssetMessage] = useState<string>("Architectural 3D Digital Twin built from published layout.");
  const [sightlineInfo, setSightlineInfo] = useState<SightlinePreview | null>(null);
  const outdoorViewpoints = useMemo(() => deriveOutdoorExploreViewpoints(viewer), [viewer]);
  const outdoorBounds = useMemo(() => computeOutdoorExploreBounds(viewer), [viewer]);
  const [activeViewpointId, setActiveViewpointId] = useState<OutdoorViewpoint["id"]>("audience_floor");
  const exploreModeRef = useRef(exploreMode);
  useEffect(() => {
    exploreModeRef.current = exploreMode;
  }, [exploreMode]);
  const [hoveredInfo, setHoveredInfo] = useState<
    | {
        kind: "seat";
        seat: VenueSeat;
        status: SeatDisplayStatus;
        tier?: string;
        priceLabel?: string;
        x: number;
        y: number;
      }
    | {
        kind: "zone";
        zoneName: string;
        sectionName: string;
        available: number;
        priceLabel: string;
        x: number;
        y: number;
      }
    | null
  >(null);

  const seatInvMap = useMemo(() => {
    const map = new Map<string, EventSeatInventoryItem>();
    for (const item of viewer.seat_inventory || []) {
      map.set(item.seat_id, item);
    }
    return map;
  }, [viewer.seat_inventory]);

  const sectionNameMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of viewer.sections) map.set(s.id, s.name);
    return map;
  }, [viewer.sections]);

  const sectionMap = useMemo(() => {
    const map = new Map(viewer.sections.map((s) => [s.id, s]));
    return map;
  }, [viewer.sections]);

  const sectionInvMap = useMemo(() => {
    const map = new Map((viewer.section_inventory || []).map((i) => [i.section_id, i]));
    return map;
  }, [viewer.section_inventory]);

  const rowLabelMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const r of viewer.rows) {
      if (r.row_label) map.set(r.id, r.row_label);
    }
    return map;
  }, [viewer.rows]);

  const onSeatClickRef = useRef(onSeatClick);
  onSeatClickRef.current = onSeatClick;
  const seatInvMapRef = useRef(seatInvMap);
  seatInvMapRef.current = seatInvMap;
  const selectedSeatIdsRef = useRef(selectedSeatIds);
  selectedSeatIdsRef.current = selectedSeatIds;
  const inspectedSeatIdRef = useRef(inspectedSeatId);
  inspectedSeatIdRef.current = inspectedSeatId;
  const cameraModeRef = useRef(cameraMode);
  cameraModeRef.current = cameraMode;
  const savedOrbitPoseRef = useRef<{ pos: THREE.Vector3; target: THREE.Vector3 } | null>(null);
  const [hoveredSeatId, setHoveredSeatId] = useState<string | null>(null);

  const animateCameraTo = useCallback(
    (endPos: THREE.Vector3, endTarget: THREE.Vector3, durationMs = 550) => {
      const cam = cameraRef.current;
      const ctrl = controlsRef.current;
      if (!cam || !ctrl) return;
      camAnimRef.current = {
        startPos: cam.position.clone(),
        endPos,
        startTarget: ctrl.target.clone(),
        endTarget,
        startTime: performance.now(),
        durationMs,
      };
    },
    []
  );

  const jumpToOutdoorViewpoint = useCallback(
    (vp: OutdoorViewpoint) => {
      setActiveViewpointId(vp.id);
      const cam = cameraRef.current;
      const ctrl = controlsRef.current;
      const posVec = new THREE.Vector3(...vp.position);
      const lookVec = new THREE.Vector3(...vp.lookAt);
      const dir = lookVec.clone().sub(posVec).normalize();
      const targetVec = vp.id === "overview" ? lookVec : posVec.clone().add(dir.multiplyScalar(0.45));
      if (cam && ctrl) {
        cam.fov = vp.id === "overview" ? 48 : 58;
        cam.updateProjectionMatrix();
        if (vp.id === "overview") {
          ctrl.minDistance = 4;
          ctrl.maxDistance = 160;
          ctrl.enablePan = true;
        } else {
          ctrl.minDistance = 0.25;
          ctrl.maxDistance = 0.7;
          ctrl.enablePan = false;
        }
      }
      animateCameraTo(posVec, targetVec, 650);
    },
    [animateCameraTo]
  );

  const moveOutdoorCamera = useCallback(
    (forwardMeters: number, rightMeters: number) => {
      const cam = cameraRef.current;
      const ctrl = controlsRef.current;
      if (!cam || !ctrl) return;
      const forward = ctrl.target.clone().sub(cam.position);
      forward.y = 0;
      if (forward.lengthSq() < 1e-6) forward.set(0, 0, -1);
      forward.normalize();
      const right = new THREE.Vector3().crossVectors(forward, new THREE.Vector3(0, 1, 0)).normalize();
      const delta = forward.multiplyScalar(forwardMeters).add(right.multiplyScalar(rightMeters));
      const [nx, ny, nz] = clampOutdoorExplorePosition(
        cam.position.x + delta.x,
        cam.position.y,
        cam.position.z + delta.z,
        outdoorBounds
      );
      const actualDelta = new THREE.Vector3(nx - cam.position.x, ny - cam.position.y, nz - cam.position.z);
      cam.position.add(actualDelta);
      ctrl.target.add(actualDelta);
      ctrl.update();
    },
    [outdoorBounds]
  );

  const resetCameraToFit = useCallback(() => {
    const saved = savedOrbitPoseRef.current;
    if (cameraModeRef.current === "seat_pov" && saved) {
      savedOrbitPoseRef.current = null;
      animateCameraTo(saved.pos, saved.target);
      onExitPov();
      return;
    }
    if (exploreModeRef.current === "outdoor_explore") {
      const defaultVp =
        outdoorViewpoints.find((v) => v.id === "audience_floor") || outdoorViewpoints[0];
      if (defaultVp) {
        jumpToOutdoorViewpoint(defaultVp);
        onExitPov();
        return;
      }
    }
    const platformEnv = resolvePlatformEnvironment(viewer);
    const profile = getEnvironmentProfile(platformEnv, viewer.seats.length);
    const [cx, cy, cz] = profile.defaultCameraOffset;
    const [tx, ty, tz] = profile.defaultTarget;
    animateCameraTo(new THREE.Vector3(cx, cy, cz), new THREE.Vector3(tx, ty, tz));
    onExitPov();
  }, [animateCameraTo, jumpToOutdoorViewpoint, onExitPov, outdoorViewpoints, viewer]);

  const zoomBy = useCallback((factor: number) => {
    const cam = cameraRef.current;
    const ctrl = controlsRef.current;
    if (!cam || !ctrl) return;
    if (exploreModeRef.current === "outdoor_explore") {
      cam.fov = THREE.MathUtils.clamp(cam.fov * factor, 28, 72);
      cam.updateProjectionMatrix();
      return;
    }
    const offset = cam.position.clone().sub(ctrl.target);
    const nextLen = THREE.MathUtils.clamp(offset.length() * factor, ctrl.minDistance, ctrl.maxDistance);
    offset.setLength(nextLen);
    animateCameraTo(ctrl.target.clone().add(offset), ctrl.target.clone(), 220);
  }, [animateCameraTo]);

  const toggleFullscreen = useCallback(async () => {
    const el = viewportWrapperRef.current || containerRef.current;
    if (!el || typeof document === "undefined") return;
    try {
      if (!document.fullscreenElement) {
        await el.requestFullscreen();
        setIsFullscreen(true);
      } else {
        await document.exitFullscreen();
        setIsFullscreen(false);
      }
    } catch {
      // Fullscreen API unavailable in restricted iframe/headless contexts
    }
  }, []);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const onFsChange = () => setIsFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", onFsChange);
    return () => document.removeEventListener("fullscreenchange", onFsChange);
  }, []);

  const focusOnSection = useCallback(() => {
    const secSeats = viewer.seats.filter((s) => s.section_id === activeSectionId);
    let targetVec: THREE.Vector3;
    if (secSeats.length > 0) {
      const avgX = secSeats.reduce((acc, s) => acc + s.x_m, 0) / secSeats.length;
      const avgY = secSeats.reduce((acc, s) => acc + s.y_m, 0) / secSeats.length;
      const avgZ = secSeats.reduce((acc, s) => acc + s.z_m, 0) / secSeats.length;
      const pos = canonicalToThree(avgX, avgY, avgZ, viewer.layout?.transform_json);
      targetVec = new THREE.Vector3(pos.x, pos.y + 0.5, pos.z);
    } else {
      const sec = viewer.sections.find((s) => s.id === activeSectionId);
      if (!sec) return;
      const pos = canonicalToThree(
        Number(sec.position_json?.x ?? 0),
        Number(sec.position_json?.y ?? 0),
        Number(sec.position_json?.z ?? 0),
        viewer.layout?.transform_json
      );
      targetVec = new THREE.Vector3(pos.x, pos.y + 0.5, pos.z);
    }
    animateCameraTo(
      new THREE.Vector3(targetVec.x + 2, targetVec.y + 7.5, targetVec.z + 11),
      targetVec
    );
    onExitPov();
  }, [activeSectionId, animateCameraTo, onExitPov, viewer.layout, viewer.seats, viewer.sections]);

  // Synchronize OrbitControls limits, FOV & camera target whenever cameraMode or inspectedSeatId changes
  useEffect(() => {
    const ctrl = controlsRef.current;
    const cam = cameraRef.current;
    if (!ctrl || !cam) return;

    if (cameraMode === "seat_pov" && inspectedSeatId) {
      const seat = viewer.seats.find((s) => s.id === inspectedSeatId);
      if (seat) {
        if (!savedOrbitPoseRef.current) {
          savedOrbitPoseRef.current = { pos: cam.position.clone(), target: ctrl.target.clone() };
        }
        const preview = computeSeatCameraAndSightline(
          seat,
          viewer.spatial_features,
          viewer.layout?.transform_json
        );
        setSightlineInfo(preview);
        ctrl.maxPolarAngle = Math.PI * 0.72;
        ctrl.minDistance = 0.5;
        ctrl.enablePan = false;
        cam.fov = 58;
        cam.updateProjectionMatrix();
        setHoveredInfo(null);
        animateCameraTo(
          new THREE.Vector3(preview.eyePosition.x, preview.eyePosition.y, preview.eyePosition.z),
          new THREE.Vector3(preview.stageTarget.x, preview.stageTarget.y, preview.stageTarget.z),
          650
        );
        ctrl.update();
        return;
      }
    }

    if (exploreMode === "outdoor_explore") {
      setSightlineInfo(null);
      ctrl.minPolarAngle = Math.PI * 0.14;
      ctrl.maxPolarAngle = Math.PI * 0.88;
      const vp =
        outdoorViewpoints.find((v) => v.id === activeViewpointId) || outdoorViewpoints[0];
      if (vp) {
        jumpToOutdoorViewpoint(vp);
      }
      return;
    }

    setSightlineInfo(null);
    const platformEnv = resolvePlatformEnvironment(viewer);
    const profile = getEnvironmentProfile(platformEnv, viewer.seats.length);
    ctrl.minPolarAngle = 0.05;
    ctrl.maxPolarAngle = Math.PI / 2 - 0.02;
    ctrl.minDistance = 3.2;
    ctrl.maxDistance = profile.maxOrbitDistance;
    ctrl.enablePan = true;
    cam.fov = 46;
    cam.updateProjectionMatrix();
    const saved = savedOrbitPoseRef.current;
    if (saved) {
      savedOrbitPoseRef.current = null;
      animateCameraTo(saved.pos, saved.target, 550);
    } else {
      const [cx, cy, cz] = profile.defaultCameraOffset;
      const [tx, ty, tz] = profile.defaultTarget;
      animateCameraTo(new THREE.Vector3(cx, cy, cz), new THREE.Vector3(tx, ty, tz), 550);
    }
    ctrl.update();
  }, [cameraMode, exploreMode, inspectedSeatId, animateCameraTo, jumpToOutdoorViewpoint, outdoorViewpoints, viewer]);

  // Keyboard WASD / Arrow navigation inside native 3D Outdoor Explore
  useEffect(() => {
    if (exploreMode !== "outdoor_explore" || typeof window === "undefined") return;
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      const step = e.shiftKey ? 3.5 : 1.8;
      switch (e.key.toLowerCase()) {
        case "w":
        case "arrowup":
          e.preventDefault();
          moveOutdoorCamera(step, 0);
          break;
        case "s":
        case "arrowdown":
          e.preventDefault();
          moveOutdoorCamera(-step, 0);
          break;
        case "a":
        case "arrowleft":
          e.preventDefault();
          moveOutdoorCamera(0, -step);
          break;
        case "d":
        case "arrowright":
          e.preventDefault();
          moveOutdoorCamera(0, step);
          break;
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [exploreMode, moveOutdoorCamera]);

  // Build Three.js scene & two-tone instanced theatre chairs
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    if (!viewer.layout) {
      setAssetStatus("error");
      setAssetMessage("Published 3D layout metadata is missing for this event.");
      return;
    }

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "high-performance" });
    } catch {
      setWebglError("WebGL is unavailable in this browser/device. Falling back to 2D map.");
      return;
    }

    const width = container.clientWidth || 640;
    const height = container.clientHeight || 480;
    renderer.setSize(width, height);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    const platformEnv = resolvePlatformEnvironment(viewer);
    const profile = getEnvironmentProfile(platformEnv, viewer.seats.length);

    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.22;
    renderer.setClearColor(profile.isOutdoor ? 0xdbeafe : 0x12141b);
    container.innerHTML = "";
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();

    const camera = new THREE.PerspectiveCamera(46, width / height, 0.1, 800);
    const boundsW = Number(viewer.layout.bounds_json?.width_m ?? 36);
    const boundsD = Number(viewer.layout.bounds_json?.depth_m ?? 44);
    const [cx, cy, cz] = profile.defaultCameraOffset;
    const [tx, ty, tz] = profile.defaultTarget;
    camera.position.set(cx, cy, cz);
    cameraRef.current = camera;

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.maxPolarAngle = Math.PI / 2 - 0.02;
    controls.minDistance = 3.2;
    controls.maxDistance = profile.maxOrbitDistance;
    controls.target.set(tx, ty, tz);
    controls.update();
    controlsRef.current = controls;

    const disposables: Array<{ dispose: () => void }> = [];
    let isDisposed = false;

    const visibleSections = viewer.sections.filter(
      (s) => activeLevelId === "all" || !s.level_id || s.level_id === activeLevelId
    );
    const visibleSectionIds = new Set(visibleSections.map((s) => s.id));
    const visibleSeats = viewer.seats.filter((s) => visibleSectionIds.has(s.section_id));
    visibleSeatsRef.current = visibleSeats;

    // Optional registered GLB/GLTF venue override
    const glbAsset = (viewer.assets || []).find(
      (a) => a.format?.toLowerCase() === "glb" || a.format?.toLowerCase() === "gltf"
    );
    const assetCheck = validateGlbAssetUri(glbAsset);
    let gltfGroup: THREE.Object3D | null = null;
    if (assetCheck.isLoadable && assetCheck.resolvedUrl) {
      const loader = new GLTFLoader();
      loader.load(
        assetCheck.resolvedUrl,
        (gltf) => {
          gltfGroup = gltf.scene;
          scene.add(gltf.scene);
        },
        undefined,
        () => {}
      );
    }

    instancedFramesRef.current = null;
    instancedSeatsRef.current = null;
    gltfSeatMeshesRef.current = [];
    setAssetStatus("loading");
    setAssetMessage(`Loading CC0 GLTF & HDRI ${profile.label}...`);

    const onBuilderReady = (seatMeshes: THREE.InstancedMesh[]) => {
      gltfSeatMeshesRef.current = seatMeshes;
      zoneMeshesRef.current = scene.children.filter(
        (obj): obj is THREE.Mesh => obj instanceof THREE.Mesh && Boolean(obj.userData?.zoneId)
      );
      setAssetStatus("loaded_glb");
      setAssetMessage(`3D ${profile.label} Simulator (Poly Haven CC0 GLTF + HDRI).`);
      setGltfSeatReadyTick((t) => t + 1);
    };

    const onBuilderError = (message: string) => {
      if (isDisposed) return;
      setAssetStatus("error");
      setAssetMessage(message);
    };

    if (profile.rendererPipeline === "amphitheatre") {
      buildOutdoorAmphitheatreScene(
        renderer,
        scene,
        viewer,
        visibleSeats,
        activeLevelId,
        activeSectionId,
        disposables,
        () => isDisposed,
        onBuilderReady,
        onBuilderError
      );
    } else if (profile.rendererPipeline === "stadium") {
      buildOutdoorStadiumScene(
        renderer,
        scene,
        viewer,
        platformEnv,
        visibleSeats,
        disposables,
        () => isDisposed,
        onBuilderReady,
        onBuilderError
      );
    } else {
      buildIndoorAuditoriumScene(
        renderer,
        scene,
        viewer,
        platformEnv,
        visibleSeats,
        activeLevelId,
        disposables,
        () => isDisposed,
        onBuilderReady,
        onBuilderError
      );
    }

    // Sightline group
    const sightGroup = new THREE.Group();
    scene.add(sightGroup);
    sightlineGroupRef.current = sightGroup;

    // Pointer raycasting for instanced chairs (both upholstery and frame)
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    let downX = 0;
    let downY = 0;

    const handlePointerDown = (e: PointerEvent) => {
      downX = e.clientX;
      downY = e.clientY;
    };

    const pickTargetAt = (
      clientX: number,
      clientY: number
    ): { kind: "seat"; seat: VenueSeat } | { kind: "zone"; zoneId: string; sectionId: string } | null => {
      const targets: THREE.Object3D[] = [];
      for (const gm of gltfSeatMeshesRef.current) targets.push(gm);
      if (instancedSeatsRef.current) targets.push(instancedSeatsRef.current);
      if (instancedFramesRef.current) targets.push(instancedFramesRef.current);
      for (const zm of zoneMeshesRef.current) targets.push(zm);
      if (targets.length === 0) return null;
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(targets, false);
      if (hits.length > 0) {
        const hit = hits[0];
        if (typeof hit.instanceId === "number") {
          const seatIndices = hit.object?.userData?.seatIndices as number[] | undefined;
          const globalIdx = Array.isArray(seatIndices) ? seatIndices[hit.instanceId] : hit.instanceId;
          const seat = visibleSeatsRef.current[globalIdx];
          if (seat) return { kind: "seat", seat };
        }
        const zId = hit.object?.userData?.zoneId;
        const sId = hit.object?.userData?.sectionId;
        if (typeof zId === "string" && typeof sId === "string") {
          return { kind: "zone", zoneId: zId, sectionId: sId };
        }
      }
      return null;
    };

    const handlePointerUp = (e: PointerEvent) => {
      if (Math.hypot(e.clientX - downX, e.clientY - downY) > 6) return;
      const picked = pickTargetAt(e.clientX, e.clientY);
      if (picked?.kind === "seat") {
        onSeatClickRef.current(picked.seat, seatInvMapRef.current.get(picked.seat.id));
      } else if (picked?.kind === "zone" && onZoneClick) {
        onZoneClick(picked.sectionId, picked.zoneId);
      }
    };

    const handlePointerMove = (e: PointerEvent) => {
      const picked = pickTargetAt(e.clientX, e.clientY);
      if (!picked) {
        setHoveredInfo(null);
        setHoveredSeatId(null);
        renderer.domElement.style.cursor = "grab";
        return;
      }
      const rect = renderer.domElement.getBoundingClientRect();
      if (picked.kind === "seat") {
        const seat = picked.seat;
        setHoveredSeatId(seat.id);
        const inv = seatInvMapRef.current.get(seat.id);
        const sec = sectionMap.get(seat.section_id);
        const status: SeatDisplayStatus = selectedSeatIdsRef.current.includes(seat.id)
          ? "selected_by_user"
          : inv?.display_status || "unavailable";
        const priceLabel =
          viewer.pricing.is_free_booking || (inv?.price_amount ?? 0) <= 0
            ? "Free Admission"
            : `₹${inv?.price_amount.toFixed(0)}`;
        renderer.domElement.style.cursor =
          status === "available" || status === "selected_by_user" ? "pointer" : "not-allowed";
        setHoveredInfo({
          kind: "seat",
          seat,
          status,
          tier: sec?.pricing_tier || undefined,
          priceLabel,
          x: e.clientX - rect.left,
          y: e.clientY - rect.top,
        });
      } else {
        setHoveredSeatId(null);
        const zone = viewer.zones.find((z) => z.id === picked.zoneId);
        const secInv = sectionInvMap.get(picked.sectionId);
        const available = secInv?.available_capacity ?? zone?.capacity ?? 0;
        const priceLabel =
          viewer.pricing.is_free_booking || (secInv?.price_amount ?? 0) <= 0
            ? "Free Admission"
            : `₹${secInv?.price_amount.toFixed(0)}`;
        renderer.domElement.style.cursor = available > 0 ? "pointer" : "not-allowed";
        setHoveredInfo({
          kind: "zone",
          zoneName: zone?.name || "Standing / GA Zone",
          sectionName: sectionNameMap.get(picked.sectionId) || "Section",
          available,
          priceLabel,
          x: e.clientX - rect.left,
          y: e.clientY - rect.top,
        });
      }
    };

    const handlePointerLeave = () => {
      setHoveredInfo(null);
      setHoveredSeatId(null);
    };

    renderer.domElement.addEventListener("pointerdown", handlePointerDown);
    renderer.domElement.addEventListener("pointerup", handlePointerUp);
    renderer.domElement.addEventListener("pointermove", handlePointerMove);
    renderer.domElement.addEventListener("pointerleave", handlePointerLeave);

    const handleResize = () => {
      if (!container) return;
      const w = container.clientWidth || 640;
      const h = container.clientHeight || 480;
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    };
    window.addEventListener("resize", handleResize);
    const resizeObserver =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => handleResize()) : null;
    if (resizeObserver) resizeObserver.observe(container);

    let animId = 0;
    const animate = (now: number) => {
      animId = requestAnimationFrame(animate);
      const anim = camAnimRef.current;
      if (anim) {
        const rawT = Math.min(1, (now - anim.startTime) / anim.durationMs);
        const easeT = 1 - Math.pow(1 - rawT, 3);
        camera.position.lerpVectors(anim.startPos, anim.endPos, easeT);
        controls.target.lerpVectors(anim.startTarget, anim.endTarget, easeT);
        if (rawT >= 1) camAnimRef.current = null;
      }
      controls.update();
      if (!profile.isOutdoor && cameraModeRef.current === "orbit") {
        const halfW = Math.max(12.5, Math.max(24, boundsW) * 0.52) - 1.2;
        const maxZ = Math.max(28, boundsD) * 0.5 + 5.0;
        const maxY = Math.max(9.6, Number(viewer.layout?.bounds_json?.height_m ?? 12) - 1.5);
        camera.position.x = THREE.MathUtils.clamp(camera.position.x, -halfW, halfW);
        camera.position.y = THREE.MathUtils.clamp(camera.position.y, 1.1, maxY);
        camera.position.z = THREE.MathUtils.clamp(camera.position.z, -4.5, maxZ);
      }
      renderer.render(scene, camera);
    };
    animId = requestAnimationFrame(animate);

    return () => {
      isDisposed = true;
      cancelAnimationFrame(animId);
      window.removeEventListener("resize", handleResize);
      resizeObserver?.disconnect();
      renderer.domElement.removeEventListener("pointerdown", handlePointerDown);
      renderer.domElement.removeEventListener("pointerup", handlePointerUp);
      renderer.domElement.removeEventListener("pointermove", handlePointerMove);
      renderer.domElement.removeEventListener("pointerleave", handlePointerLeave);
      if (gltfGroup) {
        gltfGroup.traverse((obj: any) => {
          if (obj.geometry) obj.geometry.dispose();
          if (obj.material) {
            const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
            for (const m of mats) m.dispose();
          }
        });
      }
      controls.dispose();
      for (const d of disposables) d.dispose();
      renderer.dispose();
    };
  }, [viewer, activeLevelId, activeSectionId]);

  // Lightweight instanced chair color & matrix update (no scene rebuild!)
  useEffect(() => {
    const seats = visibleSeatsRef.current;
    if (seats.length === 0 || !viewer.layout) return;

    const tmpColor = new THREE.Color();
    const resolveSeatColor = (seat: VenueSeat) => {
      const isSel = selectedSeatIds.includes(seat.id);
      const isInsp = inspectedSeatId === seat.id;
      const inv = seatInvMap.get(seat.id);
      if (isSel) return SEAT_COLORS.selected_by_user;
      if (isInsp) return INSPECTING_HIGHLIGHT_COLOR;
      if (hoveredSeatId === seat.id) return 0xfbbf24;
      const status: SeatDisplayStatus = inv?.display_status || "unavailable";
      if (status === "available") {
        const sec = sectionMap.get(seat.section_id);
        return getAvailableSeatColor(sec?.pricing_tier);
      }
      return SEAT_COLORS[status];
    };

    if (gltfSeatMeshesRef.current.length > 0) {
      for (const inst of gltfSeatMeshesRef.current) {
        const seatIndices = inst.userData?.seatIndices as number[] | undefined;
        if (!Array.isArray(seatIndices)) continue;
        if (inst.userData?.isTintable) {
          seatIndices.forEach((globalIdx, localIdx) => {
            const seat = seats[globalIdx];
            if (!seat) return;
            tmpColor.setHex(resolveSeatColor(seat));
            inst.setColorAt(localIdx, tmpColor);
          });
          if (inst.instanceColor) inst.instanceColor.needsUpdate = true;
        }
      }
      return;
    }

    const padInst = instancedSeatsRef.current;
    const frameInst = instancedFramesRef.current;
    if (!padInst || !frameInst) return;

    const transform = viewer.layout.transform_json;
    const dummy = new THREE.Object3D();

    seats.forEach((seat, idx) => {
      const pos = canonicalToThree(seat.x_m, seat.y_m, seat.z_m, transform);
      const yaw = computeSeatYawTowardStage(seat, viewer.spatial_features, transform);
      const isSel = selectedSeatIds.includes(seat.id);
      const isInsp = inspectedSeatId === seat.id;
      const sec = sectionMap.get(seat.section_id);
      const [sx, sy, sz] = TIER_SCALES[normalizeSeatTier(sec?.pricing_tier)];
      const selBoost = isSel || isInsp ? 1.09 : 1.0;
      dummy.position.set(pos.x, pos.y, pos.z);
      dummy.rotation.set(0, THREE.MathUtils.degToRad(yaw), 0);
      dummy.scale.set(sx * selBoost, sy * selBoost, sz * selBoost);
      dummy.updateMatrix();
      frameInst.setMatrixAt(idx, dummy.matrix);
      padInst.setMatrixAt(idx, dummy.matrix);

      tmpColor.setHex(resolveSeatColor(seat));
      padInst.setColorAt(idx, tmpColor);
    });
    frameInst.instanceMatrix.needsUpdate = true;
    padInst.instanceMatrix.needsUpdate = true;
    if (padInst.instanceColor) padInst.instanceColor.needsUpdate = true;
    frameInst.computeBoundingBox();
    frameInst.computeBoundingSphere();
    padInst.computeBoundingBox();
    padInst.computeBoundingSphere();
  }, [selectedSeatIds, inspectedSeatId, hoveredSeatId, gltfSeatReadyTick, seatInvMap, sectionMap, viewer.layout, viewer.spatial_features]);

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
    const lineMat = new THREE.LineBasicMaterial({ color: 0xf59e0b });
    const line = new THREE.Line(lineGeo, lineMat);
    group.add(line);
    return () => {
      lineGeo.dispose();
      lineMat.dispose();
    };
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

  const activeSeatObj = inspectedSeatId ? viewer.seats.find((s) => s.id === inspectedSeatId) : null;
  const activeSeatInv = activeSeatObj ? seatInvMap.get(activeSeatObj.id) : undefined;
  const activeSectionName = activeSeatObj ? sectionNameMap.get(activeSeatObj.section_id) || "Section" : "";
  const activeRowLabel = activeSeatObj ? rowLabelMap.get(activeSeatObj.row_id) || "" : "";
  const isInspectedSelected = activeSeatObj ? selectedSeatIds.includes(activeSeatObj.id) : false;
  const canAddInspected =
    Boolean(activeSeatObj) &&
    !isInspectedSelected &&
    Boolean(activeSeatInv?.is_bookable && activeSeatInv?.display_status === "available");

  const activeMedia = activeSeatObj
    ? resolveSeatMediaAsset(activeSeatObj, viewer.assets || [], activeRowLabel || undefined)
    : null;

  return (
    <div ref={viewportWrapperRef} className={immersive ? "relative w-full h-full" : "space-y-2.5"}>
      {/* Non-immersive toolbar fallback */}
      {!immersive && (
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
          {cameraMode === "seat_pov" && (
            <button
              type="button"
              data-testid="venueview-pov-btn"
              onClick={resetCameraToFit}
              className="px-2.5 py-1 rounded bg-[#191817] text-white font-medium hover:bg-[#333]"
            >
              Return to Auditorium
            </button>
          )}
          {activeSeatObj && onInspectSeatView && activeMedia?.kind !== "none" && (
            <button
              type="button"
              onClick={() => onInspectSeatView(activeSeatObj)}
              className="px-2.5 py-1 rounded bg-[#C85A32] text-white hover:bg-[#B24D28] font-medium"
            >
              360° Seat Photo
            </button>
          )}
        </div>
      </div>
      )}

      {/* Missing geometry notice if layout has no seats */}
      {viewer.seats.length === 0 && viewer.zones.length === 0 && (
        <div className="px-3 py-2 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-900">
          This layout has no seat or zone coordinates configured yet.
        </div>
      )}

      {/* Explicit 3D asset-loading error state (never silent fallback) */}
      {assetStatus === "error" && (
        <div
          role="alert"
          data-testid="venueview-3d-asset-error"
          className="px-3 py-2 rounded-lg bg-red-950/90 border border-red-400/50 text-xs text-red-100"
        >
          {assetMessage || "3D venue GLTF/HDRI assets failed to load."}
        </div>
      )}

      {/* WebGL Canvas Container */}
      <div className={immersive ? "relative w-full h-full" : "relative"}>
        {/* Top-Center Compact Translucent Seat-Class Legend */}
        <div
          data-testid="venueview-tier-legend"
          className="absolute top-3 left-1/2 -translate-x-1/2 z-20 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[11px] text-white/90 px-3.5 py-1.5 rounded-full bg-[#111318]/80 border border-white/15 backdrop-blur-md shadow-lg max-w-[calc(100%-24px)]"
        >
          <span className="inline-flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full bg-[#991b1b]" /> VIP / Gold</span>
          <span className="inline-flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full bg-[#1e40af]" /> Premium / Silver</span>
          <span className="inline-flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full bg-[#475569]" /> Standard</span>
          <span className="inline-flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full bg-[#78716c]" /> Economy / Bronze</span>
          <span className="inline-flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full bg-[#f59e0b]" /> Selected</span>
          <span className="inline-flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full bg-[#27272a] border border-white/25" /> Taken</span>
        </div>

        {/* Left-Side Vertical Floating Navigation Toolbar */}
        <div
          data-testid="venueview-floating-toolbar"
          className="absolute left-3 top-1/2 -translate-y-1/2 z-20 flex flex-col gap-1.5 p-1.5 rounded-2xl bg-[#111318]/80 border border-white/15 backdrop-blur-md shadow-xl text-white text-xs"
        >
          <button
            type="button"
            onClick={() => zoomBy(0.78)}
            title="Zoom In"
            aria-label="Zoom In"
            className="w-8 h-8 rounded-xl bg-white/5 hover:bg-white/15 flex items-center justify-center font-bold"
          >
            +
          </button>
          <button
            type="button"
            onClick={() => zoomBy(1.25)}
            title="Zoom Out"
            aria-label="Zoom Out"
            className="w-8 h-8 rounded-xl bg-white/5 hover:bg-white/15 flex items-center justify-center font-bold"
          >
            −
          </button>
          <button
            type="button"
            onClick={resetCameraToFit}
            title="Fit Venue / Reset View"
            aria-label="Fit Venue"
            className="w-8 h-8 rounded-xl bg-white/5 hover:bg-white/15 flex items-center justify-center text-[11px]"
          >
            ⌖
          </button>
          <button
            type="button"
            onClick={focusOnSection}
            title="Focus Active Section"
            aria-label="Focus Section"
            className="w-8 h-8 rounded-xl bg-white/5 hover:bg-white/15 flex items-center justify-center text-[11px]"
          >
            ◎
          </button>
          <button
            type="button"
            onClick={toggleFullscreen}
            title={isFullscreen ? "Exit Fullscreen" : "Enter Fullscreen"}
            aria-label="Toggle Fullscreen"
            className="w-8 h-8 rounded-xl bg-white/5 hover:bg-white/15 flex items-center justify-center text-[11px]"
          >
            {isFullscreen ? "✕" : "⛶"}
          </button>
          {cameraMode === "seat_pov" && (
            <button
              type="button"
              data-testid="venueview-pov-btn"
              onClick={resetCameraToFit}
              title="Return to Auditorium"
              aria-label="Return to Auditorium"
              className="w-8 h-8 rounded-xl bg-[#C85A32] hover:bg-[#B24D28] flex items-center justify-center text-[11px] font-bold"
            >
              ↺
            </button>
          )}
        </div>

        {/* Native 3D Outdoor Explore Viewpoints & Touch/Keyboard Walk Controls */}
        {exploreMode === "outdoor_explore" && (
          <div
            data-testid="outdoor-explore-controls"
            className="absolute bottom-20 left-3 right-3 sm:right-auto z-20 flex flex-col gap-2 max-w-md pointer-events-auto"
          >
            <div className="flex flex-wrap gap-1.5 p-2 rounded-2xl bg-[#111318]/85 border border-white/15 backdrop-blur-md shadow-xl">
              {outdoorViewpoints.map((vp) => {
                const isActive = vp.id === activeViewpointId;
                return (
                  <button
                    key={vp.id}
                    type="button"
                    data-testid={`outdoor-vp-${vp.id}`}
                    onClick={() => jumpToOutdoorViewpoint(vp)}
                    className={`px-2.5 py-1 rounded-xl text-[11px] font-medium transition-colors ${
                      isActive
                        ? "bg-[#C85A32] text-white"
                        : "bg-white/10 text-white/85 hover:bg-white/20"
                    }`}
                  >
                    {vp.label}
                  </button>
                );
              })}
            </div>
            <div className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-2xl bg-[#111318]/80 border border-white/15 backdrop-blur-md text-[11px] text-white/85 w-fit">
              <button
                type="button"
                aria-label="Move Forward"
                onClick={() => moveOutdoorCamera(2.5, 0)}
                className="px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 font-semibold"
              >
                ↑
              </button>
              <button
                type="button"
                aria-label="Move Left"
                onClick={() => moveOutdoorCamera(0, -2.5)}
                className="px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 font-semibold"
              >
                ←
              </button>
              <button
                type="button"
                aria-label="Move Backward"
                onClick={() => moveOutdoorCamera(-2.5, 0)}
                className="px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 font-semibold"
              >
                ↓
              </button>
              <button
                type="button"
                aria-label="Move Right"
                onClick={() => moveOutdoorCamera(0, 2.5)}
                className="px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 font-semibold"
              >
                →
              </button>
              <span className="hidden sm:inline text-white/60 ml-1">Drag to look 360° · WASD/Arrows to walk</span>
            </div>
          </div>
        )}

        <div
          ref={containerRef}
          data-testid="venueview-3d-canvas"
          data-camera-mode={cameraMode}
          data-seat-count={viewer.seats.length}
          data-eye-pos={
            sightlineInfo
              ? `${sightlineInfo.eyePosition.x},${sightlineInfo.eyePosition.y},${sightlineInfo.eyePosition.z}`
              : ""
          }
          data-sightline-dist={sightlineInfo ? String(sightlineInfo.distanceMeters) : ""}
          role="img"
          aria-label="Interactive 3D VenueView Digital Twin"
          className={
            immersive
              ? "w-full h-full overflow-hidden bg-[#111318]"
              : "w-full h-[clamp(520px,74vh,820px)] border border-[#E2DDD2] rounded-xl overflow-hidden bg-[#131110]"
          }
        />
        {hoveredInfo && (
          <div
            data-testid="venueview-hover-tooltip"
            className="pointer-events-none absolute z-20 px-3 py-2 rounded-xl bg-[#191817]/95 text-white text-[11px] shadow-xl border border-white/15 backdrop-blur-xs max-w-[260px]"
            style={{
              left: Math.max(10, Math.min(hoveredInfo.x + 14, (containerRef.current?.clientWidth || 720) - 270)),
              top: Math.max(10, hoveredInfo.y - 54),
            }}
          >
            {hoveredInfo.kind === "seat" ? (
              <>
                <div className="font-semibold text-white">
                  {sectionNameMap.get(hoveredInfo.seat.section_id) || "Section"} •{" "}
                  {rowLabelMap.get(hoveredInfo.seat.row_id)
                    ? `Row ${rowLabelMap.get(hoveredInfo.seat.row_id)}`
                    : "Row Unassigned"}{" "}
                  • {hoveredInfo.seat.seat_code}
                </div>
                <div className="text-white/80 capitalize mt-0.5">
                  {hoveredInfo.status.replace(/_/g, " ")}
                  {hoveredInfo.tier ? ` · ${hoveredInfo.tier}` : ""}
                  {hoveredInfo.priceLabel ? ` · ${hoveredInfo.priceLabel}` : ""}
                </div>
              </>
            ) : (
              <>
                <div className="font-semibold text-white">
                  {hoveredInfo.sectionName} · {hoveredInfo.zoneName}
                </div>
                <div className="text-white/80 mt-0.5">
                  {hoveredInfo.available} spots left · {hoveredInfo.priceLabel}
                </div>
              </>
            )}
          </div>
        )}

        {/* Floating Seat Detail Window Over the Venue (Reference Video Pattern) */}
        {activeSeatObj && (
          <div
            data-testid="venueview-floating-seat-card"
            className="absolute top-3 right-3 z-30 w-[min(330px,calc(100%-24px))] rounded-2xl bg-[#191817]/95 text-[#FAFAF7] p-4 space-y-3 text-xs shadow-2xl border border-white/15 backdrop-blur-md"
          >
            {(() => {
              const secObj = sectionMap.get(activeSeatObj.section_id);
              const sight =
                sightlineInfo ||
                computeSeatCameraAndSightline(
                  activeSeatObj,
                  viewer.spatial_features,
                  viewer.layout?.transform_json
                );
              return (
                <>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="text-[11px] uppercase tracking-wider text-amber-300 font-semibold">
                        {secObj?.pricing_tier || "Standard"} · {activeSectionName}
                      </div>
                      <div className="text-sm font-bold text-white mt-0.5" data-testid="pov-seat-heading">
                        Seat {activeSeatObj.seat_code}
                      </div>
                      <div className="text-white/75 mt-0.5">
                        {activeRowLabel ? `Row ${activeRowLabel}` : "Row"} · Seat {activeSeatObj.seat_label} ·{" "}
                        <span className="capitalize">
                          {(activeSeatInv?.display_status || "unavailable").replace(/_/g, " ")}
                        </span>
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="font-bold text-sm text-amber-300">
                        {viewer.pricing.is_free_booking
                          ? "Free"
                          : activeSeatInv?.price_amount
                          ? `₹${activeSeatInv.price_amount}`
                          : "—"}
                      </span>
                      {onClearInspectedSeat && (
                        <button
                          type="button"
                          aria-label="Close seat details"
                          onClick={onClearInspectedSeat}
                          className="w-6 h-6 rounded-full bg-white/10 hover:bg-white/20 text-white flex items-center justify-center text-xs"
                        >
                          ×
                        </button>
                      )}
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-2 text-[11px]">
                    <div className="bg-white/5 rounded-lg p-2">
                      <div className="text-white/60">Stage Distance</div>
                      <div className="font-semibold text-white">{sight.distanceMeters} m</div>
                    </div>
                    <div className="bg-white/5 rounded-lg p-2">
                      <div className="text-white/60">Sightline</div>
                      <div className="font-semibold text-white">
                        {activeSeatObj.restricted_view ? "Restricted" : `Clear (${sight.yawDeg}°)`}
                      </div>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                    {canAddInspected && onAddInspectedSeat && (
                      <button
                        type="button"
                        data-testid="pov-add-seat-btn"
                        onClick={() => onAddInspectedSeat(activeSeatObj)}
                        className="flex-1 px-3 py-1.5 rounded-lg bg-[#C85A32] hover:bg-[#B24D28] text-white font-semibold"
                      >
                        Select Seat
                      </button>
                    )}
                    {isInspectedSelected && onRemoveInspectedSeat && (
                      <button
                        type="button"
                        data-testid="pov-remove-seat-btn"
                        onClick={() => onRemoveInspectedSeat(activeSeatObj)}
                        className="flex-1 px-3 py-1.5 rounded-lg bg-red-600/90 hover:bg-red-700 text-white font-semibold"
                      >
                        Remove Seat
                      </button>
                    )}
                    {cameraMode === "seat_pov" ? (
                      <button
                        type="button"
                        data-testid="pov-back-auditorium-btn"
                        onClick={resetCameraToFit}
                        className="px-2.5 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-white font-medium"
                      >
                        Overview
                      </button>
                    ) : (
                      onEnterSeatPov && (
                        <button
                          type="button"
                          data-testid="pov-enter-btn"
                          onClick={onEnterSeatPov}
                          className="px-2.5 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-white font-medium"
                        >
                          3D Seat View
                        </button>
                      )
                    )}
                    {selectedSeatIds.length > 1 && onPrevSelectedSeat && onNextSelectedSeat && (
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          data-testid="pov-prev-seat-btn"
                          onClick={onPrevSelectedSeat}
                          className="px-2 py-1.5 rounded-lg border border-white/20 hover:bg-white/10 text-white"
                          title="Previous selected seat"
                        >
                          ←
                        </button>
                        <button
                          type="button"
                          data-testid="pov-next-seat-btn"
                          onClick={onNextSelectedSeat}
                          className="px-2 py-1.5 rounded-lg border border-white/20 hover:bg-white/10 text-white"
                          title="Next selected seat"
                        >
                          →
                        </button>
                      </div>
                    )}
                  </div>
                </>
              );
            })()}
          </div>
        )}

        {/* Floating Zone Detail Window Over the Venue */}
        {!activeSeatObj && inspectedZoneId && (() => {
          const zone = viewer.zones.find((z) => z.id === inspectedZoneId);
          if (!zone) return null;
          const sec = sectionMap.get(zone.section_id);
          const secInv = sectionInvMap.get(zone.section_id);
          const avail = secInv?.available_capacity ?? zone.capacity;
          return (
            <div
              data-testid="venueview-floating-zone-card"
              className="absolute top-3 right-3 z-30 w-[min(320px,calc(100%-24px))] rounded-2xl bg-[#191817]/95 text-[#FAFAF7] p-4 space-y-3 text-xs shadow-2xl border border-white/15 backdrop-blur-md"
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="text-[11px] uppercase tracking-wider text-sky-300 font-semibold">
                    {sec?.pricing_tier || "Standing / GA"} · {sec?.name || "Zone"}
                  </div>
                  <div className="text-sm font-bold text-white mt-0.5">{zone.name}</div>
                  <div className="text-white/75 mt-0.5">
                    {avail} of {secInv?.total_capacity ?? zone.capacity} spots available
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <span className="font-bold text-sm text-amber-300">
                    {viewer.pricing.is_free_booking
                      ? "Free"
                      : secInv?.price_amount
                      ? `₹${secInv.price_amount}`
                      : "—"}
                  </span>
                  {onClearInspectedZone && (
                    <button
                      type="button"
                      aria-label="Close zone details"
                      onClick={onClearInspectedZone}
                      className="w-6 h-6 rounded-full bg-white/10 hover:bg-white/20 text-white flex items-center justify-center text-xs"
                    >
                      ×
                    </button>
                  )}
                </div>
              </div>

              {onGaQuantityChange && (
                <div className="flex items-center justify-between bg-white/5 rounded-lg px-3 py-2">
                  <span className="text-white/80">Passes</span>
                  <input
                    type="number"
                    min={1}
                    max={Math.min(10, Math.max(1, avail))}
                    value={gaQuantity}
                    onChange={(e) => onGaQuantityChange(Math.max(1, Math.min(10, Number(e.target.value) || 1)))}
                    className="w-16 rounded bg-white/10 border border-white/20 px-2 py-1 text-center text-white font-semibold"
                  />
                </div>
              )}

              {onHoldZone && (
                <button
                  type="button"
                  disabled={avail <= 0 || !viewer.pricing.is_bookable}
                  onClick={() => onHoldZone(zone.section_id, gaQuantity)}
                  className="w-full py-2 rounded-lg bg-[#C85A32] hover:bg-[#B24D28] text-white font-semibold disabled:opacity-40"
                >
                  {viewer.pricing.is_free_booking
                    ? `Reserve ${gaQuantity} Free Pass(es)`
                    : `Hold ${gaQuantity} Zone Pass(es) · ₹${(secInv?.price_amount || 0) * gaQuantity}`}
                </button>
              )}
            </div>
          );
        })()}
      </div>
    </div>
  );
}
