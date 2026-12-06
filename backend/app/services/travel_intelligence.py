"""Live Travel Intelligence Service — Zero-Cost OSRM Default + Provider Abstraction (Task 25.6 / 25.6.2).

Computes provider-backed road distance, travel duration, and timezone-aware
arrival/departure recommendations without fabricating routes or falling back
to straight-line Haversine estimates.
"""
from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Dict, Optional, Protocol

import httpx

from app.config import settings

logger = logging.getLogger("stage.travel_intelligence")

DEFAULT_OSRM_BASE_URL = "https://router.project-osrm.org"
GOOGLE_ROUTES_ENDPOINT = "https://routes.googleapis.com/directions/v2:computeRoutes"
GOOGLE_ROUTES_FIELD_MASK = "routes.distanceMeters,routes.duration,routes.staticDuration"

_MODE_TO_GOOGLE = {
    "driving": "DRIVE",
    "walking": "WALK",
    "transit": "TRANSIT",
}

_MODE_TO_OSRM_PROFILE = {
    "driving": "driving",
    "walking": "foot",
}


def _is_valid_lat_lng(lat: Optional[float], lng: Optional[float]) -> bool:
    if lat is None or lng is None:
        return False
    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(lat_f) and math.isfinite(lng_f)):
        return False
    return -90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0


def _parse_google_duration_seconds(raw: Optional[str]) -> Optional[int]:
    if not raw or not isinstance(raw, str):
        return None
    val = raw.strip().rstrip("s")
    try:
        secs = float(val)
        return max(0, int(math.ceil(secs)))
    except ValueError:
        return None


