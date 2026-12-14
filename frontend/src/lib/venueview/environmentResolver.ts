import { EventVenueViewerData } from "@/types";

export type PlatformEnvironmentType =
  | "outdoor_amphitheatre"
  | "outdoor_concert_ground"
  | "outdoor_stadium"
  | "open_air_performance_ground"
  | "indoor_theatre"
  | "cinema_auditorium"
  | "indoor_concert_hall"
  | "community_space";

export interface EnvironmentProfile {
  envType: PlatformEnvironmentType;
  label: string;
  isOutdoor: boolean;
  rendererPipeline: "amphitheatre" | "stadium" | "indoor_cinema";
  hdrUrl: string;
  defaultCameraOffset: [number, number, number];
  defaultTarget: [number, number, number];
  maxOrbitDistance: number;
}

/**
 * Centralized platform-wide environment resolver.
 * Classifies strictly from authoritative venue_meta, levels, sections, zones, and seats
 * (never from event titles).
 */
export function resolvePlatformEnvironment(
  viewer: Pick<EventVenueViewerData, "venue_meta" | "levels" | "sections" | "zones" | "seats">
): PlatformEnvironmentType {
  const rawType = (viewer.venue_meta?.venue_type || "").trim().toLowerCase();
  const isOutdoor = Boolean(viewer.venue_meta?.is_outdoor);
  const levelCount = viewer.levels?.length || 0;
  const seatCount = viewer.seats?.length || 0;
  const zoneCount = viewer.zones?.length || 0;

  if (rawType.includes("cinema") || rawType.includes("movie") || rawType.includes("screening")) {
    return "cinema_auditorium";
  }
  if (rawType.includes("stadium") || rawType.includes("arena")) {
    return isOutdoor || !rawType.includes("indoor") ? "outdoor_stadium" : "indoor_concert_hall";
  }
  if (rawType.includes("amphitheatre") || rawType.includes("amphitheater")) {
    return "outdoor_amphitheatre";
  }
  if (rawType.includes("concert_ground") || rawType.includes("festival")) {
    return "outdoor_concert_ground";
  }
  if (
    rawType.includes("performance_ground") ||
    rawType.includes("open-air") ||
    rawType.includes("open air") ||
    rawType.includes("park") ||
    rawType.includes("lawn")
  ) {
    return "open_air_performance_ground";
  }
  if (rawType.includes("concert_hall") || rawType.includes("symphony")) {
    return "indoor_concert_hall";
  }
  if (
    rawType.includes("community") ||
    rawType.includes("hall") ||
    rawType.includes("studio") ||
    rawType.includes("blackbox") ||
    rawType.includes("club")
  ) {
    return isOutdoor ? "open_air_performance_ground" : "community_space";
  }
  if (rawType.includes("theatre") || rawType.includes("theater") || rawType.includes("auditorium")) {
    return "indoor_theatre";
  }

  if (isOutdoor) {
    if (seatCount >= 1200 || levelCount >= 2) return "outdoor_stadium";
    if (zoneCount > 0 && seatCount >= 300) return "outdoor_concert_ground";
    if (seatCount > 0) return "outdoor_amphitheatre";
    return "open_air_performance_ground";
  }

  if (seatCount >= 500) return "indoor_concert_hall";
  if (levelCount >= 2 || seatCount >= 100) return "indoor_theatre";
  if (seatCount > 0 && zoneCount === 0) return "cinema_auditorium";
  return "community_space";
}

export function getEnvironmentProfile(
  envType: PlatformEnvironmentType,
  seatCount = 0
): EnvironmentProfile {
  const isLargeScale = seatCount >= 1000;
  switch (envType) {
    case "outdoor_stadium":
      return {
        envType,
        label: "Outdoor Stadium",
        isOutdoor: true,
        rendererPipeline: "stadium",
        hdrUrl: "/assets/venueview/hdri/bambanani_sunset_1k.hdr",
        defaultCameraOffset: isLargeScale ? [42, 34, 62] : [22, 18, 34],
        defaultTarget: [0, 2.5, 0],
        maxOrbitDistance: isLargeScale ? 160 : 90,
      };
    case "outdoor_concert_ground":
      return {
        envType,
        label: "Outdoor Concert Ground",
        isOutdoor: true,
        rendererPipeline: "stadium",
        hdrUrl: "/assets/venueview/hdri/bambanani_sunset_1k.hdr",
        defaultCameraOffset: isLargeScale ? [36, 26, 56] : [18, 14, 30],
        defaultTarget: [0, 2.0, 2],
        maxOrbitDistance: isLargeScale ? 145 : 85,
      };
    case "open_air_performance_ground":
      return {
        envType,
        label: "Open-Air Performance Ground",
        isOutdoor: true,
        rendererPipeline: "amphitheatre",
        hdrUrl: "/assets/venueview/hdri/bambanani_sunset_1k.hdr",
        defaultCameraOffset: isLargeScale ? [30, 22, 48] : [14, 11, 24],
        defaultTarget: [0, 1.8, -2],
        maxOrbitDistance: isLargeScale ? 130 : 75,
      };
    case "outdoor_amphitheatre":
      return {
        envType,
        label: "Outdoor Amphitheatre",
        isOutdoor: true,
        rendererPipeline: "amphitheatre",
        hdrUrl: "/assets/venueview/hdri/bambanani_sunset_1k.hdr",
        defaultCameraOffset: isLargeScale ? [32, 24, 50] : [14, 10.5, 22],
        defaultTarget: [0, 1.6, -2.5],
        maxOrbitDistance: isLargeScale ? 135 : 75,
      };
    case "cinema_auditorium":
      return {
        envType,
        label: "Cinema Auditorium",
        isOutdoor: false,
        rendererPipeline: "indoor_cinema",
        hdrUrl: "/assets/venueview/hdri/cinema_hall_1k.hdr",
        defaultCameraOffset: [8.5, 6.2, 16.5],
        defaultTarget: [0, 2.4, -5],
        maxOrbitDistance: 28,
      };
    case "indoor_concert_hall":
      return {
        envType,
        label: "Indoor Concert Hall",
        isOutdoor: false,
        rendererPipeline: "indoor_cinema",
        hdrUrl: "/assets/venueview/hdri/cinema_hall_1k.hdr",
        defaultCameraOffset: [12, 9.5, 21],
        defaultTarget: [0, 2.0, -3],
        maxOrbitDistance: 36,
      };
    case "community_space":
      return {
        envType,
        label: "Community Performance Space",
        isOutdoor: false,
        rendererPipeline: "indoor_cinema",
        hdrUrl: "/assets/venueview/hdri/cinema_hall_1k.hdr",
        defaultCameraOffset: [7.5, 5.5, 14],
        defaultTarget: [0, 1.4, -2.5],
        maxOrbitDistance: 24,
      };
    case "indoor_theatre":
    default:
      return {
        envType: "indoor_theatre",
        label: "Indoor Theatre / Auditorium",
        isOutdoor: false,
        rendererPipeline: "indoor_cinema",
        hdrUrl: "/assets/venueview/hdri/cinema_hall_1k.hdr",
        defaultCameraOffset: [9.5, 8.5, 19.5],
        defaultTarget: [0, 1.8, -2.5],
        maxOrbitDistance: 32,
      };
  }
}
