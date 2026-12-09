"""Crowd levels for one map cell (working doc, section 9).

Strong signals (reports from the last 20 minutes, cameras, official
instructions) can set any level. Weak signals can only warn. First match
wins, so the more dangerous signal always wins.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..settings import SETTINGS

EMPTY, NORMAL, UNKNOWN, BUSY, BLOCKED = "empty", "normal", "unknown", "busy", "blocked"


@dataclass
class Report:
    reporter_id: int
    level: str              # empty / normal / busy / cant_move
    created_at: datetime
    weight: float = 1.0     # 0.5 for accounts under 24 hours old


@dataclass
class CrowdLevel:
    level: str
    reason: str
    may_be_crowded: bool = False


def _weighted_count(reports: list[Report], level: str) -> float:
    """Each person counts once per level (their highest weight)."""
    best: dict[int, float] = {}
    for r in reports:
        if r.level == level:
            best[r.reporter_id] = max(best.get(r.reporter_id, 0.0), r.weight)
    return sum(best.values())


def crowd_level(reports: list[Report], now: datetime, official: str | None = None,
                camera_per_m2: float | None = None, weak_signals: int = 0,
                s: dict = SETTINGS) -> CrowdLevel:
    c = s["crowd"]
    if official == BLOCKED:
        return CrowdLevel(BLOCKED, "Official instruction")
    live = [r for r in reports if now - r.created_at <= timedelta(minutes=c["report_minutes"])]
    cant = _weighted_count(live, "cant_move")
    busy = _weighted_count(live, "busy")
    normal = _weighted_count(live, "normal")
    empty = _weighted_count(live, "empty")
    cam = c["camera_people_per_m2"]
    need = c["reports_to_block"]

    if cant >= need or (camera_per_m2 is not None and camera_per_m2 >= cam["blocked"]):
        return CrowdLevel(BLOCKED, f"{_n(cant)} people reported they can't move")
    if cant > 0 or busy >= need or (camera_per_m2 is not None and camera_per_m2 >= cam["busy"]) or weak_signals >= 2:
        if cant > 0:
            reason = f"{_n(cant)} report{'s' if cant > 1 else ''} of people unable to move"
        elif busy >= need:
            reason = f"{_n(busy)} people reported it busy"
        elif weak_signals >= 2:
            reason = "Several signs of crowding"
        else:
            reason = "Camera count"
        return CrowdLevel(BUSY, reason)
    if official == NORMAL:
        return CrowdLevel(NORMAL, "Official instruction")
    if normal >= need or (camera_per_m2 is not None and camera_per_m2 >= cam["normal"]):
        return CrowdLevel(NORMAL, f"{_n(normal)} people reported normal crowds")
    if empty >= need or (camera_per_m2 is not None and camera_per_m2 < cam["normal"]):
        return CrowdLevel(EMPTY, f"{_n(empty)} people reported it empty")
    return CrowdLevel(UNKNOWN, "No recent crowd reports", may_be_crowded=weak_signals == 1)


def _n(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def comfort(level: str, s: dict = SETTINGS) -> float:
    return float(s["crowd"]["comfort"][level if level in s["crowd"]["comfort"] else UNKNOWN])


def crowd_risk(level: str, s: dict = SETTINGS) -> float:
    risk = s["crowd"]["risk"]
    if level == BLOCKED:
        return float(risk["inside_blocked"])
    return float(risk.get(level, risk[UNKNOWN]))
