import * as THREE from "three";
import { EventVenueViewerData, VenueSeat } from "@/types";
import { canonicalToThree, computeSeatYawTowardStage, resolveStageTarget } from "./spatial3d";
import {
  applyHdrEnvironment,
  createPbrMaterialFromPolyHaven,
  loadNormalizedGltfModel,
  NormalizedGltfModel,
} from "./assetManager";
import { createStageLedTexture } from "./proceduralTextures";
import { normalizeSeatTier, SeatTierClass } from "./auditorium3d";
import type { PlatformEnvironmentType } from "./environmentResolver";

function addBox(
  scene: THREE.Scene,
  w: number,
  h: number,
  d: number,
  x: number,
  bottomY: number,
  z: number,
  mat: THREE.Material,
  disposables: Array<{ dispose: () => void }>,
  opts?: { rotY?: number; castShadow?: boolean; receiveShadow?: boolean }
): THREE.Mesh {
  const geo = new THREE.BoxGeometry(w, h, d);
  disposables.push(geo);
  const mesh = new THREE.Mesh(geo, mat);
  mesh.position.set(x, bottomY + h / 2, z);
  if (opts?.rotY) mesh.rotation.y = opts.rotY;
  mesh.castShadow = opts?.castShadow ?? false;
  mesh.receiveShadow = opts?.receiveShadow ?? true;
  scene.add(mesh);
  return mesh;
}

/**
 * Cinema-reference & Indoor Theatre GLTF/HDRI builder.
 * Uses cinema_hall_1k.hdr IBL, brown_leather / stone_tiles / brown_planks_04 PBR textures,
 * industrial_wall_lamp sconces, acoustic ceiling clouds, balcony slabs, and GLTF instanced chairs.
 */
