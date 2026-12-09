"""Routing to a less crowded place through less crowded paths (working doc, section 10)."""
import math
from dataclasses import dataclass

from ..settings import SETTINGS
from .crowd import BLOCKED, BUSY, comfort


def path_score(levels: list[str], s: dict = SETTINGS) -> float | None:
    """70% average comfort + 30% worst comfort. None = path enters a Blocked cell (rejected)."""
    if not levels or BLOCKED in levels:
        return None
    values = [comfort(l, s) for l in levels]
    return path_score_from(sum(values) / len(values), min(values), s)


def path_score_from(average: float, worst: float, s: dict = SETTINGS) -> float:
    rs = s["route_score"]
    return round(rs["average"] * average + rs["worst"] * worst, 2)


def choice_score(place_score: float, path: float, s: dict = SETTINGS) -> float:
    cr = s["crowd_route"]
    return round(cr["place_share"] * place_score + cr["path_share"] * path, 2)


@dataclass
class ReliefInputs:
    crowd: str              # crowd level at the place
    area_m2: float
    exits: int
    help_m: float | None
    walk_m: float


def relief_score(r: ReliefInputs, s: dict = SETTINGS) -> float:
    w, rel = s["relief_weights"], s["relief"]
    low_crowd = w["low_crowd"] * comfort(r.crowd, s) / 100
    if r.area_m2 >= rel["large_m2"]:
        space = rel["space_points"]["large"]
    elif r.area_m2 >= rel["medium_m2"]:
        space = rel["space_points"]["medium"]
    else:
        space = rel["space_points"]["small"]
    exits = rel["exit_points"]["two_or_more"] if r.exits >= 2 else rel["exit_points"]["one"] if r.exits == 1 else 0
    def near(d):
        if d is None:
            return 0
        return rel["near_points"] if d <= rel["near_m"] else rel["mid_points"] if d <= rel["mid_m"] else 0
    return round(low_crowd + space + exits + near(r.help_m) + near(r.walk_m), 2)


def relief_rejected(crowd: str, closed: bool, fill_share: float, reachable: bool, s: dict = SETTINGS) -> str | None:
    if crowd in (BUSY, BLOCKED):
        return f"Place is {crowd}"
    if closed:
        return "Closed"
    if fill_share >= s["split"]["max_fill"]:
        return "Nearly full"
    if not reachable:
        return "Every path to it is blocked"
    return None


def edge_cost(length_m: float, crowd_risk: float, safety_score: float | None, is_night: bool,
              s: dict = SETTINGS) -> float:
    """cost = distance x (1 + 3 x crowd risk + K x safety risk); WHITE safety -> risk 0.5."""
    cr = s["crowd_route"]
    k = cr["safety_weight_night"] if is_night else cr["safety_weight_day"]
    safety_risk = 0.5 if safety_score is None else 1 - safety_score / 100
    return length_m * (1 + cr["crowd_weight"] * crowd_risk + k * safety_risk)


def max_share(n_places: int, s: dict = SETTINGS) -> float:
    sp = s["split"]
    if n_places >= 3:
        return sp["max_share_3_plus"]
    if n_places == 2:
        return sp["max_share_2"]
    return 1.0


def place_capacity_users(area_m2: float, s: dict = SETTINGS) -> int:
    """App users a place can take before it is 80% full (1 person per m2, 1 in 10 has the app)."""
    sp = s["split"]
    people = area_m2 * sp["people_per_m2"] * sp["max_fill"]
    return int(people // sp["people_per_app_user"])


def pick_place(ranked: list[str], assigned: dict[str, int], capacity: dict[str, int],
               s: dict = SETTINGS) -> str | None:
    """Choose a place for one more user.

    ranked:   suitable place keys, best choice first
    assigned: app users already sent to each place from this crowd
    capacity: app users each place can take before it is 80% full
    A place is skipped if it would exceed its share of users or its fill
    limit. The share uses the count after this user is added, rounded up,
    so the first users can still be placed.
    """
    total_after = sum(assigned.get(k, 0) for k in ranked) + 1
    limit = math.ceil(max_share(len(ranked), s) * total_after)
    with_room = [k for k in ranked if assigned.get(k, 0) < capacity.get(k, 0)]
    for k in with_room:
        if assigned.get(k, 0) + 1 <= limit:
            return k
    # Every place with room is at its share: the share rule cannot be met, so
    # use the place with room that is least loaded relative to its capacity.
    if with_room:
        return min(with_room, key=lambda k: assigned.get(k, 0) / max(1, capacity[k]))
    return None


def should_switch(current_choice: float, current_status: str, best_choice: float, s: dict = SETTINGS) -> bool:
    """Change plan only if the current path or place became Busy/Blocked, or another option is 15+ points better."""
    if current_status in (BUSY, BLOCKED):
        return True
    return best_choice >= current_choice + s["crowd_route"]["switch_margin"]
