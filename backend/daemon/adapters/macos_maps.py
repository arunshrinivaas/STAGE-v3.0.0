"""STAGE UCG Apple Maps & Navigation Route Adapter."""
from __future__ import annotations

import subprocess
import sys
import urllib.parse
import uuid
from typing import Any, Dict, Optional

from daemon.adapters.base import BaseDeviceAdapter


class AppleMapsAdapter(BaseDeviceAdapter):
    """Prepares Apple Maps (and optional Google Maps) routes without fabricating coordinates."""

    def __init__(self, mock_mode: bool = False):
        self.mock_mode = mock_mode

    @property
    def name(self) -> str:
        return "maps"

    @property
    def is_read_only(self) -> bool:
        return False

    async def status(self) -> Dict[str, Any]:
        return {
            "available": self.mock_mode or sys.platform == "darwin",
            "adapter": "maps",
            "mock_mode": self.mock_mode,
        }

    async def search(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return {"supported": False, "message": "Use prepare_route for navigation links."}

    async def read(self, params: Dict[str, Any]) -> Dict[str, Any]:
        return await self.status()

    @staticmethod
    def build_route_urls(
        *,
        destination_name: str,
        destination_address: Optional[str] = None,
        destination_lat: Optional[float] = None,
        destination_lng: Optional[float] = None,
        origin_label: Optional[str] = None,
        origin_lat: Optional[float] = None,
        origin_lng: Optional[float] = None,
        travel_mode: str = "driving",
    ) -> Dict[str, Any]:
        daddr = (
            f"{destination_lat},{destination_lng}"
            if destination_lat is not None and destination_lng is not None
            else (destination_address or destination_name)
        )
        mode_flag_map = {"driving": "d", "walking": "w", "transit": "r"}
        dirflg = mode_flag_map.get((travel_mode or "driving").lower(), "d")

        apple_params: Dict[str, str] = {"daddr": daddr, "dirflg": dirflg}
        if origin_lat is not None and origin_lng is not None:
            apple_params["saddr"] = f"{origin_lat},{origin_lng}"
        elif origin_label:
            apple_params["saddr"] = origin_label

        apple_url = f"https://maps.apple.com/?{urllib.parse.urlencode(apple_params)}"

        gmaps_params: Dict[str, str] = {
            "api": "1",
            "destination": daddr,
            "travelmode": (travel_mode or "driving").lower(),
        }
        if "saddr" in apple_params:
            gmaps_params["origin"] = apple_params["saddr"]
        google_url = f"https://www.google.com/maps/dir/?{urllib.parse.urlencode(gmaps_params)}"

        return {
            "apple_maps_url": apple_url,
            "google_maps_url": google_url,
            "destination": daddr,
            "origin": apple_params.get("saddr"),
            "travel_mode": (travel_mode or "driving").lower(),
        }

    async def prepare_route(self, params: Dict[str, Any]) -> Dict[str, Any]:
        urls = self.build_route_urls(
            destination_name=params.get("destination_name", "Event Venue"),
            destination_address=params.get("destination_address"),
            destination_lat=params.get("destination_lat"),
            destination_lng=params.get("destination_lng"),
            origin_label=params.get("origin_label"),
            origin_lat=params.get("origin_lat"),
            origin_lng=params.get("origin_lng"),
            travel_mode=params.get("travel_mode", "driving"),
        )
        opened = False
        if not self.mock_mode and params.get("open_app") and sys.platform == "darwin":
            res = subprocess.run(["/usr/bin/open", urls["apple_maps_url"]], capture_output=True, text=True, check=False)
            opened = res.returncode == 0
        return {
            "status": "prepared",
            "external_id": params.get("external_id") or f"maps-route-{uuid.uuid4().hex[:10]}",
            "opened_in_app": opened,
            "navigation_active": False,
            **urls,
        }
