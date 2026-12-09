"""TESTS 1-9 from map_feature_working.txt, section 15 (tasks 4.7, 7.8, 8.9)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.scoring.crowd import BLOCKED, BUSY, UNKNOWN, Report, crowd_level, crowd_risk
from app.scoring.crowd_route import (ReliefInputs, choice_score, edge_cost, path_score_from,
                                     pick_place, relief_score, should_switch)
from app.scoring.places import PlaceInputs, order_places, score_place
from app.scoring.point import GREEN, ORANGE, RED, WHITE, YELLOW, PointInputs, score_point
from app.scoring.route import LabelInput, label_routes, route_score_from

NOW = datetime(2026, 12, 9, 22, 0, tzinfo=timezone.utc)


def test_1_main_road_at_10pm():
    p = score_point(PointInputs(is_night=True, crowd="normal", shops_known=True, open_shops=4,
                                lighting="lit", raters=12, avg_rating=4.2, help_m=400, road_class="main"))
    assert p.parts == {"people": 20, "shops": 12, "lighting": 25, "ratings": 16, "help": 5, "road": 10}
    assert p.score == 88
    assert p.level == GREEN


def test_2_dark_lane_at_10pm():
    p = score_point(PointInputs(is_night=True, crowd=None, shops_known=True, open_shops=0,
                                lighting="unlit", raters=0, help_m=None, road_class="narrow_lane"))
    assert p.score == 23
    assert p.known_points == 60          # shops 15 + lighting 25 + help 10 + road 10
    assert p.level == RED                # not WHITE


def test_3_not_enough_data():
    p = score_point(PointInputs(is_night=True, crowd=None, shops_known=False, lighting=None,
                                raters=0, help_m=2000, road_class="residential"))
    assert p.known_points == 20
    assert p.level == WHITE


def test_4_route_labels():
    a = route_score_from(48, 20)
    b = route_score_from(82, 65)
    c = route_score_from(70, 45)
    assert (a.score, a.level) == (39.6, ORANGE)
    assert (b.score, b.level) == (76.9, GREEN)
    assert (c.score, c.level) == (62.5, YELLOW)
    labels = label_routes([
        LabelInput("A", 2000, 9 * 60, a.score, a.level),
        LabelInput("B", 2400, 8 * 60, b.score, b.level),
        LabelInput("C", 2200, 6 * 60, c.score, c.level),
    ])
    assert labels == {"A": ["SHORTEST"], "B": ["SAFEST"], "C": ["BEST"]}


def test_4b_safest_respects_detour_and_excludes_white_and_red():
    labels = label_routes([
        LabelInput("short", 1000, 600, 40, ORANGE),
        LabelInput("too_long", 1600, 700, 90, GREEN),    # 60% longer: not allowed
        LabelInput("white", 1100, 650, 95, WHITE),
        LabelInput("red", 1050, 500, 10, RED),
    ])
    assert "SAFEST" in labels["short"]
    assert "SAFEST" not in labels["too_long"] and "SAFEST" not in labels["white"]


def test_5_red_worst_point_stops_green():
    r = route_score_from(100, 20)
    assert r.score == 76
    assert r.level == YELLOW and r.capped


def test_6_safe_place_at_night():
    police = score_place(PlaceInputs(staffed="police_or_24h_hospital", crowd=None, lighting="lit", is_night=True,
                                     raters=0, avg_rating=None, danger_reports=0, distance_m=250))
    pharmacy = score_place(PlaceInputs(staffed="confirmed_open", crowd="normal", lighting="lit", is_night=True,
                                       raters=0, avg_rating=None, danger_reports=0, distance_m=500))
    assert (police.score, police.label) == (79, "Good place to wait")
    assert (pharmacy.score, pharmacy.label) == (82, "Good place to wait")
    ordered = order_places([
        {"kind": "pharmacy", "distance_m": 500, "score": pharmacy.score},
        {"kind": "police", "distance_m": 250, "score": police.score},
    ])
    assert ordered[0]["kind"] == "police"


def test_7_less_crowded_place_through_less_crowded_paths():
    park = relief_score(ReliefInputs(crowd="empty", area_m2=20000, exits=2, help_m=600, walk_m=500))
    yard = relief_score(ReliefInputs(crowd="normal", area_m2=400, exits=2, help_m=200, walk_m=250))
    assert park == 90 and yard == 72
    park_path, yard_path = path_score_from(75, 50), path_score_from(60, 30)
    assert park_path == 67.5 and yard_path == 51
    assert choice_score(park, park_path) == 78.75
    assert choice_score(yard, yard_path) == 61.5
    # School ground: every path crosses a Blocked cell -> rejected (no path score)
    from app.scoring.crowd_route import path_score
    assert path_score(["normal", BLOCKED, "empty"]) is None
    # With two places, at most 60% of users go to the park.
    assigned = {"park": 0, "yard": 0}
    cap = {"park": 10_000, "yard": 10_000}
    for _ in range(1000):
        assigned[pick_place(["park", "yard"], assigned, cap)] += 1
    assert assigned["park"] <= 600 and assigned["park"] >= 590


def test_8_quiet_but_unsafe_lane_at_night():
    lane = edge_cost(100, crowd_risk("empty"), 30, is_night=True)
    main = edge_cost(110, crowd_risk("normal"), 80, is_night=True)
    assert lane == pytest.approx(240)
    assert main == pytest.approx(220)
    assert main < lane


def test_9_crowd_reports():
    t = NOW
    one = [Report(1, "cant_move", t)]
    three_people = [Report(1, "cant_move", t), Report(2, "cant_move", t), Report(3, "cant_move", t)]
    same_person = [Report(1, "cant_move", t), Report(1, "cant_move", t), Report(1, "cant_move", t)]
    assert crowd_level(one, t).level == BUSY
    assert crowd_level(three_people, t).level == BLOCKED
    assert crowd_level(same_person, t).level == BUSY            # counts as 1
    later = t + timedelta(minutes=21)
    assert crowd_level(three_people, later).level == UNKNOWN    # not Normal


def test_9b_new_accounts_count_half():
    t = NOW
    reports = [Report(1, "cant_move", t), Report(2, "cant_move", t), Report(3, "cant_move", t, weight=0.5)]
    assert crowd_level(reports, t).level == BUSY                # 2.5 < 3


def test_recheck_does_not_flip():
    assert not should_switch(70, "normal", 80)
    assert should_switch(70, "normal", 85)
    assert should_switch(70, BUSY, 60)
