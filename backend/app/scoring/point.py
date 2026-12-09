"""Safety score for one point, 0 to 100 (working doc, section 5).

Missing data is never treated as safe: unknown parts get their neutral
value and do not count towards the "known points" that decide WHITE.
"""
from dataclasses import dataclass, field

from ..settings import SETTINGS

GREEN, YELLOW, ORANGE, RED, WHITE = "GREEN", "YELLOW", "ORANGE", "RED", "WHITE"
LEVEL_WORDS = {GREEN: "Safer", YELLOW: "Moderate", ORANGE: "Caution", RED: "Avoid", WHITE: "Not enough data"}
CROWD_LEVELS = ("empty", "normal", "busy", "blocked")


@dataclass
class PointInputs:
    is_night: bool
    crowd: str | None = None          # empty / normal / busy / blocked ; None = unknown
    shops_known: bool = False          # checked live this search, or OSM lists a shop within 300 m
    open_shops: int = 0                # shops open now within 100 m (used only when known)
    lighting: str | None = None        # lit / unlit ; None = unknown (only used at night)
    raters: int = 0                    # distinct verified raters for this period
    avg_rating: float | None = None
    danger_reports: int = 0            # distinct reporters, last 24 h, within radius
    help_m: float | None = None        # distance to police or hospital ; None = none nearby
    road_class: str | None = None      # main / residential / highway_on_foot / narrow_lane / path


@dataclass
class PointScore:
    score: float
    known_points: float
    level: str
    blocked: bool
    parts: dict = field(default_factory=dict)


def level_for(score: float, s: dict = SETTINGS) -> str:
    lv = s["levels"]
    if score >= lv["green"]:
        return GREEN
    if score >= lv["yellow"]:
        return YELLOW
    if score >= lv["orange"]:
        return ORANGE
    return RED


def help_points(help_m: float | None, s: dict = SETTINGS) -> float:
    h = s["help"]
    if help_m is None:
        return 0.0
    if help_m <= h["near_m"]:
        return float(h["near_points"])
    if help_m <= h["mid_m"]:
        return float(h["mid_points"])
    return 0.0


def score_point(p: PointInputs, s: dict = SETTINGS) -> PointScore:
    w = s["point_weights"]
    parts: dict[str, float] = {}
    known = 0.0

    # A. People
    if p.crowd == "blocked":
        parts["people"] = 0.0
        known += w["people"]
    elif p.crowd in ("empty", "normal", "busy"):
        parts["people"] = float(s["people_points"][p.crowd])
        known += w["people"]
    else:
        parts["people"] = float(s["people_points"]["unknown"])

    # A. Open shops within 100 m
    if p.shops_known:
        parts["shops"] = min(float(w["shops"]), w["shops"] * p.open_shops / s["shops"]["full_at"])
        known += w["shops"]
    else:
        parts["shops"] = float(s["shops"]["unknown_points"])

    # B. Lighting
    if not p.is_night:
        parts["lighting"] = float(w["lighting"])
        known += w["lighting"]
    elif p.lighting == "lit":
        parts["lighting"] = float(w["lighting"])
        known += w["lighting"]
    elif p.lighting == "unlit":
        parts["lighting"] = 0.0
        known += w["lighting"]
    else:
        parts["lighting"] = float(s["lighting"]["night_unknown_points"])

    # C. Ratings and reports
    if p.raters >= s["min_raters"] and p.avg_rating is not None:
        rating = w["ratings"] * (p.avg_rating - 1) / 4
        known += w["ratings"]
    else:
        rating = float(s["ratings_points"]["unknown_points"])
    parts["ratings"] = max(0.0, rating - s["ratings_points"]["danger_penalty"] * p.danger_reports)

    # D. Help nearby (OSM is loaded, so absence is known)
    parts["help"] = help_points(p.help_m, s)
    known += w["help"]

    # E. Road type
    if p.road_class is not None:
        parts["road"] = float(s["road_points"][p.road_class])
        known += w["road"]
    else:
        parts["road"] = 0.0

    score = round(sum(parts.values()), 2)
    level = WHITE if known < s["min_known_points"] else level_for(score, s)
    return PointScore(score=score, known_points=known, level=level, blocked=p.crowd == "blocked", parts=parts)


def road_class_for(highway: str | None, mode: str = "walk", s: dict = SETTINGS) -> str | None:
    if not highway:
        return None
    for cls, values in s["road_points"]["classes"].items():
        if highway in values:
            if cls == "highway_on_foot" and mode != "walk":
                return s["highway_when_driving_counts_as"]
            return cls
    return None
