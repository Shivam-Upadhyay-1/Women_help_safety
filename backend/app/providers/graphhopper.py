"""GraphHopper route provider (task 3.6: OSM data, self-hosted).

Uses the same interface as any future Google provider (base.RouteProvider).
"""
from typing import Sequence

import httpx

from ..settings import GRAPHHOPPER_URL, SETTINGS
from ..usage import take
from .base import LonLat, ProviderError, Route

PROFILE = {"drive": "car", "walk": "foot", "two_wheeler": "motorcycle"}
USAGE_KIND = "route_requests"


class GraphHopperProvider:
    name = "graphhopper"

    def __init__(self, base_url: str = GRAPHHOPPER_URL, conn_factory=None, settings: dict = SETTINGS):
        self.base_url = base_url.rstrip("/")
        self.conn_factory = conn_factory
        self.settings = settings
        self.timeout = settings["timeouts_ms"]["route_provider"] / 1000
        # One reused client: building a new one per request costs about a second on Windows.
        self.http = httpx.Client(timeout=self.timeout, trust_env=False)

    def _count(self) -> None:
        if self.conn_factory is None:
            return
        with self.conn_factory() as conn:
            take(conn, USAGE_KIND, self.settings)

    def get_routes(self, origin: LonLat, destination: LonLat, mode: str,
                   via_points: Sequence[LonLat] = ()) -> list[Route]:
        if mode not in PROFILE:
            raise ValueError(f"Unknown mode {mode}")
        self._count()
        points = [list(origin), *[list(v) for v in via_points], list(destination)]
        body = {
            "points": points,
            "profile": PROFILE[mode],
            "points_encoded": False,
            "instructions": False,
            "calc_points": True,
        }
        if not via_points:
            # Alternatives are not available when the request has via-points.
            body["algorithm"] = "alternative_route"
            body["alternative_route.max_paths"] = 4
            body["alternative_route.max_weight_factor"] = 1.6
            body["alternative_route.max_share_factor"] = 0.7
        try:
            r = self.http.post(f"{self.base_url}/route", json=body)
        except httpx.HTTPError as e:
            raise ProviderError(f"Route engine unavailable: {e.__class__.__name__}") from e
        if r.status_code == 400:
            msg = r.json().get("message", "No route found")
            raise ProviderError(msg)
        if r.status_code != 200:
            raise ProviderError(f"Route engine error {r.status_code}")
        routes = []
        for p in r.json().get("paths", [])[:4]:
            coords = [(c[0], c[1]) for c in p["points"]["coordinates"]]
            routes.append(Route(provider=self.name, mode=mode, distance_m=p["distance"],
                                duration_s=p["time"] / 1000, coords=coords, via=list(via_points)))
        return routes

    def healthy(self) -> bool:
        try:
            return self.http.get(f"{self.base_url}/health", timeout=1.5).status_code == 200
        except httpx.HTTPError:
            return False
