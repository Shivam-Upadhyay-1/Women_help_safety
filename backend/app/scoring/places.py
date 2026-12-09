"""Place types and the safe-place score (working doc, section 8)."""
from dataclasses import dataclass

from ..settings import SETTINGS

HELP_POINT, ACTIVE_PLACE, TRANSIT, RELIEF_SPACE, CROWD_VENUE = (
    "HELP_POINT", "ACTIVE_PLACE", "TRANSIT", "RELIEF_SPACE", "CROWD_VENUE")

# OSM tag value -> place types. A place can have more than one type.
TYPE_RULES = {
    ("amenity", "police"): [HELP_POINT],
    ("amenity", "hospital"): [HELP_POINT],
    ("amenity", "fire_station"): [HELP_POINT],
    ("amenity", "pharmacy"): [ACTIVE_PLACE],
    ("amenity", "fuel"): [ACTIVE_PLACE],
    ("amenity", "restaurant"): [ACTIVE_PLACE],
    ("amenity", "cafe"): [ACTIVE_PLACE],
    ("amenity", "fast_food"): [ACTIVE_PLACE],
    ("amenity", "bus_station"): [TRANSIT, CROWD_VENUE],
    ("amenity", "marketplace"): [CROWD_VENUE],
    ("amenity", "place_of_worship"): [CROWD_VENUE],
    ("shop", "mall"): [ACTIVE_PLACE, CROWD_VENUE],
    ("shop", "*"): [ACTIVE_PLACE],
    ("railway", "station"): [TRANSIT, CROWD_VENUE],
    ("railway", "halt"): [TRANSIT],
    ("public_transport", "station"): [TRANSIT, CROWD_VENUE],
    ("leisure", "park"): [RELIEF_SPACE],
    ("leisure", "playground"): [RELIEF_SPACE],
    ("leisure", "pitch"): [RELIEF_SPACE],
    ("leisure", "garden"): [RELIEF_SPACE],
    ("leisure", "stadium"): [CROWD_VENUE],
    ("landuse", "recreation_ground"): [RELIEF_SPACE],
    ("landuse", "village_green"): [RELIEF_SPACE],
}
ORDER = ("amenity", "shop", "railway", "public_transport", "leisure", "landuse")


def classify(tags: dict) -> tuple[str | None, list[str]]:
    """Returns (kind, types) for OSM tags, or (None, []) if not a place we use."""
    types: list[str] = []
    kind = None
    for key in ORDER:
        value = tags.get(key)
        if not value:
            continue
        found = TYPE_RULES.get((key, value)) or (TYPE_RULES.get((key, "*")) if key == "shop" else None)
        if found:
            kind = kind or (value if key != "shop" else ("mall" if value == "mall" else f"shop:{value}"))
            for t in found:
                if t not in types:
                    types.append(t)
    return kind, types


def is_shop_like(kind: str) -> bool:
    return kind.startswith("shop:") or kind in ("mall", "pharmacy", "fuel", "restaurant", "cafe", "fast_food")


@dataclass
class PlaceInputs:
    staffed: str             # police_or_24h_hospital / confirmed_open / probably_open / unknown / closed
    crowd: str | None        # empty / normal / busy / blocked ; None = unknown
    lighting: str | None     # lit / unlit / None ; daylight counts as lit
    is_night: bool
    raters: int
    avg_rating: float | None
    danger_reports: int
    distance_m: float


@dataclass
class PlaceScore:
    score: float
    label: str | None        # None = not shown
    parts: dict


def place_label(score: float, s: dict = SETTINGS) -> str | None:
    c = s["safe_place"]["classes"]
    if score >= c["good"]:
        return "Good place to wait"
    if score >= c["acceptable"]:
        return "Acceptable"
    if score >= c["only_if_nothing_better"]:
        return "Only if nothing better"
    return None


def score_place(p: PlaceInputs, s: dict = SETTINGS) -> PlaceScore:
    sp = s["safe_place"]
    if p.staffed == "closed" or p.crowd == "blocked" or p.danger_reports >= s["danger"]["remove_at"]:
        return PlaceScore(score=0, label=None, parts={"excluded": 1})
    parts = {"staffed": float(sp["staffed"][p.staffed])}
    parts["people"] = float(sp["people"][p.crowd] if p.crowd in ("empty", "normal", "busy") else sp["people"]["unknown"])
    if not p.is_night or p.lighting == "lit":
        parts["lighting"] = float(sp["lighting"]["lit"])
    elif p.lighting == "unlit":
        parts["lighting"] = float(sp["lighting"]["unlit"])
    else:
        parts["lighting"] = float(sp["lighting"]["unknown"])
    if p.raters >= s["min_raters"] and p.avg_rating is not None:
        rating = sp["ratings_max"] * (p.avg_rating - 1) / 4
    else:
        rating = float(sp["ratings_unknown"])
    parts["ratings"] = max(0.0, rating - sp["danger_penalty"] * p.danger_reports)
    d = sp["distance"]
    parts["distance"] = float(d["near_points"] if p.distance_m <= d["near_m"] else d["mid_points"] if p.distance_m <= d["mid_m"] else 0)
    score = round(sum(parts.values()), 2)
    return PlaceScore(score=score, label=place_label(score, s), parts=parts)


def order_places(items: list[dict], s: dict = SETTINGS) -> list[dict]:
    """Police and hospitals within 1 km first, then by score. Items need kind, distance_m, score."""
    first_m = s["safe_place"]["help_first_within_m"]

    def key(it):
        help_first = it["kind"] in ("police", "hospital") and it["distance_m"] <= first_m
        return (0 if help_first else 1, -it["score"], it["distance_m"])

    return sorted(items, key=key)
