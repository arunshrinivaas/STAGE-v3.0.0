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
  buildAuditoriumArchitecture,
  createTheatreSeatFrameGeometry,
  createTheatreSeatUpholsteryGeometry,
} from "@/lib/venueview/auditorium3d";

interface VenueView3DViewerProps {
  viewer: EventVenueViewerData;
  selectedSeatIds: string[];
  inspectedSeatId: string | null;
  cameraMode: "orbit" | "seat_pov";
  activeSectionId: string;
  activeLevelId: string | "all";
  onSeatClick: (seat: VenueSeat, inv?: EventSeatInventoryItem) => void;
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
  available: 0x0f766e,
  selected_by_user: 0xd9532f,
  held: 0xd97706,
  booked: 0x475569,
  unavailable: 0x9ca3af,
  restricted: 0xea580c,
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
  onExitPov,
  onAddInspectedSeat,
  onRemoveInspectedSeat,
  onInspectSeatView,
  onPrevSelectedSeat,
  onNextSelectedSeat,
  onReviewSelectedSeats,
  onFallbackTo2D,
}: VenueView3DViewerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const instancedSeatsRef = useRef<THREE.InstancedMesh | null>(null);
  const instancedFramesRef = useRef<THREE.InstancedMesh | null>(null);
  const visibleSeatsRef = useRef<VenueSeat[]>([]);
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
  const [hoveredInfo, setHoveredInfo] = useState<{
    seat: VenueSeat;
    status: SeatDisplayStatus;
    x: number;
    y: number;
  } | null>(null);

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

  const resetCameraToFit = useCallback(() => {
    const w = Number(viewer.layout?.bounds_json?.width_m ?? 40);
    const d = Number(viewer.layout?.bounds_json?.depth_m ?? 50);
    const dist = Math.max(w, d) * 0.68;
    animateCameraTo(
      new THREE.Vector3(dist * 0.28, dist * 0.52, dist * 0.92),
      new THREE.Vector3(0, 0.8, 0)
    );
    onExitPov();
  }, [animateCameraTo, onExitPov, viewer.layout]);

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

    setSightlineInfo(null);
    ctrl.maxPolarAngle = Math.PI / 2 - 0.02;
    ctrl.minDistance = 2.0;
    ctrl.enablePan = true;
    cam.fov = 48;
    cam.updateProjectionMatrix();
    const w = Number(viewer.layout?.bounds_json?.width_m ?? 40);
    const d = Number(viewer.layout?.bounds_json?.depth_m ?? 50);
    const dist = Math.max(w, d) * 0.68;
    animateCameraTo(
      new THREE.Vector3(dist * 0.28, dist * 0.52, dist * 0.92),
      new THREE.Vector3(0, 0.8, 0),
      550
    );
    ctrl.update();
  }, [cameraMode, inspectedSeatId, animateCameraTo, viewer.layout, viewer.seats, viewer.spatial_features]);

  // Build Three.js scene & two-tone instanced theatre chairs
  useEffect(() => {
    const container = containerRef.current;
    if (!container || !viewer.layout) return;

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
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    const isOutdoor = Boolean(viewer.venue_meta?.is_outdoor);
    renderer.setClearColor(isOutdoor ? 0xdbeafe : 0x131110);
    container.innerHTML = "";
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.fog = new THREE.FogExp2(isOutdoor ? 0xdbeafe : 0x131110, isOutdoor ? 0.004 : 0.0065);

    const camera = new THREE.PerspectiveCamera(48, width / height, 0.1, 600);
    const boundsW = Number(viewer.layout.bounds_json?.width_m ?? 40);
    const boundsD = Number(viewer.layout.bounds_json?.depth_m ?? 50);
    const initDist = Math.max(boundsW, boundsD) * 0.68;
    camera.position.set(initDist * 0.28, initDist * 0.52, initDist * 0.92);
    cameraRef.current = camera;

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.maxPolarAngle = Math.PI / 2 - 0.02;
    controls.minDistance = 2.0;
    controls.maxDistance = Math.max(boundsW, boundsD) * 2.2;
    controls.target.set(0, 0.8, 0);
    controls.update();
    controlsRef.current = controls;

    // Theatrical / Natural Lighting
    const hemi = new THREE.HemisphereLight(isOutdoor ? 0xffffff : 0xfff5e6, isOutdoor ? 0x3b4d36 : 0x1e1b18, 0.72);
    scene.add(hemi);

    const keyLight = new THREE.DirectionalLight(0xfffaf0, 1.15);
    keyLight.position.set(16, 28, 20);
    keyLight.castShadow = true;
    keyLight.shadow.mapSize.set(1024, 1024);
    keyLight.shadow.camera.near = 2;
    keyLight.shadow.camera.far = 120;
    const dShadow = Math.max(boundsW, boundsD) * 0.6;
    keyLight.shadow.camera.left = -dShadow;
    keyLight.shadow.camera.right = dShadow;
    keyLight.shadow.camera.top = dShadow;
    keyLight.shadow.camera.bottom = -dShadow;
    scene.add(keyLight);

    const fillLight = new THREE.DirectionalLight(0xc7d2fe, 0.42);
    fillLight.position.set(-18, 16, -14);
    scene.add(fillLight);

    const disposables: Array<{ dispose: () => void }> = [];
    const transform = viewer.layout.transform_json;

    // 1. Optional GLB/GLTF model
    const glbAsset = (viewer.assets || []).find(
      (a) => a.format?.toLowerCase() === "glb" || a.format?.toLowerCase() === "gltf"
    );
    const assetCheck = validateGlbAssetUri(glbAsset);
    let gltfGroup: THREE.Object3D | null = null;

    if (assetCheck.isLoadable && assetCheck.resolvedUrl) {
      setAssetStatus("loading");
      setAssetMessage(`Loading 3D venue model (${glbAsset?.format.toUpperCase()})...`);
      const loader = new GLTFLoader();
      loader.load(
        assetCheck.resolvedUrl,
        (gltf) => {
          gltfGroup = gltf.scene;
          scene.add(gltf.scene);
          setAssetStatus("loaded_glb");
          setAssetMessage(`Loaded GLB/GLTF venue model (${glbAsset?.asset_version || "1.0.0"}).`);
        },
        undefined,
        () => {
          setAssetStatus("error");
          setAssetMessage("GLB/GLTF asset failed to load; showing architectural 3D twin.");
        }
      );
    } else {
      setAssetStatus("procedural");
      setAssetMessage(
        isOutdoor
          ? "3D Outdoor Venue Twin built from published layout."
          : "3D Architectural Auditorium Twin built from published layout."
      );
    }

    // 2. Architectural Auditorium Geometry
    buildAuditoriumArchitecture(scene, viewer, activeLevelId, activeSectionId, disposables);

    // 3. Two-Tone Instanced Theatre Chairs (metallic frame + upholstered cushion/backrest)
    const visibleSections = viewer.sections.filter(
      (s) => activeLevelId === "all" || !s.level_id || s.level_id === activeLevelId
    );
    const visibleSectionIds = new Set(visibleSections.map((s) => s.id));
    const visibleSeats = viewer.seats.filter((s) => visibleSectionIds.has(s.section_id));
    visibleSeatsRef.current = visibleSeats;

    if (visibleSeats.length > 0) {
      const frameGeo = createTheatreSeatFrameGeometry();
      const frameMat = new THREE.MeshStandardMaterial({
        color: 0x26262a,
        roughness: 0.45,
        metalness: 0.55,
      });
      const frameInst = new THREE.InstancedMesh(frameGeo, frameMat, visibleSeats.length);
      frameInst.castShadow = true;
      frameInst.receiveShadow = true;

      const padGeo = createTheatreSeatUpholsteryGeometry();
      const padMat = new THREE.MeshStandardMaterial({
        color: 0xffffff,
        roughness: 0.86,
        metalness: 0.04,
      });
      const padInst = new THREE.InstancedMesh(padGeo, padMat, visibleSeats.length);
      padInst.castShadow = true;
      padInst.receiveShadow = true;

      const dummy = new THREE.Object3D();
      const tmpColor = new THREE.Color();
      visibleSeats.forEach((seat, idx) => {
        const pos = canonicalToThree(seat.x_m, seat.y_m, seat.z_m, transform);
        const yaw = computeSeatYawTowardStage(seat, viewer.spatial_features, transform);
        const isSel = selectedSeatIdsRef.current.includes(seat.id);
        const isInsp = inspectedSeatIdRef.current === seat.id;
        dummy.position.set(pos.x, pos.y + (isSel || isInsp ? 0.06 : 0), pos.z);
        dummy.rotation.set(0, THREE.MathUtils.degToRad(yaw), 0);
        dummy.scale.setScalar(isSel || isInsp ? 1.1 : 1.0);
        dummy.updateMatrix();
        frameInst.setMatrixAt(idx, dummy.matrix);
        padInst.setMatrixAt(idx, dummy.matrix);

        const inv = seatInvMapRef.current.get(seat.id);
        if (isSel) {
          tmpColor.setHex(SEAT_COLORS.selected_by_user);
        } else if (isInsp) {
          tmpColor.setHex(INSPECTING_HIGHLIGHT_COLOR);
        } else {
          const status: SeatDisplayStatus = inv?.display_status || "unavailable";
          tmpColor.setHex(SEAT_COLORS[status]);
        }
        padInst.setColorAt(idx, tmpColor);
      });
      frameInst.instanceMatrix.needsUpdate = true;
      padInst.instanceMatrix.needsUpdate = true;
      if (padInst.instanceColor) padInst.instanceColor.needsUpdate = true;
      frameInst.computeBoundingBox();
      frameInst.computeBoundingSphere();
      padInst.computeBoundingBox();
      padInst.computeBoundingSphere();

      scene.add(frameInst, padInst);
      instancedFramesRef.current = frameInst;
      instancedSeatsRef.current = padInst;
      disposables.push(frameGeo, frameMat, padGeo, padMat);
    } else {
      instancedFramesRef.current = null;
      instancedSeatsRef.current = null;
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

    const pickSeatAt = (clientX: number, clientY: number): VenueSeat | null => {
      const targets: THREE.Object3D[] = [];
      if (instancedSeatsRef.current) targets.push(instancedSeatsRef.current);
      if (instancedFramesRef.current) targets.push(instancedFramesRef.current);
      if (targets.length === 0) return null;
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(targets, false);
      if (hits.length > 0 && typeof hits[0].instanceId === "number") {
        return visibleSeatsRef.current[hits[0].instanceId] ?? null;
      }
      return null;
    };

    const handlePointerUp = (e: PointerEvent) => {
      if (Math.hypot(e.clientX - downX, e.clientY - downY) > 6) return;
      const seat = pickSeatAt(e.clientX, e.clientY);
      if (seat) {
        onSeatClickRef.current(seat, seatInvMapRef.current.get(seat.id));
      }
    };

    const handlePointerMove = (e: PointerEvent) => {
      const seat = pickSeatAt(e.clientX, e.clientY);
      if (!seat) {
        setHoveredInfo(null);
        renderer.domElement.style.cursor = "grab";
        return;
      }
      const rect = renderer.domElement.getBoundingClientRect();
      const inv = seatInvMapRef.current.get(seat.id);
      const status: SeatDisplayStatus = selectedSeatIdsRef.current.includes(seat.id)
        ? "selected_by_user"
        : inv?.display_status || "unavailable";
      renderer.domElement.style.cursor =
        status === "available" || status === "selected_by_user" ? "pointer" : "not-allowed";
      setHoveredInfo({
        seat,
        status,
        x: e.clientX - rect.left,
        y: e.clientY - rect.top,
      });
    };

    const handlePointerLeave = () => setHoveredInfo(null);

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
      renderer.render(scene, camera);
    };
    animId = requestAnimationFrame(animate);

    return () => {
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
    const padInst = instancedSeatsRef.current;
    const frameInst = instancedFramesRef.current;
    const seats = visibleSeatsRef.current;
    if (!padInst || !frameInst || seats.length === 0 || !viewer.layout) return;

    const transform = viewer.layout.transform_json;
    const dummy = new THREE.Object3D();
    const tmpColor = new THREE.Color();

    seats.forEach((seat, idx) => {
      const pos = canonicalToThree(seat.x_m, seat.y_m, seat.z_m, transform);
      const yaw = computeSeatYawTowardStage(seat, viewer.spatial_features, transform);
      const isSel = selectedSeatIds.includes(seat.id);
      const isInsp = inspectedSeatId === seat.id;
      dummy.position.set(pos.x, pos.y + (isSel || isInsp ? 0.06 : 0), pos.z);
      dummy.rotation.set(0, THREE.MathUtils.degToRad(yaw), 0);
      dummy.scale.setScalar(isSel || isInsp ? 1.1 : 1.0);
      dummy.updateMatrix();
      frameInst.setMatrixAt(idx, dummy.matrix);
      padInst.setMatrixAt(idx, dummy.matrix);

      const inv = seatInvMap.get(seat.id);
      if (isSel) {
        tmpColor.setHex(SEAT_COLORS.selected_by_user);
      } else if (isInsp) {
        tmpColor.setHex(INSPECTING_HIGHLIGHT_COLOR);
      } else {
        const status: SeatDisplayStatus = inv?.display_status || "unavailable";
        tmpColor.setHex(SEAT_COLORS[status]);
      }
      padInst.setColorAt(idx, tmpColor);
    });
    frameInst.instanceMatrix.needsUpdate = true;
    padInst.instanceMatrix.needsUpdate = true;
    if (padInst.instanceColor) padInst.instanceColor.needsUpdate = true;
    frameInst.computeBoundingBox();
    frameInst.computeBoundingSphere();
    padInst.computeBoundingBox();
    padInst.computeBoundingSphere();
  }, [selectedSeatIds, inspectedSeatId, seatInvMap, viewer.layout, viewer.spatial_features]);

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
    <div className="space-y-2.5">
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

      {/* Missing geometry notice if layout has no seats */}
      {viewer.seats.length === 0 && viewer.zones.length === 0 && (
        <div className="px-3 py-2 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-900">
          This layout has no seat or zone coordinates configured yet.
        </div>
      )}

      {/* WebGL Canvas Container */}
      <div className="relative">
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
          className="w-full h-[clamp(360px,54vh,520px)] border border-[#E2DDD2] rounded-xl overflow-hidden bg-[#131110]"
        />
        {hoveredInfo && (
          <div
            className="pointer-events-none absolute z-10 px-2.5 py-1.5 rounded-lg bg-[#191817]/90 text-white text-[11px] shadow-lg border border-white/15"
            style={{ left: Math.min(hoveredInfo.x + 12, 420), top: Math.max(8, hoveredInfo.y - 36) }}
          >
            <div className="font-semibold">
              {sectionNameMap.get(hoveredInfo.seat.section_id) || "Section"} •{" "}
              {rowLabelMap.get(hoveredInfo.seat.row_id)
                ? `Row ${rowLabelMap.get(hoveredInfo.seat.row_id)}`
                : "Row Unassigned"}{" "}
              • {hoveredInfo.seat.seat_code}
            </div>
            <div className="text-white/75 capitalize">{hoveredInfo.status.replace(/_/g, " ")}</div>
          </div>
        )}
      </div>

      {/* Seat-Level POV Inspection Card (Stage A & B) */}
      {cameraMode === "seat_pov" && activeSeatObj && sightlineInfo && (
        <div
          data-testid="venueview-pov-inspection-card"
          className="rounded-xl bg-[#191817] text-[#FAFAF7] p-3.5 space-y-3 text-xs border border-[#332E2A]"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="text-sm font-bold text-white" data-testid="pov-seat-heading">
                Seat {activeSeatObj.seat_code} | {activeSectionName}
              </div>
              <div className="text-white/75 mt-0.5">
                {activeRowLabel ? `Row ${activeRowLabel}` : "Row"} · Seat {activeSeatObj.seat_label} ·{" "}
                {viewer.pricing.is_free_booking
                  ? "Free RSVP"
                  : activeSeatInv?.price_amount
                  ? `₹${activeSeatInv.price_amount}`
                  : "Unpriced"}
              </div>
            </div>
            <span className="px-2 py-0.5 rounded-full bg-white/10 text-amber-200 text-[11px]">
              3D Seat-Level POV
            </span>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
            <div className="bg-white/5 rounded-lg p-2">
              <div className="text-white/60">Stage Distance</div>
              <div className="font-semibold text-white">{sightlineInfo.distanceMeters} m</div>
            </div>
            <div className="bg-white/5 rounded-lg p-2">
              <div className="text-white/60">Viewing Angle</div>
              <div className="font-semibold text-white">
                {sightlineInfo.yawDeg}° / {sightlineInfo.pitchDeg}°
              </div>
            </div>
            <div className="bg-white/5 rounded-lg p-2">
              <div className="text-white/60">Stage Visibility</div>
              <div className="font-semibold text-white">
                {activeSeatObj.restricted_view ? "Partially Obstructed" : "Clear Sightline"}
              </div>
            </div>
            <div className="bg-white/5 rounded-lg p-2">
              <div className="text-white/60">Seat Photography</div>
              <div className="font-semibold text-white">
                {activeMedia?.kind !== "none" ? "Available" : "Unavailable (3D POV)"}
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            {canAddInspected && onAddInspectedSeat && (
              <button
                type="button"
                data-testid="pov-add-seat-btn"
                onClick={() => onAddInspectedSeat(activeSeatObj)}
                className="px-3.5 py-1.5 rounded-lg bg-[#C85A32] hover:bg-[#B24D28] text-white font-semibold"
              >
                Add This Seat
              </button>
            )}
            {isInspectedSelected && onRemoveInspectedSeat && (
              <button
                type="button"
                data-testid="pov-remove-seat-btn"
                onClick={() => onRemoveInspectedSeat(activeSeatObj)}
                className="px-3.5 py-1.5 rounded-lg bg-red-600/90 hover:bg-red-700 text-white font-semibold"
              >
                Remove Seat
              </button>
            )}
            <button
              type="button"
              data-testid="pov-back-auditorium-btn"
              onClick={resetCameraToFit}
              className="px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-white font-medium"
            >
              Return to Auditorium
            </button>
            {selectedSeatIds.length > 1 && onPrevSelectedSeat && (
              <button
                type="button"
                data-testid="pov-prev-seat-btn"
                onClick={onPrevSelectedSeat}
                className="px-3 py-1.5 rounded-lg border border-white/20 hover:bg-white/10 text-white"
              >
                Previous Selected Seat
              </button>
            )}
            {selectedSeatIds.length > 1 && onNextSelectedSeat && (
              <button
                type="button"
                data-testid="pov-next-seat-btn"
                onClick={onNextSelectedSeat}
                className="px-3 py-1.5 rounded-lg border border-white/20 hover:bg-white/10 text-white"
              >
                Next Selected Seat
              </button>
            )}
            {selectedSeatIds.length >= 1 && onReviewSelectedSeats && (
              <button
                type="button"
                data-testid="pov-review-seats-btn"
                onClick={onReviewSelectedSeats}
                className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-semibold ml-auto"
              >
                Review Selected Seats ({selectedSeatIds.length})
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
