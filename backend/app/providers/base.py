"""Route provider interface (Phase 0.6).

    get_routes(origin, destination, mode, via_points) -> list[Route]

Scoring only ever sees Route objects, so GraphHopper can be swapped for
Google (or anything else) without touching the scoring code.
Coordinates are (lon, lat).
"""
from dataclasses import dataclass, field
from typing import Protocol, Sequence

LonLat = tuple[float, float]
MODES = ("drive", "walk", "two_wheeler")


class ProviderError(Exception):
    """The provider could not answer (down, timed out, bad request)."""


@dataclass
class Route:
    provider: str
    mode: str
    distance_m: float
    duration_s: float
    coords: list[LonLat]
    warnings: list[str] = field(default_factory=list)
    via: list[LonLat] = field(default_factory=list)


class RouteProvider(Protocol):
    name: str

    def get_routes(self, origin: LonLat, destination: LonLat, mode: str,
                   via_points: Sequence[LonLat] = ()) -> list[Route]:
        ...
