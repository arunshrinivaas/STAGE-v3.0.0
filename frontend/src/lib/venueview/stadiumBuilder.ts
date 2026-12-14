import * as THREE from "three";
import { Sky } from "three/examples/jsm/objects/Sky.js";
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
  opts?: { rotY?: number; rotX?: number; castShadow?: boolean; receiveShadow?: boolean }
): THREE.Mesh {
  const geo = new THREE.BoxGeometry(w, h, d);
  disposables.push(geo);
  const mesh = new THREE.Mesh(geo, mat);
  mesh.position.set(x, bottomY + h / 2, z);
  if (opts?.rotY) mesh.rotation.y = opts.rotY;
  if (opts?.rotX) mesh.rotation.x = opts.rotX;
  mesh.castShadow = opts?.castShadow ?? false;
  mesh.receiveShadow = opts?.receiveShadow ?? true;
  scene.add(mesh);
  return mesh;
}

function placeInstanced(
  scene: THREE.Scene,
  model: NormalizedGltfModel,
  transforms: Array<{ x: number; y: number; z: number; rotY: number; scale: number }>,
  disposables: Array<{ dispose: () => void }>
): void {
  if (transforms.length === 0) return;
  const dummy = new THREE.Object3D();
  for (const part of model.parts) {
    const inst = new THREE.InstancedMesh(part.geometry, part.material, transforms.length);
    inst.castShadow = true;
    inst.receiveShadow = true;
    transforms.forEach((t, i) => {
      dummy.position.set(t.x, t.y, t.z);
      dummy.rotation.set(0, t.rotY, 0);
      dummy.scale.setScalar(t.scale);
      dummy.updateMatrix();
      inst.setMatrixAt(i, dummy.matrix);
    });
    inst.instanceMatrix.needsUpdate = true;
    inst.computeBoundingBox();
    inst.computeBoundingSphere();
    scene.add(inst);
    disposables.push(inst);
  }
}

/**
 * Large-scale GLTF/HDRI Outdoor Stadium & Outdoor Concert Ground builder.
 * Supports 2,000-5,000+ seats via InstancedMesh + multi-tier concentric bowl + floodlight pylons + parking.
 */
