"""Route score, route labels and confidence (working doc, sections 6 and 7)."""
from dataclasses import dataclass, field

from ..settings import SETTINGS
from .point import GREEN, RED, WHITE, YELLOW, PointScore, level_for


@dataclass
class RouteScore:
    score: float
    level: str
    average: float
    worst: float
    white_share: float
    capped: bool = False          # True when a RED worst point stopped GREEN


def route_score_from(average: float, worst: float, white_share: float = 0.0,
                     worst_is_red: bool | None = None, s: dict = SETTINGS) -> RouteScore:
    rs = s["route_score"]
    score = round(rs["average"] * average + rs["worst"] * worst, 2)
    level = level_for(score, s)
    capped = False
    if worst_is_red is None:
        worst_is_red = level_for(worst, s) == RED
    if worst_is_red and level == GREEN:
        level, capped = YELLOW, True
    if white_share > s["max_white_share"]:
        level = WHITE
    return RouteScore(score=score, level=level, average=round(average, 2), worst=round(worst, 2),
                      white_share=round(white_share, 3), capped=capped)


def score_route(points: list[PointScore], s: dict = SETTINGS) -> RouteScore:
    if not points:
        return RouteScore(score=0, level=WHITE, average=0, worst=0, white_share=1.0)
    scores = [p.score for p in points]          # WHITE points use their calculated score
    average = sum(scores) / len(scores)
    worst = min(scores)
    white_share = sum(1 for p in points if p.level == WHITE) / len(points)
    return route_score_from(average, worst, white_share, s=s)


@dataclass
class LabelInput:
    id: str
    distance_m: float
    duration_s: float
    score: float
    level: str


def label_routes(routes: list[LabelInput], s: dict = SETTINGS) -> dict[str, list[str]]:
    """Returns {route_id: [labels]}. One route can hold several labels."""
    labels: dict[str, list[str]] = {r.id: [] for r in routes}
    if not routes:
        return labels
    shortest = min(routes, key=lambda r: (r.distance_m, r.duration_s))
    best = min(routes, key=lambda r: (r.duration_s, r.distance_m))
    labels[shortest.id].append("SHORTEST")
    labels[best.id].append("BEST")
    limit = shortest.distance_m * s["max_detour"]
    candidates = [r for r in routes if r.level not in (WHITE, RED) and r.distance_m <= limit + 1e-6]
    if candidates:
        safest = max(candidates, key=lambda r: (r.score, -r.distance_m))
        labels[safest.id].append("SAFEST")
    return labels


@dataclass
class ConfidenceInput:
    rated_share: float            # share of route points with >= min_raters verified ratings
    recent_report_or_rating: bool # a user report or rating in the last 24 h near the route
    shops_checked_live: bool      # shop hours checked live in this search


@dataclass
class Confidence:
    level: str
    evidence: list[str] = field(default_factory=list)


def confidence(c: ConfidenceInput, s: dict = SETTINGS) -> Confidence:
    evidence = []
    if c.rated_share >= s["confidence"]["rated_share_of_route"]:
        evidence.append("ratings")
    if c.recent_report_or_rating:
        evidence.append("recent")
    if c.shops_checked_live:
        evidence.append("live_shops")
    n = len(evidence)
    return Confidence(level="HIGH" if n == 3 else "MEDIUM" if n == 2 else "LOW", evidence=evidence)
