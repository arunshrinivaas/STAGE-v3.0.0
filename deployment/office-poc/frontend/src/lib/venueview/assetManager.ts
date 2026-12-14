import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { DRACOLoader } from "three/examples/jsm/loaders/DRACOLoader.js";
import { RGBELoader } from "three/examples/jsm/loaders/RGBELoader.js";

export interface NormalizedModelPart {
  geometry: THREE.BufferGeometry;
  material: THREE.Material;
  isTintable?: boolean;
}

export interface NormalizedGltfModel {
  parts: NormalizedModelPart[];
  size: THREE.Vector3;
}

const modelCache = new Map<string, Promise<NormalizedGltfModel | null>>();
const textureCache = new Map<string, THREE.Texture>();

export function createConfiguredGltfLoader(): GLTFLoader {
  const loader = new GLTFLoader();
  const draco = new DRACOLoader();
  draco.setDecoderPath("/draco/");
  loader.setDRACOLoader(draco);
  return loader;
}

export async function applyHdrEnvironment(
  renderer: THREE.WebGLRenderer,
  scene: THREE.Scene,
  hdrUrl: string,
  disposables: Array<{ dispose: () => void }>,
  opts?: { setBackground?: boolean }
): Promise<void> {
  try {
    const rgbe = new RGBELoader();
    const hdrTex = await rgbe.loadAsync(hdrUrl);
    hdrTex.mapping = THREE.EquirectangularReflectionMapping;
    const pmrem = new THREE.PMREMGenerator(renderer);
    pmrem.compileEquirectangularShader();
    const envRT = pmrem.fromEquirectangular(hdrTex);
    scene.environment = envRT.texture;
    if (opts?.setBackground) {
      scene.background = hdrTex;
      scene.backgroundBlurriness = 0.04;
    } else {
      hdrTex.dispose();
    }
    pmrem.dispose();
    disposables.push(envRT);
    if (opts?.setBackground) disposables.push(hdrTex);
  } catch {
    // Graceful fallback if HDRI fails to load in offline/headless environment
  }
}

export function loadCachedTexture(
  url: string,
  repeatX = 1,
  repeatY = 1,
  isSrgb = false
): THREE.Texture {
  const cacheKey = `${url}::${repeatX}x${repeatY}::${isSrgb ? "srgb" : "lin"}`;
  const existing = textureCache.get(cacheKey);
  if (existing) return existing;

  const texLoader = new THREE.TextureLoader();
  const tex = texLoader.load(url);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(repeatX, repeatY);
  if (isSrgb) tex.colorSpace = THREE.SRGBColorSpace;
  textureCache.set(cacheKey, tex);
  return tex;
}

export function createPbrMaterialFromPolyHaven(
  texId:
    | "leafy_grass"
    | "precast_stone_paving"
    | "brown_planks_04"
    | "asphalt_02"
    | "brown_leather"
    | "stone_tiles",
  repeatX: number,
  repeatY: number,
  opts?: { color?: number; roughness?: number; metalness?: number }
): THREE.MeshStandardMaterial {
  const base = `/assets/venueview/textures/${texId}`;
  const map = loadCachedTexture(`${base}/diffuse.jpg`, repeatX, repeatY, true);
  const normalMap = loadCachedTexture(`${base}/nor_gl.jpg`, repeatX, repeatY, false);
  const roughnessMap = loadCachedTexture(`${base}/rough.jpg`, repeatX, repeatY, false);
  return new THREE.MeshStandardMaterial({
    color: opts?.color ?? 0xffffff,
    map,
    normalMap,
    roughnessMap,
    roughness: opts?.roughness ?? 0.9,
    metalness: opts?.metalness ?? 0.04,
  });
}

/**
 * Load a GLTF/GLB asset, normalize its transform so its lowest vertex sits at y=0,
 * center X/Z at 0, and scale uniformly to targetHeightM.
 */
export function loadNormalizedGltfModel(
  url: string,
  targetHeightM: number,
  opts?: { rotateY?: number }
): Promise<NormalizedGltfModel | null> {
  const key = `${url}::${targetHeightM}::${opts?.rotateY ?? 0}`;
  const cached = modelCache.get(key);
  if (cached) return cached;

  const promise = (async () => {
    try {
      const loader = createConfiguredGltfLoader();
      const gltf = await loader.loadAsync(url);
      const root = gltf.scene;
      if (opts?.rotateY) {
        root.rotation.y = opts.rotateY;
      }
      root.updateMatrixWorld(true);

      const rawBox = new THREE.Box3().setFromObject(root);
      const rawSize = new THREE.Vector3();
      const rawCenter = new THREE.Vector3();
      rawBox.getSize(rawSize);
      rawBox.getCenter(rawCenter);
      const scale = rawSize.y > 0.001 ? targetHeightM / rawSize.y : 1;

      const parts: NormalizedModelPart[] = [];
      root.traverse((obj) => {
        if (!(obj instanceof THREE.Mesh) || !obj.geometry) return;
        const geom = obj.geometry.clone();
        geom.applyMatrix4(obj.matrixWorld);
        geom.translate(-rawCenter.x, -rawBox.min.y, -rawCenter.z);
        geom.scale(scale, scale, scale);
        geom.computeBoundingBox();
        geom.computeBoundingSphere();

        const rawMat = Array.isArray(obj.material) ? obj.material[0] : obj.material;
        const mat = rawMat ? rawMat.clone() : new THREE.MeshStandardMaterial({ color: 0x64748b });
        const matName = (mat.name || obj.name || "").toLowerCase();
        const isTintable =
          matName.includes("fabric") ||
          matName.includes("cushion") ||
          matName.includes("seat") ||
          matName.includes("cloth") ||
          matName.includes("upholstery") ||
          parts.length === 0;
        parts.push({ geometry: geom, material: mat, isTintable });
      });

      if (parts.length === 0) return null;
      return {
        parts,
        size: rawSize.multiplyScalar(scale),
      };
    } catch {
      return null;
    }
  })();

  modelCache.set(key, promise);
  return promise;
}
