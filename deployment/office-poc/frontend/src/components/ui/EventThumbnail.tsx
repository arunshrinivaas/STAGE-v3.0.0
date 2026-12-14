"use client";

import React, { useEffect, useState } from "react";
import {
  getCategoryFallbackPalette,
  hasEventImageFailed,
  markEventImageFailed,
  validateEventImageUrl,
} from "@/lib/eventMedia";

interface EventThumbnailProps {
  src?: string | null;
  title: string;
  artForm?: string;
  className?: string;
  imgClassName?: string;
}

export function EventThumbnail({
  src,
  title,
  artForm,
  className = "",
  imgClassName = "",
}: EventThumbnailProps) {
  const validation = validateEventImageUrl(src);
  const [failed, setFailed] = useState<boolean>(
    !validation.isValid || (validation.resolvedUrl ? hasEventImageFailed(validation.resolvedUrl) : false)
  );
  const [loaded, setLoaded] = useState<boolean>(false);

  useEffect(() => {
    const v = validateEventImageUrl(src);
    setFailed(!v.isValid || (v.resolvedUrl ? hasEventImageFailed(v.resolvedUrl) : false));
    setLoaded(false);
  }, [src]);

  const palette = getCategoryFallbackPalette(artForm);
  const resolvedUrl = validation.resolvedUrl;
  const showFallback = !validation.isValid || !resolvedUrl || failed;

  if (showFallback) {
    return (
      <div
        data-testid="event-thumbnail-fallback"
        data-fallback-reason={validation.reason || "load_error"}
        className={`w-full h-full bg-gradient-to-br ${palette.gradient} flex flex-col justify-center px-5 py-4 text-[#FAFAF7] select-none ${className}`}
      >
        <div
          className="text-[10px] font-bold uppercase tracking-[0.18em] mb-1"
          style={{ color: palette.accent }}
        >
          {palette.label}
        </div>
        <div className="font-serif text-base sm:text-lg font-semibold leading-snug line-clamp-2 text-white">
          {title}
        </div>
        <div className="text-[11px] text-white/65 mt-1">STAGE Curated Showcase</div>
      </div>
    );
  }

  return (
    <div className={`relative w-full h-full ${className}`}>
      {!loaded && (
        <div
          aria-hidden="true"
          className="absolute inset-0 bg-[#262320] animate-pulse"
        />
      )}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={resolvedUrl}
        alt={title}
        loading="lazy"
        data-testid="event-thumbnail-image"
        onLoad={() => setLoaded(true)}
        onError={() => {
          markEventImageFailed(resolvedUrl);
          setFailed(true);
        }}
        className={`w-full h-full object-cover transition-opacity duration-300 ${
          loaded ? "opacity-100" : "opacity-0"
        } ${imgClassName}`}
      />
    </div>
  );
}
