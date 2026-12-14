import * as THREE from "three";
import type { VenueEnvironmentType } from "./venueEnvironment";

function makeCanvas(w: number, h: number): [HTMLCanvasElement, CanvasRenderingContext2D] | null {
  if (typeof document === "undefined") return null;
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  return [canvas, ctx];
}

export function createGrassTexture(disposables: Array<{ dispose: () => void }>): THREE.CanvasTexture | null {
  const res = makeCanvas(256, 256);
  if (!res) return null;
  const [canvas, ctx] = res;
  ctx.fillStyle = "#2d5a34";
  ctx.fillRect(0, 0, 256, 256);
  for (let i = 0; i < 3200; i++) {
    const x = (i * 73) % 256;
    const y = (i * 137) % 256;
    const shade = i % 3 === 0 ? "#386e40" : i % 3 === 1 ? "#244a2a" : "#447c49";
    ctx.fillStyle = shade;
    ctx.fillRect(x, y, 2, 4);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(18, 18);
  tex.colorSpace = THREE.SRGBColorSpace;
  disposables.push(tex);
  return tex;
}

export function createStonePaverTexture(disposables: Array<{ dispose: () => void }>): THREE.CanvasTexture | null {
  const res = makeCanvas(256, 256);
  if (!res) return null;
  const [canvas, ctx] = res;
  ctx.fillStyle = "#8a8175";
  ctx.fillRect(0, 0, 256, 256);
  ctx.strokeStyle = "#696157";
  ctx.lineWidth = 2;
  for (let y = 0; y < 256; y += 32) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(256, y);
    ctx.stroke();
    const offset = (y / 32) % 2 === 0 ? 0 : 32;
    for (let x = offset; x < 256; x += 64) {
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x, y + 32);
      ctx.stroke();
    }
  }
  for (let i = 0; i < 900; i++) {
    ctx.fillStyle = i % 2 === 0 ? "rgba(255,255,255,0.04)" : "rgba(0,0,0,0.05)";
    ctx.fillRect((i * 59) % 256, (i * 101) % 256, 3, 3);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(8, 8);
  tex.colorSpace = THREE.SRGBColorSpace;
  disposables.push(tex);
  return tex;
}

export function createStageWoodTexture(disposables: Array<{ dispose: () => void }>): THREE.CanvasTexture | null {
  const res = makeCanvas(256, 256);
  if (!res) return null;
  const [canvas, ctx] = res;
  ctx.fillStyle = "#5a3a24";
  ctx.fillRect(0, 0, 256, 256);
  for (let y = 0; y < 256; y += 16) {
    ctx.fillStyle = y % 32 === 0 ? "#634129" : "#51331f";
    ctx.fillRect(0, y, 256, 15);
    ctx.fillStyle = "#3a2213";
    ctx.fillRect(0, y + 15, 256, 1);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(4, 2);
  tex.colorSpace = THREE.SRGBColorSpace;
  disposables.push(tex);
  return tex;
}

export function createStageLedTexture(disposables: Array<{ dispose: () => void }>): THREE.CanvasTexture | null {
  const res = makeCanvas(512, 256);
  if (!res) return null;
  const [canvas, ctx] = res;
  const grad = ctx.createLinearGradient(0, 0, 512, 256);
  grad.addColorStop(0, "#1e1b4b");
  grad.addColorStop(0.45, "#7e22ce");
  grad.addColorStop(0.75, "#db2777");
  grad.addColorStop(1, "#f97316");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 512, 256);

  // Subtle glowing stage wave
  ctx.strokeStyle = "rgba(255,255,255,0.28)";
  ctx.lineWidth = 4;
  ctx.beginPath();
  ctx.moveTo(0, 195);
  ctx.bezierCurveTo(160, 110, 340, 220, 512, 95);
  ctx.stroke();

  ctx.fillStyle = "#ffffff";
  ctx.font = "bold 46px sans-serif";
  ctx.textAlign = "center";
  ctx.fillText("STAGE", 256, 128);
  ctx.fillStyle = "rgba(255,255,255,0.82)";
  ctx.font = "600 16px sans-serif";
  ctx.fillText("LIVE PERFORMANCE", 256, 160);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  disposables.push(tex);
  return tex;
}

export function addAtmosphericSkyDome(
  scene: THREE.Scene,
  envType: VenueEnvironmentType,
  disposables: Array<{ dispose: () => void }>
): void {
  const topColor =
    envType === "outdoor_stadium"
      ? new THREE.Color(0x2563eb)
      : envType === "open_air_amphitheatre"
      ? new THREE.Color(0x1d4ed8)
      : new THREE.Color(0x0f172a);
  const horizonColor =
    envType === "outdoor_stadium"
      ? new THREE.Color(0xdbeafe)
      : envType === "open_air_amphitheatre"
      ? new THREE.Color(0xfde68a)
      : new THREE.Color(0x334155);

  const skyGeo = new THREE.SphereGeometry(240, 24, 16);
  const skyMat = new THREE.ShaderMaterial({
    side: THREE.BackSide,
    depthWrite: false,
    uniforms: {
      topColor: { value: topColor },
      horizonColor: { value: horizonColor },
    },
    vertexShader: `
      varying vec3 vWorldPos;
      void main() {
        vec4 wp = modelMatrix * vec4(position, 1.0);
        vWorldPos = wp.xyz;
        gl_Position = projectionMatrix * viewMatrix * wp;
      }
    `,
    fragmentShader: `
      uniform vec3 topColor;
      uniform vec3 horizonColor;
      varying vec3 vWorldPos;
      void main() {
        float h = normalize(vWorldPos).y;
        float t = clamp(pow(max(h, 0.0), 0.65), 0.0, 1.0);
        gl_FragColor = vec4(mix(horizonColor, topColor, t), 1.0);
      }
    `,
  });
  disposables.push(skyGeo, skyMat);
  const dome = new THREE.Mesh(skyGeo, skyMat);
  scene.add(dome);
}