export function buildOutdoorStadiumScene(
  renderer: THREE.WebGLRenderer,
  scene: THREE.Scene,
  viewer: EventVenueViewerData,
  envType: PlatformEnvironmentType,
  visibleSeats: VenueSeat[],
  disposables: Array<{ dispose: () => void }>,
  isCancelled: () => boolean,
  onReady?: (seatMeshes: THREE.InstancedMesh[], seats: VenueSeat[], tierMap: Map<string, SeatTierClass>) => void,
  onError?: (message: string) => void
): void {
  const transform = viewer.layout?.transform_json;
  const stageTarget = resolveStageTarget(viewer.spatial_features).target;
  const stagePos = canonicalToThree(stageTarget.x, Math.max(0, stageTarget.y - 0.6), stageTarget.z, transform);

  const boundsW = Math.max(60, Number(viewer.layout?.bounds_json?.width_m ?? 110));
  const boundsD = Math.max(70, Number(viewer.layout?.bounds_json?.depth_m ?? 120));
  const scaleFactor = Math.max(1.0, Math.min(2.2, Math.max(boundsW, boundsD) / 70));

  // 1. Atmospheric Sky + Golden-Hour Sun + HDRI IBL
  const sky = new Sky();
  sky.scale.setScalar(650);
  scene.add(sky);
  const skyU = sky.material.uniforms;
  skyU["turbidity"].value = envType === "outdoor_concert_ground" ? 6.0 : 3.8;
  skyU["rayleigh"].value = envType === "outdoor_concert_ground" ? 2.6 : 1.6;
  skyU["mieCoefficient"].value = 0.005;
  skyU["mieDirectionalG"].value = 0.82;
  const sunVec = new THREE.Vector3().setFromSphericalCoords(
    1,
    THREE.MathUtils.degToRad(90 - (envType === "outdoor_concert_ground" ? 12 : 24)),
    THREE.MathUtils.degToRad(138)
  );
  skyU["sunPosition"].value.copy(sunVec);
  disposables.push(sky.geometry, sky.material);

  scene.fog = new THREE.FogExp2(envType === "outdoor_concert_ground" ? 0xc8b8a8 : 0xdbeafe, 0.0014);

  const sunLight = new THREE.DirectionalLight(0xfff4e0, 2.3);
  sunLight.position.copy(sunVec).multiplyScalar(110);
  sunLight.castShadow = true;
  sunLight.shadow.mapSize.set(2048, 2048);
  sunLight.shadow.camera.near = 10;
  sunLight.shadow.camera.far = 260;
  const shBound = 85 * scaleFactor;
  sunLight.shadow.camera.left = -shBound;
  sunLight.shadow.camera.right = shBound;
  sunLight.shadow.camera.top = shBound;
  sunLight.shadow.camera.bottom = -shBound;
  sunLight.shadow.bias = -0.0005;
  scene.add(sunLight);

  scene.add(new THREE.HemisphereLight(0xdbeafe, 0x334730, 0.9));
  void applyHdrEnvironment(renderer, scene, "/assets/venueview/hdri/bambanani_sunset_1k.hdr", disposables);

  // 2. PBR Terrain, Turf Pitch, Concrete Concourse & Parking
  const grassMat = createPbrMaterialFromPolyHaven("leafy_grass", 42, 42, { roughness: 0.94, metalness: 0.02 });
  const stoneMat = createPbrMaterialFromPolyHaven("precast_stone_paving", 18, 18, {
    color: 0xd6d3cd,
    roughness: 0.82,
    metalness: 0.05,
  });
  const woodMat = createPbrMaterialFromPolyHaven("brown_planks_04", 5, 2, { roughness: 0.55, metalness: 0.08 });
  const asphaltMat = createPbrMaterialFromPolyHaven("asphalt_02", 14, 14, { roughness: 0.88, metalness: 0.05 });
  const bowlConcreteMat = new THREE.MeshStandardMaterial({ color: 0x475569, roughness: 0.8, metalness: 0.1 });
  const trussMat = new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.35, metalness: 0.78 });
  const steelMat = new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.28, metalness: 0.82 });
  const stageLedTex = createStageLedTexture(disposables);
  const ledMat = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    map: stageLedTex || undefined,
    emissive: 0x7e22ce,
    emissiveMap: stageLedTex || undefined,
    emissiveIntensity: 0.95,
  });
  const lineMat = new THREE.MeshBasicMaterial({ color: 0xf8fafc, transparent: true, opacity: 0.75 });
  const floodGlowMat = new THREE.MeshBasicMaterial({ color: 0xfef9c3 });
  disposables.push(
    grassMat,
    stoneMat,
    woodMat,
    asphaltMat,
    bowlConcreteMat,
    trussMat,
    steelMat,
    ledMat,
    lineMat,
    floodGlowMat
  );

  const terrainGeo = new THREE.PlaneGeometry(420, 420);
  disposables.push(terrainGeo);
  const terrain = new THREE.Mesh(terrainGeo, grassMat);
  terrain.rotation.x = -Math.PI / 2;
  terrain.position.y = 0;
  terrain.receiveShadow = true;
  scene.add(terrain);

  // Outer Stadium Concourse & Asphalt Parking Apron
  const bowlOuterW = boundsW * 1.15;
  const bowlOuterD = boundsD * 1.15;
  addBox(scene, bowlOuterW + 24, 0.06, bowlOuterD + 24, 0, 0, 0, stoneMat, disposables);
  addBox(scene, bowlOuterW + 30, 0.05, 22, 0, 0, bowlOuterD * 0.5 + 28, asphaltMat, disposables);
  for (let px = -44; px <= 44; px += 4) {
    addBox(scene, 0.16, 0.07, 4.8, px, 0, bowlOuterD * 0.5 + 23, lineMat, disposables);
    addBox(scene, 0.16, 0.07, 4.8, px, 0, bowlOuterD * 0.5 + 33, lineMat, disposables);
  }

  // Central Pitch / Performance Field
  addBox(scene, boundsW * 0.52, 0.08, boundsD * 0.52, 0, 0.02, 0, grassMat, disposables);

  // 3. Large-Scale Concert / Stadium Stage + Truss Roof + Line Arrays + LED Wall
  const stageW = Math.min(28, boundsW * 0.26);
  const stageD = 10;
  addBox(scene, stageW, 1.6, stageD, stagePos.x, 0, stagePos.z, bowlConcreteMat, disposables, { castShadow: true });
  addBox(scene, stageW - 0.6, 0.14, stageD - 0.6, stagePos.x, 1.6, stagePos.z, woodMat, disposables);
  addBox(scene, 0.65, 10.5, 0.65, stagePos.x - stageW * 0.46, 1.6, stagePos.z - 4, trussMat, disposables);
  addBox(scene, 0.65, 10.5, 0.65, stagePos.x + stageW * 0.46, 1.6, stagePos.z - 4, trussMat, disposables);
  addBox(scene, 0.65, 10.5, 0.65, stagePos.x - stageW * 0.46, 1.6, stagePos.z + 4, trussMat, disposables);
  addBox(scene, 0.65, 10.5, 0.65, stagePos.x + stageW * 0.46, 1.6, stagePos.z + 4, trussMat, disposables);
  addBox(scene, stageW + 1.2, 0.6, stageD + 1.0, stagePos.x, 12.1, stagePos.z, trussMat, disposables);
  addBox(scene, stageW * 0.68, 6.2, 0.3, stagePos.x, 3.0, stagePos.z - 4.2, ledMat, disposables);
  addBox(scene, 4.5, 5.2, 0.28, stagePos.x - stageW * 0.58, 3.2, stagePos.z + 1.2, ledMat, disposables);
  addBox(scene, 4.5, 5.2, 0.28, stagePos.x + stageW * 0.58, 3.2, stagePos.z + 1.2, ledMat, disposables);
  addBox(scene, 1.1, 3.2, 0.8, stagePos.x - stageW * 0.4, 7.2, stagePos.z + 3.0, trussMat, disposables);
  addBox(scene, 1.1, 3.2, 0.8, stagePos.x + stageW * 0.4, 7.2, stagePos.z + 3.0, trussMat, disposables);

  // 4 Corner Stadium Floodlight Pylons
  const pylonX = bowlOuterW * 0.48;
  const pylonZ = bowlOuterD * 0.48;
  for (const [px, pz] of [
    [-pylonX, -pylonZ],
    [pylonX, -pylonZ],
    [-pylonX, pylonZ],
    [pylonX, pylonZ],
  ]) {
    addBox(scene, 1.1, 28, 1.1, px, 0, pz, trussMat, disposables, { castShadow: true });
    addBox(scene, 4.2, 1.8, 0.6, px, 28, pz, floodGlowMat, disposables);
  }

  // FOH Control Booth for outdoor concert ground
  if (envType === "outdoor_concert_ground") {
    addBox(scene, 6.0, 3.2, 4.2, 0, 0.08, Math.min(26, boundsD * 0.24), trussMat, disposables, { castShadow: true });
  }

  // 4. Surrounding Multi-Tier Stadium Bowl Risers (grounded from y=0 to seat y_m)
  const seatsByRow = new Map<string, VenueSeat[]>();
  for (const s of visibleSeats) {
    const key = `${s.section_id}::${s.row_id}`;
    const arr = seatsByRow.get(key) || [];
    arr.push(s);
    seatsByRow.set(key, arr);
  }
  for (const [, rowSeats] of seatsByRow.entries()) {
    if (rowSeats.length < 2) continue;
    // Build a single continuous stepped riser slab per row span to keep draw calls low for 5,000 seats
    const pts = rowSeats.map((s) => canonicalToThree(s.x_m, s.y_m, s.z_m, transform));
    const avgY = pts.reduce((acc, p) => acc + p.y, 0) / pts.length;
    if (avgY <= 0.05) continue;
    const first = pts[0];
    const last = pts[pts.length - 1];
    const dx = last.x - first.x;
    const dz = last.z - first.z;
    const span = Math.hypot(dx, dz);
    if (span < 0.2) continue;
    addBox(
      scene,
      span + 0.9,
      avgY,
      1.05,
      (first.x + last.x) / 2,
      0,
      (first.z + last.z) / 2,
      bowlConcreteMat,
      disposables,
      { rotY: -Math.atan2(dz, dx), receiveShadow: true }
    );
  }

  // Interactive Standing / GA Zones with safety barriers
  for (const zone of viewer.zones) {
    const pos = canonicalToThree(
      Number(zone.position_json?.x ?? 0),
      Number(zone.position_json?.y ?? 0),
      Number(zone.position_json?.z ?? 8),
      transform
    );
    const w = Math.max(4, Number(zone.dimensions_json?.width_m ?? 16));
    const d = Math.max(3, Number(zone.dimensions_json?.depth_m ?? 8));
    const padGeo = new THREE.BoxGeometry(w, 0.1, d);
    const padMat = new THREE.MeshStandardMaterial({
      color: 0x0ea5e9,
      roughness: 0.7,
      transparent: true,
      opacity: 0.35,
    });
    disposables.push(padGeo, padMat);
    const pad = new THREE.Mesh(padGeo, padMat);
    pad.position.set(pos.x, pos.y + 0.08, pos.z);
    pad.userData = { zoneId: zone.id, sectionId: zone.section_id };
    scene.add(pad);
    addBox(scene, w, 1.0, 0.1, pos.x, pos.y + 0.08, pos.z - d / 2, steelMat, disposables);
  }

  // 5. Async GLTF Landscaping + 2,000-5,000 Instanced Seats
  const sectionMap = new Map(viewer.sections.map((s) => [s.id, s]));
  const seatTierMap = new Map<string, SeatTierClass>();
  for (const s of visibleSeats) {
    seatTierMap.set(s.id, normalizeSeatTier(sectionMap.get(s.section_id)?.pricing_tier));
  }

  void (async () => {
    const [vipChair, stdChair, jacaranda, smallTree, lamp] = await Promise.all([
      loadNormalizedGltfModel("/assets/venueview/models/modern_arm_chair_01/modern_arm_chair_01_1k.gltf", 0.88, {
        rotateY: Math.PI,
      }),
      loadNormalizedGltfModel("/assets/venueview/models/SchoolChair_01/SchoolChair_01_1k.gltf", 0.82, {
        rotateY: Math.PI,
      }),
      loadNormalizedGltfModel("/assets/venueview/models/jacaranda_tree/jacaranda_tree_1k.gltf", 7.8),
      loadNormalizedGltfModel("/assets/venueview/models/tree_small_02/tree_small_02_1k.gltf", 5.2),
      loadNormalizedGltfModel("/assets/venueview/models/street_lamp_01/street_lamp_01_1k.gltf", 4.2),
    ]);
    if (isCancelled()) return;

    const ringR = Math.max(bowlOuterW, bowlOuterD) * 0.56;
    if (jacaranda) {
      const treePts = Array.from({ length: 12 }, (_, i) => {
        const ang = (i / 12) * Math.PI * 2;
        return {
          x: Math.cos(ang) * ringR,
          y: 0,
          z: Math.sin(ang) * ringR,
          rotY: ang * 1.7,
          scale: 1.0 + (i % 3) * 0.15,
        };
      });
      placeInstanced(scene, jacaranda, treePts, disposables);
    }
    if (smallTree) {
      const treePts = Array.from({ length: 10 }, (_, i) => {
        const ang = ((i + 0.5) / 10) * Math.PI * 2;
        return {
          x: Math.cos(ang) * (ringR + 8),
          y: 0,
          z: Math.sin(ang) * (ringR + 8),
          rotY: ang * 2.1,
          scale: 0.95 + (i % 2) * 0.15,
        };
      });
      placeInstanced(scene, smallTree, treePts, disposables);
    }
    if (lamp) {
      placeInstanced(
        scene,
        lamp,
        [
          { x: -16, y: 0.06, z: bowlOuterD * 0.5 + 10, rotY: Math.PI / 2, scale: 1.0 },
          { x: 16, y: 0.06, z: bowlOuterD * 0.5 + 10, rotY: -Math.PI / 2, scale: 1.0 },
          { x: -32, y: 0.06, z: bowlOuterD * 0.5 + 10, rotY: Math.PI / 2, scale: 1.0 },
          { x: 32, y: 0.06, z: bowlOuterD * 0.5 + 10, rotY: -Math.PI / 2, scale: 1.0 },
        ],
        disposables
      );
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
        inst.castShadow = visibleSeats.length <= 1500; // Optimize shadow pass for 5,000-seat stadiums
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

    buildGroup(vipChair, premiumIndices, 1.04);
    buildGroup(stdChair, standardIndices, 1.0);

    if (visibleSeats.length > 0 && allSeatMeshes.length === 0 && !isCancelled()) {
      onError?.("Unable to load 3D stadium seating GLTF assets.");
      return;
    }

    if (onReady && !isCancelled()) {
      onReady(allSeatMeshes, visibleSeats, seatTierMap);
    }
  })();
}