def _build_waypoint(
    *,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    address: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    if lat is not None and lng is not None:
        return {"location": {"latLng": {"latitude": float(lat), "longitude": float(lng)}}}
    if address and str(address).strip():
        return {"address": str(address).strip()}
    return None


@dataclass
class TravelCalculationResult:
    origin_label: Optional[str]
    destination_label: Optional[str]
    road_distance_km: Optional[Decimal]
    travel_duration_min: Optional[int]
    traffic_duration_min: Optional[int]
    recommended_arrival_iso: str
    recommended_departure_iso: Optional[str]
    travel_provider: Optional[str]
    calculated_at: datetime
    provenance_status: str  # LIVE | STALE | AWAITING_ORIGIN | AWAITING_CONFIGURATION | UNAVAILABLE | INVALIDATED
    failure_reason: Optional[str] = None
    traffic_supported: bool = False


class RoutingProvider(Protocol):
    provider_name: str
    supports_traffic: bool

    @property
    def is_configured(self) -> bool: ...

    async def compute_route(
        self,
        *,
        origin_lat: Optional[float],
        origin_lng: Optional[float],
        origin_address: Optional[str],
        dest_lat: Optional[float],
        dest_lng: Optional[float],
        dest_address: Optional[str],
        travel_mode: str = "driving",
        arrival_time_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]: ...


class OSRMProvider:
    """Zero-cost OpenStreetMap + OSRM routing client (no API key or billing required).

    Note: The public OSRM demo server (https://router.project-osrm.org) is intended
    for controlled development/testing only and does not provide traffic-aware durations
    or a production SLA.
    """

    provider_name = "osrm"
    supports_traffic = False

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        http_client_factory: Optional[Callable[..., Any]] = None,
    ) -> None:
        self._base_url = (
            base_url
            if base_url is not None
            else (os.getenv("OSRM_BASE_URL") or settings.osrm_base_url or DEFAULT_OSRM_BASE_URL)
        ).strip().rstrip("/")
        self._timeout = timeout_seconds or settings.travel_provider_timeout_seconds
        self._client_factory = http_client_factory

    @property
    def is_configured(self) -> bool:
        return bool(self._base_url)

    async def compute_route(
        self,
        *,
        origin_lat: Optional[float],
        origin_lng: Optional[float],
        origin_address: Optional[str],
        dest_lat: Optional[float],
        dest_lng: Optional[float],
        dest_address: Optional[str],
        travel_mode: str = "driving",
        arrival_time_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        if origin_lat is None and origin_lng is None and not (origin_address and origin_address.strip()):
            return {"status": "AWAITING_ORIGIN", "reason": "No authorized starting location configured."}

        if origin_lat is None or origin_lng is None:
            return {
                "status": "UNAVAILABLE",
                "reason": "Verified origin coordinates (lat/lng) are required for OSRM routing.",
            }
        if dest_lat is None or dest_lng is None:
            return {
                "status": "UNAVAILABLE",
                "reason": "Verified destination coordinates (lat/lng) are required for OSRM routing.",
            }
        if not (_is_valid_lat_lng(origin_lat, origin_lng) and _is_valid_lat_lng(dest_lat, dest_lng)):
            return {"status": "UNAVAILABLE", "reason": "Invalid origin or destination coordinates."}

        mode_key = (travel_mode or "driving").strip().lower()
        profile = _MODE_TO_OSRM_PROFILE.get(mode_key)
        if not profile:
            return {
                "status": "UNAVAILABLE",
                "reason": f"OSRM routing does not support travel mode '{mode_key}'.",
            }

        url = (
            f"{self._base_url}/route/v1/{profile}/"
            f"{float(origin_lng)},{float(origin_lat)};{float(dest_lng)},{float(dest_lat)}"
        )
        params = {"overview": "false"}
        headers = {"User-Agent": "STAGE-Platform/3.0 (TravelIntelligence)"}

        last_err: Optional[str] = None
        for attempt in range(2):
            try:
                client_cm = (
                    self._client_factory(timeout=self._timeout)
                    if self._client_factory is not None
                    else httpx.AsyncClient(timeout=self._timeout)
                )
                async with client_cm as client:
                    resp = await client.get(url, params=params, headers=headers)
            except httpx.TimeoutException:
                last_err = f"OSRM routing request timed out after {self._timeout:.1f}s."
                if attempt == 0:
                    continue
                return {"status": "UNAVAILABLE", "reason": last_err}
            except httpx.HTTPError as exc:
                last_err = f"OSRM routing network error: {type(exc).__name__}"
                if attempt == 0:
                    continue
                return {"status": "UNAVAILABLE", "reason": last_err}

            if resp.status_code == 429:
                return {"status": "UNAVAILABLE", "reason": "OSRM routing rate limit exceeded."}
            if resp.status_code >= 500:
                last_err = f"OSRM server error ({resp.status_code})."
                if attempt == 0:
                    continue
                return {"status": "UNAVAILABLE", "reason": last_err}
            if resp.status_code >= 400:
                return {"status": "UNAVAILABLE", "reason": f"OSRM rejected route request ({resp.status_code})."}

            data = resp.json()
            code = data.get("code")
            routes = data.get("routes") or []
            if code != "Ok" or not routes:
                msg = data.get("message") or code or "No route found between origin and destination."
                return {"status": "UNAVAILABLE", "reason": f"OSRM no route: {msg}"}

            route = routes[0]
            dist_m = route.get("distance")
            dur_s = route.get("duration")
            if dist_m is None or dur_s is None:
                return {"status": "UNAVAILABLE", "reason": "OSRM response missing distance or duration."}

            road_km = (Decimal(str(dist_m)) / Decimal("1000")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            dur_min = max(1, int(math.ceil(float(dur_s) / 60.0))) if float(dur_s) > 0 else 0
            return {
                "status": "LIVE",
                "road_distance_km": road_km,
                "travel_duration_min": dur_min,
                "traffic_duration_min": None,
                "traffic_supported": False,
            }

        return {"status": "UNAVAILABLE", "reason": last_err or "OSRM routing unavailable."}


class GoogleMapsRoutesProvider:
    """Optional Google Maps Routes API v2 client (only used if explicitly configured)."""

    provider_name = "google_maps_routes"
    supports_traffic = True

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        http_client_factory: Optional[Callable[..., Any]] = None,
    ) -> None:
        self._api_key = (
            api_key
            if api_key is not None
            else (os.getenv("GOOGLE_MAPS_ROUTES_API_KEY") or settings.google_maps_routes_api_key or "")
        ).strip() or None
        self._timeout = timeout_seconds or settings.travel_provider_timeout_seconds
        self._client_factory = http_client_factory

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    async def compute_route(
        self,
        *,
        origin_lat: Optional[float],
        origin_lng: Optional[float],
        origin_address: Optional[str],
        dest_lat: Optional[float],
        dest_lng: Optional[float],
        dest_address: Optional[str],
        travel_mode: str = "driving",
        arrival_time_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        if not self._api_key:
            return {"status": "AWAITING_CONFIGURATION", "reason": "GOOGLE_MAPS_ROUTES_API_KEY is not configured."}

        origin_wp = _build_waypoint(lat=origin_lat, lng=origin_lng, address=origin_address)
        dest_wp = _build_waypoint(lat=dest_lat, lng=dest_lng, address=dest_address)
        if not origin_wp:
            return {"status": "AWAITING_ORIGIN", "reason": "No authorized starting location configured."}
        if not dest_wp:
            return {"status": "UNAVAILABLE", "reason": "Missing verified venue coordinates or address."}

        g_mode = _MODE_TO_GOOGLE.get((travel_mode or "driving").lower(), "DRIVE")
        body: Dict[str, Any] = {
            "origin": origin_wp,
            "destination": dest_wp,
            "travelMode": g_mode,
        }
        if g_mode == "DRIVE":
            body["routingPreference"] = "TRAFFIC_AWARE"
        if g_mode == "TRANSIT" and arrival_time_utc is not None:
            body["arrivalTime"] = arrival_time_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self._api_key,
            "X-Goog-FieldMask": GOOGLE_ROUTES_FIELD_MASK,
        }

        last_err: Optional[str] = None
        for attempt in range(2):
            try:
                client_cm = (
                    self._client_factory(timeout=self._timeout)
                    if self._client_factory is not None
                    else httpx.AsyncClient(timeout=self._timeout)
                )
                async with client_cm as client:
                    resp = await client.post(GOOGLE_ROUTES_ENDPOINT, json=body, headers=headers)
            except httpx.TimeoutException:
                last_err = f"Routing provider request timed out after {self._timeout:.1f}s."
                if attempt == 0:
                    continue
                return {"status": "UNAVAILABLE", "reason": last_err}
            except httpx.HTTPError as exc:
                last_err = f"Routing provider network error: {type(exc).__name__}"
                if attempt == 0:
                    continue
                return {"status": "UNAVAILABLE", "reason": last_err}

            if resp.status_code in (401, 403):
                return {"status": "UNAVAILABLE", "reason": "Routing provider authentication failed (check GOOGLE_MAPS_ROUTES_API_KEY)."}
            if resp.status_code == 429:
                return {"status": "UNAVAILABLE", "reason": "Routing provider rate limit exceeded."}
            if resp.status_code >= 500:
                last_err = f"Routing provider server error ({resp.status_code})."
                if attempt == 0:
                    continue
                return {"status": "UNAVAILABLE", "reason": last_err}
            if resp.status_code >= 400:
                return {"status": "UNAVAILABLE", "reason": f"Routing provider rejected request ({resp.status_code})."}

            data = resp.json()
            routes = data.get("routes") or []
            if not routes:
                return {"status": "UNAVAILABLE", "reason": "No route found between origin and venue."}

            route = routes[0]
            dist_m = route.get("distanceMeters")
            dur_s = _parse_google_duration_seconds(route.get("duration"))
            static_s = _parse_google_duration_seconds(route.get("staticDuration"))
            if dist_m is None or dur_s is None:
                return {"status": "UNAVAILABLE", "reason": "Routing provider response missing distance or duration."}

            road_km = (Decimal(str(dist_m)) / Decimal("1000")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            traffic_min = max(1, int(math.ceil(dur_s / 60))) if dur_s > 0 else 0
            base_min = max(1, int(math.ceil(static_s / 60))) if (static_s is not None and static_s > 0) else traffic_min
            return {
                "status": "LIVE",
                "road_distance_km": road_km,
                "travel_duration_min": base_min,
                "traffic_duration_min": traffic_min if g_mode == "DRIVE" else None,
                "traffic_supported": g_mode == "DRIVE",
            }

        return {"status": "UNAVAILABLE", "reason": last_err or "Routing provider unavailable."}


def get_default_routing_provider() -> RoutingProvider:
    """Select routing provider from configuration (defaults to zero-cost OSRM)."""
    selected = (os.getenv("TRAVEL_ROUTING_PROVIDER") or settings.travel_routing_provider or "osrm").strip().lower()
    if selected == "google_maps_routes":
        return GoogleMapsRoutesProvider()
    return OSRMProvider()


class TravelIntelligenceService:
    """Calculates provider-backed travel estimates and departure recommendations."""

    def __init__(self, provider: Optional[RoutingProvider] = None) -> None:
        self.provider: RoutingProvider = provider or get_default_routing_provider()

    async def calculate(
        self,
        *,
        origin_label: Optional[str],
        origin_lat: Optional[float],
        origin_lng: Optional[float],
        dest_name: Optional[str],
        dest_address: Optional[str],
        dest_lat: Optional[float],
        dest_lng: Optional[float],
        travel_mode: str,
        event_start: datetime,
        arrival_buffer_min: int,
    ) -> TravelCalculationResult:
        start_utc = event_start if event_start.tzinfo else event_start.replace(tzinfo=timezone.utc)
        rec_arrival = start_utc - timedelta(minutes=int(arrival_buffer_min or 30))
        now = datetime.now(timezone.utc)
        dest_label = dest_address or dest_name

        if origin_lat is None and origin_lng is None and not (origin_label and origin_label.strip()):
            return TravelCalculationResult(
                origin_label=None,
                destination_label=dest_label,
                road_distance_km=None,
                travel_duration_min=None,
                traffic_duration_min=None,
                recommended_arrival_iso=rec_arrival.isoformat(),
                recommended_departure_iso=None,
                travel_provider=None,
                calculated_at=now,
                provenance_status="AWAITING_ORIGIN",
                failure_reason="No authorized starting location configured.",
                traffic_supported=False,
            )

        res = await self.provider.compute_route(
            origin_lat=origin_lat,
            origin_lng=origin_lng,
            origin_address=origin_label,
            dest_lat=dest_lat,
            dest_lng=dest_lng,
            dest_address=dest_address or dest_name,
            travel_mode=travel_mode,
            arrival_time_utc=rec_arrival,
        )

        if res.get("status") != "LIVE":
            return TravelCalculationResult(
                origin_label=origin_label,
                destination_label=dest_label,
                road_distance_km=None,
                travel_duration_min=None,
                traffic_duration_min=None,
                recommended_arrival_iso=rec_arrival.isoformat(),
                recommended_departure_iso=None,
                travel_provider=self.provider.provider_name if res.get("status") != "AWAITING_CONFIGURATION" else None,
                calculated_at=now,
                provenance_status=str(res.get("status") or "UNAVAILABLE"),
                failure_reason=res.get("reason"),
                traffic_supported=False,
            )

        effective_min = res.get("traffic_duration_min") if res.get("traffic_duration_min") is not None else res["travel_duration_min"]
        rec_departure = rec_arrival - timedelta(minutes=int(effective_min))

        return TravelCalculationResult(
            origin_label=origin_label,
            destination_label=dest_label,
            road_distance_km=res["road_distance_km"],
            travel_duration_min=int(res["travel_duration_min"]),
            traffic_duration_min=res.get("traffic_duration_min"),
            recommended_arrival_iso=rec_arrival.isoformat(),
            recommended_departure_iso=rec_departure.isoformat(),
            travel_provider=self.provider.provider_name,
            calculated_at=now,
            provenance_status="LIVE",
            failure_reason=None,
            traffic_supported=bool(res.get("traffic_supported", False)),
        )