export function buildIndoorAuditoriumScene(
  renderer: THREE.WebGLRenderer,
  scene: THREE.Scene,
  viewer: EventVenueViewerData,
  envType: PlatformEnvironmentType,
  visibleSeats: VenueSeat[],
  activeLevelId: string | "all",
  disposables: Array<{ dispose: () => void }>,
  isCancelled: () => boolean,
  onReady?: (seatMeshes: THREE.InstancedMesh[], seats: VenueSeat[], tierMap: Map<string, SeatTierClass>) => void,
  onError?: (message: string) => void
): void {
  const transform = viewer.layout?.transform_json;
  const stageTarget = resolveStageTarget(viewer.spatial_features).target;
  const stagePos = canonicalToThree(stageTarget.x, Math.max(0, stageTarget.y - 0.6), stageTarget.z, transform);

  const boundsW = Math.max(24, Number(viewer.layout?.bounds_json?.width_m ?? 34));
  const boundsD = Math.max(28, Number(viewer.layout?.bounds_json?.depth_m ?? 40));
  const halfW = Math.max(12.5, boundsW * 0.52);
  const maxSeatY = visibleSeats.reduce((maxY, seat) => Math.max(maxY, Number(seat.y_m || 0)), 6);
  const wallHeight = Math.max(11.5, Number(viewer.layout?.bounds_json?.height_m ?? 0), maxSeatY + 5.5);
  const isCinema = envType === "cinema_auditorium";

  scene.background = new THREE.Color(isCinema ? 0x12141b : 0x1b1619);
  scene.fog = new THREE.FogExp2(isCinema ? 0x12141b : 0x1b1619, 0.005);

  const hemi = new THREE.HemisphereLight(0xfef3c7, 0x262024, 0.95);
  scene.add(hemi);
  const keyLight = new THREE.DirectionalLight(0xfff5e4, 1.35);
  keyLight.position.set(8, 12, 10);
  keyLight.castShadow = true;
  keyLight.shadow.mapSize.set(1024, 1024);
  scene.add(keyLight);

  void applyHdrEnvironment(renderer, scene, "/assets/venueview/hdri/cinema_hall_1k.hdr", disposables);

  // PBR Materials
  const floorMat = createPbrMaterialFromPolyHaven("stone_tiles", 10, 12, {
    color: isCinema ? 0x2a2d38 : 0x3b2c31,
    roughness: 0.85,
  });
  const wallMat = createPbrMaterialFromPolyHaven("brown_leather", 6, 3, {
    color: isCinema ? 0x262934 : 0x38282f,
    roughness: 0.82,
  });
  const woodMat = createPbrMaterialFromPolyHaven("brown_planks_04", 4, 2, { roughness: 0.5, metalness: 0.08 });
  const stageLedTex = createStageLedTexture(disposables);
  const screenMat = new THREE.MeshStandardMaterial({
    color: isCinema ? 0xf1f5f9 : 0xffffff,
    map: isCinema ? undefined : stageLedTex || undefined,
    emissive: isCinema ? 0x475569 : 0x4c1d95,
    emissiveMap: isCinema ? undefined : stageLedTex || undefined,
    emissiveIntensity: isCinema ? 0.8 : 0.75,
    roughness: 0.25,
  });
  const trimMat = new THREE.MeshStandardMaterial({
    color: isCinema ? 0x64748b : 0xd4af37,
    roughness: 0.35,
    metalness: 0.65,
  });
  const curtainMat = new THREE.MeshStandardMaterial({ color: 0x881337, roughness: 0.85 });
  const carpetMat = new THREE.MeshStandardMaterial({ color: isCinema ? 0x1e2230 : 0x5c1824, roughness: 0.95 });
  const sconceGlowMat = new THREE.MeshBasicMaterial({ color: 0xfef08a });
  const stepLightMat = new THREE.MeshBasicMaterial({ color: 0xfbbf24 });
  const ceilingMat = new THREE.MeshStandardMaterial({ color: 0x242126, roughness: 0.78 });
  disposables.push(
    floorMat,
    wallMat,
    woodMat,
    screenMat,
    trimMat,
    curtainMat,
    carpetMat,
    sconceGlowMat,
    stepLightMat,
    ceilingMat
  );

  // Continuous Auditorium Floor + Carpet Aisle + Recessed Step Lights
  const floorGeo = new THREE.PlaneGeometry(halfW * 2 + 2, boundsD + 8);
  disposables.push(floorGeo);
  const floor = new THREE.Mesh(floorGeo, floorMat);
  floor.rotation.x = -Math.PI / 2;
  floor.position.set(0, 0, 6);
  floor.receiveShadow = true;
  scene.add(floor);

  addBox(scene, 1.6, 0.025, boundsD * 0.6, 0, 0, 5, carpetMat, disposables);
  addBox(scene, 0.06, 0.03, boundsD * 0.6, -0.84, 0, 5, stepLightMat, disposables);
  addBox(scene, 0.06, 0.03, boundsD * 0.6, 0.84, 0, 5, stepLightMat, disposables);

  // Enclosed Auditorium Walls, Pilasters & Acoustic Ceiling Clouds
  addBox(scene, 0.5, wallHeight, boundsD + 10, -halfW, 0, 6, wallMat, disposables);
  addBox(scene, 0.5, wallHeight, boundsD + 10, halfW, 0, 6, wallMat, disposables);
  addBox(scene, halfW * 2 + 1, wallHeight, 0.5, 0, 0, boundsD * 0.5 + 10, wallMat, disposables);
  addBox(scene, halfW * 2 + 1, wallHeight, 0.5, 0, 0, stagePos.z - 4.2, wallMat, disposables);
  addBox(scene, halfW * 2 + 1, 0.4, boundsD + 10, 0, wallHeight - 0.3, 6, ceilingMat, disposables);

  const cloudStep = Math.max(5.5, boundsD / 5);
  for (let cz = stagePos.z + 6; cz <= boundsD * 0.45; cz += cloudStep) {
    addBox(scene, halfW * 1.7, 0.28, 3.0, 0, wallHeight - 0.9, cz, ceilingMat, disposables);
    addBox(scene, halfW * 1.45, 0.05, 0.14, 0, wallHeight - 0.96, cz + 1.4, sconceGlowMat, disposables);
  }

  for (let z = -2; z <= 18; z += 5.2) {
    addBox(scene, 0.45, 10.8, 0.6, -halfW + 0.4, 0, z, ceilingMat, disposables);
    addBox(scene, 0.45, 10.8, 0.6, halfW - 0.4, 0, z, ceilingMat, disposables);
  }

  const warmL = new THREE.PointLight(0xfde68a, 3.2, 26, 1.3);
  warmL.position.set(-halfW + 2.0, 5.4, 5);
  const warmR = new THREE.PointLight(0xfde68a, 3.2, 26, 1.3);
  warmR.position.set(halfW - 2.0, 5.4, 5);
  scene.add(warmL, warmR);

  // Stage / Screen Wall
  if (isCinema) {
    addBox(scene, 16.0, 7.2, 0.2, stagePos.x, 1.4, stagePos.z - 3.6, screenMat, disposables);
    addBox(scene, 15.8, 0.55, 2.4, stagePos.x, 0, stagePos.z - 2.2, woodMat, disposables);
    const bounce = new THREE.PointLight(0xe0f2fe, 4.0, 30, 1.3);
    bounce.position.set(stagePos.x, 4.5, stagePos.z);
    scene.add(bounce);
  } else {
    addBox(scene, 15.0, 1.15, 6.8, stagePos.x, 0, stagePos.z, woodMat, disposables, { castShadow: true });
    addBox(scene, 15.4, 0.14, 7.1, stagePos.x, 1.15, stagePos.z, trimMat, disposables);
    addBox(scene, 13.8, 6.6, 0.25, stagePos.x, 1.4, stagePos.z - 3.2, screenMat, disposables);
    addBox(scene, 1.6, 8.6, 1.1, stagePos.x - 7.7, 0, stagePos.z + 2.4, ceilingMat, disposables);
    addBox(scene, 1.6, 8.6, 1.1, stagePos.x + 7.7, 0, stagePos.z + 2.4, ceilingMat, disposables);
    addBox(scene, 17.0, 1.4, 1.2, stagePos.x, 8.6, stagePos.z + 2.4, ceilingMat, disposables);
    addBox(scene, 1.7, 7.2, 0.5, stagePos.x - 6.1, 1.3, stagePos.z + 1.8, curtainMat, disposables);
    addBox(scene, 1.7, 7.2, 0.5, stagePos.x + 6.1, 1.3, stagePos.z + 1.8, curtainMat, disposables);
    const stageWash = new THREE.SpotLight(0xffe8c2, 6.0, 36, Math.PI / 3.4, 0.45, 1.0);
    stageWash.position.set(stagePos.x, 9.2, stagePos.z + 5.2);
    stageWash.target.position.set(stagePos.x, 1.2, stagePos.z);
    scene.add(stageWash, stageWash.target);
  }

  // Balcony Slabs & Grounded Stepped Risers
  for (const lvl of viewer.levels.filter((l) => l.level_index > 0)) {
    if (activeLevelId !== "all" && lvl.id !== activeLevelId) continue;
    const lvlSeats = visibleSeats.filter((s) => {
      const sec = viewer.sections.find((sc) => sc.id === s.section_id);
      return sec?.level_id === lvl.id;
    });
    if (lvlSeats.length === 0) continue;
    const xs = lvlSeats.map((s) => canonicalToThree(s.x_m, s.y_m, s.z_m, transform).x);
    const zs = lvlSeats.map((s) => canonicalToThree(s.x_m, s.y_m, s.z_m, transform).z);
    const ys = lvlSeats.map((s) => canonicalToThree(s.x_m, s.y_m, s.z_m, transform).y);
    const minX = Math.min(...xs) - 1.2;
    const maxX = Math.max(...xs) + 1.2;
    const minZ = Math.min(...zs) - 1.0;
    const maxZ = Math.max(...zs) + 1.4;
    const minY = Math.min(...ys);
    addBox(scene, Math.max(4, maxX - minX), 0.28, Math.max(3, maxZ - minZ), (minX + maxX) / 2, minY - 0.28, (minZ + maxZ) / 2, ceilingMat, disposables);
    addBox(scene, Math.max(4, maxX - minX), 0.72, 0.1, (minX + maxX) / 2, minY, minZ, trimMat, disposables);
  }

  const seatsByRow = new Map<string, VenueSeat[]>();
  for (const s of visibleSeats) {
    const key = `${s.section_id}::${s.row_id}`;
    const arr = seatsByRow.get(key) || [];
    arr.push(s);
    seatsByRow.set(key, arr);
  }
  for (const [, rowSeats] of seatsByRow.entries()) {
    const sorted = [...rowSeats].sort((a, b) => a.x_m - b.x_m);
    for (let i = 0; i < sorted.length - 1; i++) {
      const a = canonicalToThree(sorted[i].x_m, sorted[i].y_m, sorted[i].z_m, transform);
      const b = canonicalToThree(sorted[i + 1].x_m, sorted[i + 1].y_m, sorted[i + 1].z_m, transform);
      const segDx = b.x - a.x;
      const segDz = b.z - a.z;
      const segLen = Math.hypot(segDx, segDz);
      if (segLen < 0.05 || segLen > 1.75) continue;
      const topY = (a.y + b.y) * 0.5;
      if (topY <= 0.04) continue;
      addBox(scene, segLen + 0.42, topY, 0.96, (a.x + b.x) / 2, 0, (a.z + b.z) / 2, ceilingMat, disposables, {
        rotY: -Math.atan2(segDz, segDx),
        receiveShadow: true,
      });
    }
  }

  // Async GLTF Wall Sconces + Tiered Seats
  const sectionMap = new Map(viewer.sections.map((s) => [s.id, s]));
  const seatTierMap = new Map<string, SeatTierClass>();
  for (const s of visibleSeats) {
    seatTierMap.set(s.id, normalizeSeatTier(sectionMap.get(s.section_id)?.pricing_tier));
  }

  void (async () => {
    const [vipChair, stdChair, wallLamp] = await Promise.all([
      loadNormalizedGltfModel("/assets/venueview/models/modern_arm_chair_01/modern_arm_chair_01_1k.gltf", 0.88, {
        rotateY: Math.PI,
      }),
      loadNormalizedGltfModel("/assets/venueview/models/SchoolChair_01/SchoolChair_01_1k.gltf", 0.82, {
        rotateY: Math.PI,
      }),
      loadNormalizedGltfModel("/assets/venueview/models/industrial_wall_lamp/industrial_wall_lamp_1k.gltf", 0.55),
    ]);
    if (isCancelled()) return;

    if (wallLamp) {
      const dummy = new THREE.Object3D();
      const lampPositions: Array<[number, number, number, number]> = [];
      for (let z = -2; z <= 18; z += 5.2) {
        lampPositions.push([-halfW + 0.72, 4.8, z, Math.PI / 2]);
        lampPositions.push([halfW - 0.72, 4.8, z, -Math.PI / 2]);
      }
      for (const part of wallLamp.parts) {
        const inst = new THREE.InstancedMesh(part.geometry, part.material, lampPositions.length);
        lampPositions.forEach(([lx, ly, lz, ry], i) => {
          dummy.position.set(lx, ly, lz);
          dummy.rotation.set(0, ry, 0);
          dummy.scale.setScalar(1);
          dummy.updateMatrix();
          inst.setMatrixAt(i, dummy.matrix);
        });
        inst.instanceMatrix.needsUpdate = true;
        scene.add(inst);
        disposables.push(inst);
      }
    }

    const premiumIndices: number[] = [];
    const standardIndices: number[] = [];
    visibleSeats.forEach((seat, idx) => {
      const tier = seatTierMap.get(seat.id) || "standard";
      if (tier === "vip" || tier === "premium") premiumIndices.push(idx);
      else standardIndices.push(idx);
    });

    const allSeatMeshes: THREE.InstancedMesh[] = [];
    const dummy = new THREE.Object3D();
    const buildGroup = (model: NormalizedGltfModel | null, indices: number[], scaleMult: number) => {
      if (!model || indices.length === 0) return;
      for (const part of model.parts) {
        const mat = part.material.clone();
        const inst = new THREE.InstancedMesh(part.geometry, mat, indices.length);
        inst.castShadow = true;
        inst.receiveShadow = true;
        inst.userData = { seatIndices: indices, isTintable: Boolean(part.isTintable) };
        indices.forEach((globalIdx, localIdx) => {
          const seat = visibleSeats[globalIdx];
          const pos = canonicalToThree(seat.x_m, seat.y_m, seat.z_m, transform);
          const yaw = computeSeatYawTowardStage(seat, viewer.spatial_features, transform);
          dummy.position.set(pos.x, pos.y, pos.z);
          dummy.rotation.set(0, THREE.MathUtils.degToRad(yaw), 0);
          dummy.scale.setScalar(scaleMult);
          dummy.updateMatrix();
          inst.setMatrixAt(localIdx, dummy.matrix);
        });
        inst.instanceMatrix.needsUpdate = true;
        inst.computeBoundingBox();
        inst.computeBoundingSphere();
        scene.add(inst);
        disposables.push(inst, mat);
        allSeatMeshes.push(inst);
      }
    };

    buildGroup(vipChair, premiumIndices, 1.05);
    buildGroup(stdChair, standardIndices, 1.0);

    if (visibleSeats.length > 0 && allSeatMeshes.length === 0 && !isCancelled()) {
      onError?.("Unable to load 3D auditorium seating GLTF assets.");
      return;
    }

    if (onReady && !isCancelled()) {
      onReady(allSeatMeshes, visibleSeats, seatTierMap);
    }
  })();
}
