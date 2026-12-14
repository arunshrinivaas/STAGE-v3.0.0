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

export interface AmphitheatreAsyncHandles {
  seatPartMeshes: THREE.InstancedMesh[];
  seatIndexLookup: VenueSeat[];
  onSeatMeshesReady?: (meshes: THREE.InstancedMesh[], seats: VenueSeat[]) => void;
}

function addGroundedBox(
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

function placeInstancedModel(
  scene: THREE.Scene,
  model: NormalizedGltfModel,
  transforms: Array<{ x: number; y: number; z: number; rotY: number; scale: number }>,
  disposables: Array<{ dispose: () => void }>,
  opts?: { castShadow?: boolean; receiveShadow?: boolean }
): THREE.InstancedMesh[] {
  if (transforms.length === 0) return [];
  const dummy = new THREE.Object3D();
  const created: THREE.InstancedMesh[] = [];

  for (const part of model.parts) {
    const inst = new THREE.InstancedMesh(part.geometry, part.material, transforms.length);
    inst.castShadow = opts?.castShadow ?? true;
    inst.receiveShadow = opts?.receiveShadow ?? true;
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
    created.push(inst);
  }
  return created;
}

/**
 * Build the complete GLTF/HDRI-backed Outdoor Amphitheatre environment.
 * Returns immediately with synchronous terrain/stage/terrace structure while
 * streaming HDRI + CC0 Poly Haven GLTF trees, shrubs, lamps, and seats cleanly.
 */
export function buildOutdoorAmphitheatreScene(
  renderer: THREE.WebGLRenderer,
  scene: THREE.Scene,
  viewer: EventVenueViewerData,
  visibleSeats: VenueSeat[],
  activeLevelId: string | "all",
  activeSectionId: string,
  disposables: Array<{ dispose: () => void }>,
  isCancelled: () => boolean,
  onReady?: (seatMeshes: THREE.InstancedMesh[], seats: VenueSeat[], tierMap: Map<string, SeatTierClass>) => void,
  onError?: (message: string) => void
): void {
  const transform = viewer.layout?.transform_json;
  const stageTarget = resolveStageTarget(viewer.spatial_features).target;
  const stagePos = canonicalToThree(stageTarget.x, Math.max(0, stageTarget.y - 0.6), stageTarget.z, transform);

  // 1. Atmospheric Sky + Directional Sun + IBL Environment
  const sky = new Sky();
  sky.scale.setScalar(450);
  scene.add(sky);
  const skyUniforms = sky.material.uniforms;
  skyUniforms["turbidity"].value = 4.8;
  skyUniforms["rayleigh"].value = 2.1;
  skyUniforms["mieCoefficient"].value = 0.005;
  skyUniforms["mieDirectionalG"].value = 0.82;

  const sunVec = new THREE.Vector3();
  const phi = THREE.MathUtils.degToRad(90 - 16); // 16 deg golden-hour sun elevation
  const theta = THREE.MathUtils.degToRad(142);
  sunVec.setFromSphericalCoords(1, phi, theta);
  skyUniforms["sunPosition"].value.copy(sunVec);
  disposables.push(sky.geometry, sky.material);

  scene.fog = new THREE.FogExp2(0xd9c6b0, 0.0024);

  const sunLight = new THREE.DirectionalLight(0xfff1d6, 2.4);
  sunLight.position.copy(sunVec).multiplyScalar(65);
  sunLight.castShadow = true;
  sunLight.shadow.mapSize.set(2048, 2048);
  sunLight.shadow.camera.near = 5;
  sunLight.shadow.camera.far = 160;
  sunLight.shadow.camera.left = -45;
  sunLight.shadow.camera.right = 45;
  sunLight.shadow.camera.top = 45;
  sunLight.shadow.camera.bottom = -45;
  sunLight.shadow.bias = -0.0005;
  scene.add(sunLight);

  const hemiLight = new THREE.HemisphereLight(0xcbe0f5, 0x3b4a32, 0.85);
  scene.add(hemiLight);

  // Load 1k Golden-Hour HDRI for realistic PBR reflections
  void applyHdrEnvironment(renderer, scene, "/assets/venueview/hdri/bambanani_sunset_1k.hdr", disposables);

  // 2. PBR Terrain, Stone Plaza, Amphitheatre Bowl & Parking/Circulation
  const grassMat = createPbrMaterialFromPolyHaven("leafy_grass", 26, 26, { roughness: 0.94, metalness: 0.02 });
  const stoneMat = createPbrMaterialFromPolyHaven("precast_stone_paving", 10, 10, {
    color: 0xeae2d6,
    roughness: 0.82,
    metalness: 0.05,
  });
  const woodMat = createPbrMaterialFromPolyHaven("brown_planks_04", 4, 2, { roughness: 0.55, metalness: 0.08 });
  const asphaltMat = createPbrMaterialFromPolyHaven("asphalt_02", 8, 8, { roughness: 0.88, metalness: 0.05 });
  const steelMat = new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.3, metalness: 0.8 });
  const darkMetalMat = new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.45, metalness: 0.7 });
  const trimGoldMat = new THREE.MeshStandardMaterial({ color: 0xd97706, roughness: 0.35, metalness: 0.65 });
  const stageLedTex = createStageLedTexture(disposables);
  const ledMat = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    map: stageLedTex || undefined,
    emissive: 0x7e22ce,
    emissiveMap: stageLedTex || undefined,
    emissiveIntensity: 0.9,
  });
  const warmGlowMat = new THREE.MeshBasicMaterial({ color: 0xfef08a });
  const bayLineMat = new THREE.MeshBasicMaterial({ color: 0xf8fafc, transparent: true, opacity: 0.7 });
  disposables.push(
    grassMat,
    stoneMat,
    woodMat,
    asphaltMat,
    steelMat,
    darkMetalMat,
    trimGoldMat,
    ledMat,
    warmGlowMat,
    bayLineMat
  );

  // Continuous natural grass terrain
  const terrainGeo = new THREE.PlaneGeometry(240, 240);
  disposables.push(terrainGeo);
  const terrain = new THREE.Mesh(terrainGeo, grassMat);
  terrain.rotation.x = -Math.PI / 2;
  terrain.position.y = 0;
  terrain.receiveShadow = true;
  scene.add(terrain);

  // Stone amphitheatre plaza & pedestrian entry promenade
  addGroundedBox(scene, 42, 0.08, 44, 0, 0, 10, stoneMat, disposables);
  addGroundedBox(scene, 8, 0.09, 26, 0, 0, 38, stoneMat, disposables); // Entry walkway

  // Parking lot & drop-off road behind amphitheatre
  addGroundedBox(scene, 78, 0.07, 18, 0, 0, 56, asphaltMat, disposables);
  for (let px = -30; px <= 30; px += 4) {
    addGroundedBox(scene, 0.14, 0.08, 4.8, px, 0, 52, bayLineMat, disposables);
    addGroundedBox(scene, 0.14, 0.08, 4.8, px, 0, 60, bayLineMat, disposables);
  }
  // Entry ticket gate pillars & canopy
  addGroundedBox(scene, 0.8, 3.6, 0.8, -4.4, 0, 34, stoneMat, disposables, { castShadow: true });
  addGroundedBox(scene, 0.8, 3.6, 0.8, 4.4, 0, 34, stoneMat, disposables, { castShadow: true });
  addGroundedBox(scene, 10.4, 0.45, 2.6, 0, 3.6, 34, darkMetalMat, disposables, { castShadow: true });

  // 3. Detailed Amphitheatre Performance Stage
  addGroundedBox(scene, 16.4, 1.25, 7.6, stagePos.x, 0, stagePos.z, stoneMat, disposables, { castShadow: true });
  addGroundedBox(scene, 15.8, 0.12, 7.2, stagePos.x, 1.25, stagePos.z, woodMat, disposables, { castShadow: true });
  addGroundedBox(scene, 16.6, 0.08, 0.14, stagePos.x, 1.32, stagePos.z + 3.62, warmGlowMat, disposables);

  // Stage access stairs on left & right wings
  for (const side of [-1, 1]) {
    for (let st = 0; st < 4; st++) {
      addGroundedBox(
        scene,
        1.8,
        0.3,
        0.55,
        side * 9.1,
        st * 0.3,
        stagePos.z + 2.4 - st * 0.5,
        stoneMat,
        disposables,
        { castShadow: true }
      );
    }
  }

  // Structural truss columns, roof canopy, LED backdrop, IMAG screens & speaker arrays
  const trussCoords = [
    [-7.6, -2.8],
    [7.6, -2.8],
    [-7.6, 2.8],
    [7.6, 2.8],
  ];
  for (const [tx, tz] of trussCoords) {
    addGroundedBox(scene, 0.48, 7.4, 0.48, stagePos.x + tx, 1.25, stagePos.z + tz, darkMetalMat, disposables, {
      castShadow: true,
    });
  }
  addGroundedBox(scene, 16.8, 0.45, 7.8, stagePos.x, 8.65, stagePos.z, darkMetalMat, disposables, {
    rotX: -0.07,
    castShadow: true,
  });
  addGroundedBox(scene, 10.2, 4.9, 0.25, stagePos.x, 2.2, stagePos.z - 3.1, ledMat, disposables);
  addGroundedBox(scene, 3.4, 3.8, 0.22, stagePos.x - 9.4, 2.5, stagePos.z + 1.2, ledMat, disposables);
  addGroundedBox(scene, 3.4, 3.8, 0.22, stagePos.x + 9.4, 2.5, stagePos.z + 1.2, ledMat, disposables);
  addGroundedBox(scene, 0.85, 2.5, 0.65, stagePos.x - 6.4, 5.2, stagePos.z + 2.0, darkMetalMat, disposables);
  addGroundedBox(scene, 0.85, 2.5, 0.65, stagePos.x + 6.4, 5.2, stagePos.z + 2.0, darkMetalMat, disposables);
  for (let mx = -4.5; mx <= 4.5; mx += 3.0) {
    addGroundedBox(scene, 0.65, 0.34, 0.45, stagePos.x + mx, 1.37, stagePos.z + 3.0, darkMetalMat, disposables);
  }

  const stageSpot = new THREE.SpotLight(0xfde68a, 5.5, 38, Math.PI / 3, 0.45, 1.0);
  stageSpot.position.set(stagePos.x, 8.2, stagePos.z + 2.6);
  stageSpot.target.position.set(stagePos.x, 1.3, stagePos.z);
  scene.add(stageSpot, stageSpot.target);

  // 4. Grounded Curved / Stepped Amphitheatre Seating Terraces & Handrails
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
      addGroundedBox(scene, segLen + 0.44, topY, 1.02, (a.x + b.x) / 2, 0, (a.z + b.z) / 2, stoneMat, disposables, {
        rotY: -Math.atan2(segDz, segDx),
        castShadow: true,
        receiveShadow: true,
      });
    }
  }

  // Center aisle handrails & stair step-lights
  addGroundedBox(scene, 0.07, 0.88, 18, -1.05, 0.08, 10, steelMat, disposables);
  addGroundedBox(scene, 0.07, 0.88, 18, 1.05, 0.08, 10, steelMat, disposables);

  // Retaining perimeter terrace rings
  for (let t = 0; t < 3; t++) {
    const radius = 17 + t * 4.5;
    const arcGeo = new THREE.RingGeometry(radius, radius + 2.0, 48, 1, Math.PI * 0.12, Math.PI * 0.76);
    disposables.push(arcGeo);
    const arc = new THREE.Mesh(arcGeo, stoneMat);
    arc.rotation.x = -Math.PI / 2;
    arc.position.set(stagePos.x, 0.12 + t * 0.65, stagePos.z + 2);
    arc.receiveShadow = true;
    scene.add(arc);
  }

  // 5. Async Streaming of Real Poly Haven CC0 GLTF Landscaping, Lamps & Tiered Seats
  const sectionMap = new Map(viewer.sections.map((s) => [s.id, s]));
  const seatTierMap = new Map<string, SeatTierClass>();
  for (const seat of visibleSeats) {
    const sec = sectionMap.get(seat.section_id);
    seatTierMap.set(seat.id, normalizeSeatTier(sec?.pricing_tier));
  }

  void (async () => {
    const [vipChair, stdChair, jacaranda, smallTree, shrubA, shrubB, lamp] = await Promise.all([
      loadNormalizedGltfModel("/assets/venueview/models/modern_arm_chair_01/modern_arm_chair_01_1k.gltf", 0.88, {
        rotateY: Math.PI,
      }),
      loadNormalizedGltfModel("/assets/venueview/models/SchoolChair_01/SchoolChair_01_1k.gltf", 0.82, {
        rotateY: Math.PI,
      }),
      loadNormalizedGltfModel("/assets/venueview/models/jacaranda_tree/jacaranda_tree_1k.gltf", 6.8),
      loadNormalizedGltfModel("/assets/venueview/models/tree_small_02/tree_small_02_1k.gltf", 4.6),
      loadNormalizedGltfModel("/assets/venueview/models/shrub_01/shrub_01_1k.gltf", 1.15),
      loadNormalizedGltfModel("/assets/venueview/models/shrub_02/shrub_02_1k.gltf", 1.05),
      loadNormalizedGltfModel("/assets/venueview/models/street_lamp_01/street_lamp_01_1k.gltf", 3.8),
    ]);

    if (isCancelled()) return;

    // Place botanical GLTF trees around amphitheatre & parking perimeter
    if (jacaranda) {
      placeInstancedModel(
        scene,
        jacaranda,
        [
          { x: -24, y: 0, z: -10, rotY: 0.4, scale: 1.05 },
          { x: -28, y: 0, z: 4, rotY: 1.8, scale: 1.18 },
          { x: -25, y: 0, z: 18, rotY: 2.9, scale: 0.95 },
          { x: 24, y: 0, z: -10, rotY: 1.2, scale: 1.1 },
          { x: 28, y: 0, z: 5, rotY: 3.4, scale: 1.0 },
          { x: 25, y: 0, z: 20, rotY: 0.7, scale: 1.15 },
          { x: -16, y: 0, z: 38, rotY: 2.1, scale: 1.05 },
          { x: 16, y: 0, z: 38, rotY: 4.1, scale: 1.1 },
        ],
        disposables
      );
    }
    if (smallTree) {
      placeInstancedModel(
        scene,
        smallTree,
        [
          { x: -21, y: 0, z: -18, rotY: 0.9, scale: 1.0 },
          { x: 21, y: 0, z: -18, rotY: 2.2, scale: 1.05 },
          { x: -32, y: 0, z: 28, rotY: 1.5, scale: 1.15 },
          { x: 32, y: 0, z: 28, rotY: 3.8, scale: 1.1 },
          { x: -28, y: 0, z: 44, rotY: 0.3, scale: 1.0 },
          { x: 28, y: 0, z: 44, rotY: 2.7, scale: 1.05 },
        ],
        disposables
      );
    }
    if (shrubA) {
      placeInstancedModel(
        scene,
        shrubA,
        [
          { x: -13.5, y: 0.08, z: -2, rotY: 0.2, scale: 1.0 },
          { x: 13.5, y: 0.08, z: -2, rotY: 1.5, scale: 1.1 },
          { x: -15.5, y: 0.08, z: 14, rotY: 2.4, scale: 1.05 },
          { x: 15.5, y: 0.08, z: 14, rotY: 0.8, scale: 0.95 },
          { x: -6.2, y: 0.08, z: 32, rotY: 1.9, scale: 1.15 },
          { x: 6.2, y: 0.08, z: 32, rotY: 3.1, scale: 1.1 },
        ],
        disposables
      );
    }
    if (shrubB) {
      placeInstancedModel(
        scene,
        shrubB,
        [
          { x: -14.5, y: 0.08, z: 6, rotY: 1.1, scale: 1.0 },
          { x: 14.5, y: 0.08, z: 6, rotY: 2.7, scale: 1.05 },
          { x: -6.2, y: 0.08, z: 28, rotY: 0.5, scale: 1.0 },
          { x: 6.2, y: 0.08, z: 28, rotY: 2.1, scale: 1.0 },
        ],
        disposables
      );
    }
    if (lamp) {
      placeInstancedModel(
        scene,
        lamp,
        [
          { x: -13.2, y: 0.08, z: 2, rotY: Math.PI / 2, scale: 1.0 },
          { x: 13.2, y: 0.08, z: 2, rotY: -Math.PI / 2, scale: 1.0 },
          { x: -13.2, y: 0.08, z: 18, rotY: Math.PI / 2, scale: 1.0 },
          { x: 13.2, y: 0.08, z: 18, rotY: -Math.PI / 2, scale: 1.0 },
          { x: -4.8, y: 0.08, z: 39, rotY: Math.PI / 2, scale: 1.0 },
          { x: 4.8, y: 0.08, z: 39, rotY: -Math.PI / 2, scale: 1.0 },
        ],
        disposables
      );
    }

    // Place GLTF Instanced Seats (VIP/Premium -> modern_arm_chair_01, Standard/Economy -> SchoolChair_01)
    const premiumIndices: number[] = [];
    const standardIndices: number[] = [];
    visibleSeats.forEach((seat, idx) => {
      const tier = seatTierMap.get(seat.id) || "standard";
      if (tier === "vip" || tier === "premium") {
        premiumIndices.push(idx);
      } else {
        standardIndices.push(idx);
      }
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
        inst.userData = {
          seatIndices: indices,
          isTintable: Boolean(part.isTintable),
        };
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
      onError?.("Unable to load 3D amphitheatre seating GLTF assets.");
      return;
    }

    if (onReady && !isCancelled()) {
      onReady(allSeatMeshes, visibleSeats, seatTierMap);
    }
  })();

  // Keep unused parameter refs clean
  void activeLevelId;
  void activeSectionId;
}
