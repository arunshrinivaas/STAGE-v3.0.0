export interface ImageUrlValidation {
  isValid: boolean;
  resolvedUrl: string | null;
  reason: string | null;
}

const PLACEHOLDER_HOSTS = new Set([
  "example.com",
  "www.example.com",
  "example.org",
  "example.net",
  "placeholder.com",
  "via.placeholder.com",
]);

const failedImageUrls = new Set<string>();

export function markEventImageFailed(url: string): void {
  if (url) failedImageUrls.add(url);
}

export function hasEventImageFailed(url: string): boolean {
  return failedImageUrls.has(url);
}

export function clearFailedEventImagesForTest(): void {
  failedImageUrls.clear();
}

/**
 * Validate an event thumbnail URL before rendering.
 * Rejects empty strings, unsafe schemes, known placeholder hosts, and previously failed URLs.
 */
export function validateEventImageUrl(rawUrl?: string | null): ImageUrlValidation {
  const trimmed = (rawUrl || "").trim();
  if (!trimmed) {
    return { isValid: false, resolvedUrl: null, reason: "missing_url" };
  }

  if (trimmed.startsWith("/") && !trimmed.startsWith("//")) {
    if (failedImageUrls.has(trimmed)) {
      return { isValid: false, resolvedUrl: null, reason: "previously_failed" };
    }
    return { isValid: true, resolvedUrl: trimmed, reason: null };
  }

  try {
    const parsed = new URL(trimmed);
    const protocolOk = parsed.protocol === "https:" || parsed.protocol === "http:";
    if (!protocolOk) {
      return { isValid: false, resolvedUrl: null, reason: "unsupported_protocol" };
    }
    if (PLACEHOLDER_HOSTS.has(parsed.hostname.toLowerCase())) {
      return { isValid: false, resolvedUrl: null, reason: "placeholder_host" };
    }
    const normalized = parsed.toString();
    if (failedImageUrls.has(normalized)) {
      return { isValid: false, resolvedUrl: null, reason: "previously_failed" };
    }
    return { isValid: true, resolvedUrl: normalized, reason: null };
  } catch {
    return { isValid: false, resolvedUrl: null, reason: "malformed_url" };
  }
}

export function getCategoryFallbackPalette(artForm?: string): {
  gradient: string;
  accent: string;
  label: string;
} {
  const key = (artForm || "").toLowerCase();
  if (key.includes("dance") || key.includes("kathak")) {
    return {
      gradient: "from-[#2c1917] via-[#4f241b] to-[#191817]",
      accent: "#E07A5F",
      label: artForm || "Dance",
    };
  }
  if (key.includes("theatre") || key.includes("drama")) {
    return {
      gradient: "from-[#21151b] via-[#511a2b] to-[#171517]",
      accent: "#FB7185",
      label: artForm || "Theatre",
    };
  }
  if (key.includes("spoken") || key.includes("poetry")) {
    return {
      gradient: "from-[#241b13] via-[#593315] to-[#191817]",
      accent: "#FBBF24",
      label: artForm || "Spoken Word",
    };
  }
  return {
    gradient: "from-[#1d1916] via-[#472919] to-[#141312]",
    accent: "#F59E0B",
    label: artForm || "Live Performance",
  };
}
