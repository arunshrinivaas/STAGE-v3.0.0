"use client";

import React, { useEffect, useRef, useState } from "react";
import * as THREE from "three";

interface Panorama360CanvasProps {
  imageUrl: string;
  initialYawDeg?: number;
  label: string;
  onHeadingChange?: (yawDeg: number) => void;
}

export function Panorama360Canvas({
  imageUrl,
  initialYawDeg = 0,
  label,
  onHeadingChange,
}: Panorama360CanvasProps) {
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const canvasHostRef = useRef<HTMLDivElement | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [errorText, setErrorText] = useState<string | null>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);

  const onHeadingRef = useRef(onHeadingChange);
  onHeadingRef.current = onHeadingChange;

  useEffect(() => {
    const host = canvasHostRef.current;
    if (!host) return;

    setStatus("loading");
    setErrorText(null);

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true });
    } catch {
      setStatus("error");
      setErrorText("WebGL is unavailable for 360° panorama rendering.");
      return;
    }

    const width = host.clientWidth || 640;
    const height = host.clientHeight || 400;
    renderer.setSize(width, height);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    host.innerHTML = "";
    host.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(72, width / height, 0.1, 200);
    camera.position.set(0, 0, 0);

    const sphereGeo = new THREE.SphereGeometry(60, 48, 32);
    sphereGeo.scale(-1, 1, 1); // Render inside of sphere
    const sphereMat = new THREE.MeshBasicMaterial({ color: 0xffffff });
    const sphereMesh = new THREE.Mesh(sphereGeo, sphereMat);
    scene.add(sphereMesh);

    let loadedTexture: THREE.Texture | null = null;
    const texLoader = new THREE.TextureLoader();
    texLoader.setCrossOrigin("anonymous");
    texLoader.load(
      imageUrl,
      (tex) => {
        tex.colorSpace = THREE.SRGBColorSpace;
        loadedTexture = tex;
        sphereMat.map = tex;
        sphereMat.needsUpdate = true;
        setStatus("ready");
      },
      undefined,
      () => {
        setStatus("error");
        setErrorText("Unable to load 360° panorama image asset.");
      }
    );

    let lon = initialYawDeg;
    let lat = 0;
    let isDragging = false;
    let startX = 0;
    let startY = 0;
    let startLon = lon;
    let startLat = lat;

    const onPointerDown = (e: PointerEvent) => {
      isDragging = true;
      startX = e.clientX;
      startY = e.clientY;
      startLon = lon;
      startLat = lat;
      renderer.domElement.setPointerCapture(e.pointerId);
    };

    const onPointerMove = (e: PointerEvent) => {
      if (!isDragging) return;
      lon = (startX - e.clientX) * 0.18 + startLon;
      lat = Math.max(-80, Math.min(80, (e.clientY - startY) * 0.16 + startLat));
      onHeadingRef.current?.(((lon % 360) + 360) % 360);
    };

    const onPointerUp = (e: PointerEvent) => {
      isDragging = false;
      try {
        renderer.domElement.releasePointerCapture(e.pointerId);
      } catch {
        // Ignore if not captured
      }
    };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      camera.fov = Math.max(40, Math.min(95, camera.fov + e.deltaY * 0.04));
      camera.updateProjectionMatrix();
    };

    renderer.domElement.addEventListener("pointerdown", onPointerDown);
    renderer.domElement.addEventListener("pointermove", onPointerMove);
    renderer.domElement.addEventListener("pointerup", onPointerUp);
    renderer.domElement.addEventListener("wheel", onWheel, { passive: false });

    const handleResize = () => {
      if (!host) return;
      const w = host.clientWidth || 640;
      const h = host.clientHeight || 400;
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    };
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(handleResize) : null;
    if (ro) ro.observe(host);

    let animId = 0;
    const lookTarget = new THREE.Vector3();
    const animate = () => {
      animId = requestAnimationFrame(animate);
      const phi = THREE.MathUtils.degToRad(90 - lat);
      const theta = THREE.MathUtils.degToRad(lon);
      lookTarget.set(
        50 * Math.sin(phi) * Math.cos(theta),
        50 * Math.cos(phi),
        50 * Math.sin(phi) * Math.sin(theta)
      );
      camera.lookAt(lookTarget);
      renderer.render(scene, camera);
    };
    animId = requestAnimationFrame(animate);

    return () => {
      cancelAnimationFrame(animId);
      ro?.disconnect();
      renderer.domElement.removeEventListener("pointerdown", onPointerDown);
      renderer.domElement.removeEventListener("pointermove", onPointerMove);
      renderer.domElement.removeEventListener("pointerup", onPointerUp);
      renderer.domElement.removeEventListener("wheel", onWheel);
      loadedTexture?.dispose();
      sphereGeo.dispose();
      sphereMat.dispose();
      renderer.dispose();
    };
  }, [imageUrl, initialYawDeg]);

  const toggleFullscreen = async () => {
    const el = wrapperRef.current;
    if (!el) return;
    try {
      if (!document.fullscreenElement) {
        await el.requestFullscreen();
        setIsFullscreen(true);
      } else {
        await document.exitFullscreen();
        setIsFullscreen(false);
      }
    } catch {
      // Fullscreen unsupported in headless/embedded context
    }
  };

  return (
    <div ref={wrapperRef} className="relative rounded-xl overflow-hidden border border-[#E2DDD2] bg-[#131110]">
      <div
        ref={canvasHostRef}
        role="img"
        aria-label={`360-degree panorama for ${label}`}
        className="w-full h-[clamp(340px,52vh,520px)] cursor-grab active:cursor-grabbing"
      />
      <div className="absolute top-3 left-3 flex items-center gap-2">
        <span className="px-2.5 py-1 rounded-full bg-black/70 text-white text-[11px] font-medium backdrop-blur-sm">
          360° Drag-to-Look • Scroll to Zoom
        </span>
      </div>
      <button
        type="button"
        onClick={toggleFullscreen}
        className="absolute top-3 right-3 px-2.5 py-1 rounded-lg bg-black/70 text-white text-[11px] font-medium hover:bg-black/85"
      >
        {isFullscreen ? "Exit Fullscreen" : "Fullscreen"}
      </button>
      {status === "loading" && (
        <div className="absolute inset-0 flex items-center justify-center bg-black/60 text-white text-xs">
          Loading 360° panorama...
        </div>
      )}
      {status === "error" && (
        <div className="absolute inset-0 flex items-center justify-center bg-black/80 text-amber-200 text-xs p-4 text-center">
          {errorText}
        </div>
      )}
    </div>
  );
}

