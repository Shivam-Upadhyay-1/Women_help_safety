"""Crowd escape simulations (task 8.9). TEST DATABASE ONLY.

Scenarios (map_feature_workflow.txt, Phase 8):
  1. 1,000 users leaving one Blocked market with 3 relief places
  2. The same, with one relief place filling up
  3. The same, with the best path becoming Blocked halfway
  4. No relief place available
  5. Network lost halfway (saved venue information)
  6. A quiet but RED lane as the only short way out, at night

Checks the Phase 8 DONE WHEN rules and writes data/simulations/report.html,
an animated view the owner can watch.

Usage:  python scripts/simulate_crowd.py [--users 1000]
"""
import argparse
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
from app.geo import cell_boundary, crowd_cell, haversine, sample_points  # noqa: E402
from app.scoring.crowd_route import max_share, place_capacity_users  # noqa: E402
from app.services import crowd as crowd_service  # noqa: E402
from app.services import escape as engine  # noqa: E402
from app.services import misc  # noqa: E402
from app.settings import SETTINGS, TEST_DATABASE_URL  # noqa: E402

OUT = HERE.parents[2] / "data" / "simulations"
SRID = SETTINGS["city"]["metric_srid"]
random.seed(11)


def pt(lon, lat):
    return f"ST_Transform(ST_SetSRID(ST_MakePoint({lon}, {lat}), 4326), {SRID})"


def offset(p, east_m=0.0, north_m=0.0):
    return (p[0] + east_m / 108_500, p[1] + north_m / 110_574)


def reset(conn):
    conn.execute("TRUNCATE crowd_reports, crowd_state, danger_reports, light_reports, escape_assignments, "
                 "relief_places, venue_exits, venues, users RESTART IDENTITY CASCADE")


_N = [0]


def users(conn, n):
    out = []
    for _ in range(n):
        _N[0] += 1
        out.append(conn.execute("INSERT INTO users (email, created_at) VALUES (%s, now() - interval '3 days') RETURNING *",
                                (f"sim{_N[0]}@example.test",)).fetchone())
    return out


def block_market(conn, market):
    from app.services import reports
    for i, u in enumerate(users(conn, 3)):
        reports.crowd_report(conn, u, "cant_move", offset(market, east_m=25 * i), offset(market, east_m=25 * i))
    engine.prewarm(conn, market)        # what the server's 30-second background job does


def pick_market(conn):
    """A real marketplace in central Bengaluru with at least 3 parks within 1.5 km."""
    rows = conn.execute(f"""
        SELECT m.name, ST_X(ST_Transform(m.geom, 4326)) AS lon, ST_Y(ST_Transform(m.geom, 4326)) AS lat,
               (SELECT count(*) FROM osm.osm_places p WHERE 'RELIEF_SPACE' = ANY (p.types) AND p.area_m2 >= 2000
                  AND ST_DWithin(p.geom, m.geom, 1500) AND NOT ST_DWithin(p.geom, m.geom, 400)) AS parks
        FROM osm.osm_places m
        WHERE m.kind = 'marketplace' AND m.name IS NOT NULL
          AND ST_DWithin(m.geom, {pt(77.5946, 12.9716)}, 6000)
        ORDER BY parks DESC, m.geom <-> {pt(77.5946, 12.9716)} LIMIT 1""").fetchone()
    return rows


def add_relief(conn, market, n=3, small_first=False):
    parks = conn.execute(f"""
        SELECT coalesce(p.name, 'Open ground') AS name, p.area_m2, coalesce(p.entrances, 1) AS exits,
               ST_X(ST_Transform(ST_ClosestPoint(p.poly, {pt(*market)}), 4326)) AS lon,
               ST_Y(ST_Transform(ST_ClosestPoint(p.poly, {pt(*market)}), 4326)) AS lat
        FROM osm.osm_places p WHERE 'RELIEF_SPACE' = ANY (p.types) AND p.area_m2 >= 2000 AND p.entrances >= 2
          AND ST_DWithin(p.geom, {pt(*market)}, 1500) AND NOT ST_DWithin(p.geom, {pt(*market)}, 400)
        ORDER BY p.area_m2 DESC LIMIT %s""", (n,)).fetchall()
    out = []
    for i, p in enumerate(parks):
        area = 300 if (small_first and i == 0) else p["area_m2"]
        row = conn.execute(f"""INSERT INTO relief_places (name, area_m2, exits, reviewed, geom)
                               VALUES (%s, %s, %s, false, {pt(p['lon'], p['lat'])}) RETURNING id""",
                           (p["name"], area, max(1, min(p["exits"], 6)))).fetchone()
        out.append({"key": f"admin:{row['id']}", "name": p["name"], "lon": p["lon"], "lat": p["lat"], "area_m2": area})
    return out


def blocked_cells(conn):
    return {r["cell"] for r in conn.execute("SELECT cell FROM crowd_state WHERE level = 'blocked'").fetchall()}


def path_ok(path, start_inside, blocked, centre):
    """No user from outside enters a Blocked cell. Users inside never move towards the centre while
    in the blocked area: their distance from the centre never drops more than 15 m below the furthest
    point they have reached inside it (15 m allows for map geometry)."""
    pts = sample_points(path, 10) if len(path) > 1 else path
    if not start_inside:
        return all(crowd_cell(p) not in blocked for p in pts)
    furthest = -1.0
    for p in pts:
        if crowd_cell(p) not in blocked:
            continue
        d = haversine(p, centre)
        if d < furthest - 15:
            return False
        furthest = max(furthest, d)
    return True


def run_users(conn, market, n, cache, label, current_plans=None):
    blocked = blocked_cells(conn)
    centre = crowd_service.blocked_centre(conn, market)
    results = []
    for i in range(n):
        ang, r = random.uniform(0, 2 * math.pi), random.uniform(0, 260)
        start = offset(market, east_m=r * math.cos(ang), north_m=r * math.sin(ang))
        who = f"sim:{label}:{i}"
        cur = (current_plans or {}).get(i)
        t0 = time.perf_counter()
        plan = engine.escape(conn, who, start, current=cur, night=False, osm_relief=False)
        ms = (time.perf_counter() - t0) * 1000
        inside = plan["inside_blocked"]
        place = plan.get("place")
        c = tuple(plan["blocked_centre"]) if plan.get("blocked_centre") else (centre or market)
        results.append({"i": i, "start": start, "inside": inside, "place": place["key"] if place else None,
                        "choice": place["choice"] if place else None, "path": plan.get("path") or [],
                        "options": plan.get("options", 0),
                        "ok": path_ok(plan.get("path") or [start], inside, blocked, c) if place else True,
                        "ms": ms})
    return results


def share_report(results, relief, conn, crowd_key=None):
    counts = {r["key"]: 0 for r in relief}
    for x in results:
        if x["place"] in counts:
            counts[x["place"]] += 1
    total = sum(counts.values())
    caps = {r["key"]: place_capacity_users(r["area_m2"]) for r in relief}
    suitable = max((x.get("options", 0) for x in results), default=len(relief)) or len(relief)
    limit = max_share(min(suitable, len(relief)))
    over_share = [k for k, c in counts.items() if total and c > math.ceil(limit * total)]
    over_fill = [k for k, c in counts.items() if c > caps[k] and any(counts[o] < caps[o] for o in counts if o != k)]
    return counts, caps, over_share, over_fill


def scenario_6_lane(conn):
    """Synthetic network: a quiet unlit lane (100 m) and a lit main road (110 m) to the same exit, at night."""
    far = (77.70, 13.12)   # a spot with no crowd data, so only the given facts matter
    def edge(i, src, dst, length, highway, lit, lamp):
        return {"id": 10_000_000 + i, "source": src, "target": dst, "length_m": length, "highway": highway, "lit": lit,
                "shops_100m": 0, "shop_300m": True, "help_m": 5000, "lamp_30m": lamp, "lon": far[0], "lat": far[1],
                "d_source": None, "d_target": None, "danger": 0, "broken": 0}
    lane = edge(1, 1, 2, 100, "service", "no", False)
    road = edge(2, 1, 2, 110, "primary", "yes", True)
    both = engine.price_edges(conn, [dict(lane), dict(road)], True, None)
    best = engine.shortest_paths(conn, both, 1, [2])[2]
    lane_only = engine.price_edges(conn, [dict(lane)], True, None)
    forced = engine.shortest_paths(conn, lane_only, 1, [2])[2]
    return {"lane_cost": round(both[0]["cost"], 1), "road_cost": round(both[1]["cost"], 1),
            "chosen_with_both": "main road" if best[0][1] == road["id"] else "lane",
            "chosen_when_lane_is_only_way": "lane" if forced and forced[0][1] == lane["id"] else "none"}


def main(n_users: int):
    if "haven_test" not in TEST_DATABASE_URL:
        sys.exit("Simulations write test data and must run on the test database.")
    OUT.mkdir(parents=True, exist_ok=True)
    report = {"scenarios": [], "generated": time.strftime("%Y-%m-%d %H:%M")}
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True, row_factory=dict_row) as conn:
        if not conn.execute("SELECT count(*) AS n FROM osm.walk_edges").fetchone()["n"]:
            sys.exit("Load OSM data into the test database first (scripts/load_osm.py --database-url ...).")
        reset(conn)
        engine._NETWORK_CACHE.clear()
        m = pick_market(conn)
        market = (m["lon"], m["lat"])
        print(f"market: {m['name']} ({m['parks']} parks within 1.5 km)")

        # ---- 1. 1,000 users, 3 relief places
        block_market(conn, market)
        relief = add_relief(conn, market, 3)
        cache = {}
        res = run_users(conn, market, n_users, cache, "s1")
        counts, caps, over_share, over_fill = share_report(res, relief, conn)
        times = sorted(x["ms"] for x in res)
        s1 = {"name": f"1. {n_users} users leave a Blocked market, 3 relief places",
              "users": n_users, "counts": counts, "capacity": caps,
              "entered_blocked_from_outside": sum(1 for x in res if not x["inside"] and not x["ok"]),
              "inside_paths_not_moving_away": sum(1 for x in res if x["inside"] and not x["ok"]),
              "over_share": over_share, "over_fill_while_room_elsewhere": over_fill,
              "max_share": round(max(counts.values()) / max(1, sum(counts.values())), 3),
              "suitable_places": max(x["options"] for x in res),
              "p50_ms": round(times[len(times) // 2]), "p95_ms": round(times[int(len(times) * 0.95) - 1]),
              "first_user_ms": round(res[0]["ms"]),
              "no_place": sum(1 for x in res if not x["place"])}
        s1["pass"] = (s1["entered_blocked_from_outside"] == 0 and s1["inside_paths_not_moving_away"] == 0
                      and not over_share and not over_fill)
        report["scenarios"].append(s1)
        print(json.dumps({k: v for k, v in s1.items() if k != "capacity"}, default=str))
        viz = {"market": market, "relief": relief, "blocked": [cell_boundary(c) for c in blocked_cells(conn)],
               "paths": [x["path"][::3] for x in res[:: max(1, n_users // 150)] if x["path"]]}

        # ---- 2. one relief place filling up
        reset(conn); block_market(conn, market)
        relief2 = add_relief(conn, market, 3, small_first=True)
        res2 = run_users(conn, market, max(200, n_users // 3), {}, "s2")
        counts2, caps2, over2, fill2 = share_report(res2, relief2, conn)
        s2 = {"name": "2. One relief place is small and fills up", "counts": counts2, "capacity": caps2,
              "over_fill_while_room_elsewhere": fill2,
              "note": "Once the small place is 80% full it gets nobody else; the share limit then applies to the places with room.",
              "small_place_used": counts2[relief2[0]["key"]], "small_place_capacity": caps2[relief2[0]["key"]]}
        s2["pass"] = not fill2 and counts2[relief2[0]["key"]] <= caps2[relief2[0]["key"]]
        report["scenarios"].append(s2)
        print(json.dumps(s2, default=str))

        # ---- 3. best path becomes Blocked halfway
        reset(conn); block_market(conn, market)
        relief3 = add_relief(conn, market, 3)
        half = max(100, n_users // 4)
        first = run_users(conn, market, half, {}, "s3a")
        busiest = max(relief3, key=lambda r: sum(1 for x in first if x["place"] == r["key"]))
        paths = [x["path"] for x in first if x["place"] == busiest["key"] and len(x["path"]) > 6]
        mid = paths[0][len(paths[0]) * 2 // 3]
        for i, u in enumerate(users(conn, 3)):
            from app.services import reports
            reports.crowd_report(conn, u, "cant_move", offset(mid, north_m=10 * i), offset(mid, north_m=10 * i))
        newly_blocked = blocked_cells(conn)
        plans = {x["i"]: {"place_key": x["place"], "choice": x["choice"]} for x in first if x["place"]}
        recheck = run_users(conn, market, half, {}, "s3a", current_plans=plans)   # same people, recheck
        crossing = sum(1 for x in recheck if x["path"] and not x["inside"]
                       and any(crowd_cell(p) in newly_blocked for p in sample_points(x["path"], 10)))
        switched = sum(1 for a, b in zip(first, recheck) if a["place"] != b["place"])
        s3 = {"name": "3. The busiest path becomes Blocked halfway; everyone rechecks",
              "blocked_point": mid, "rechecked": len(recheck), "switched_place": switched,
              "paths_now_entering_blocked_from_outside": crossing}
        s3["pass"] = crossing == 0
        report["scenarios"].append(s3)
        print(json.dumps(s3, default=str))

        # ---- 4. no relief place available
        conn.execute("UPDATE relief_places SET closed = true")
        res4 = engine.escape(conn, "sim:s4", market, night=False, osm_relief=False)
        s4 = {"name": "4. No relief place available", "place": res4.get("place"), "message": res4["message"],
              "edge_of_crowd_given": res4.get("edge_of_crowd") is not None, "emergency_number": res4["emergency_number"]}
        s4["pass"] = res4.get("place") is None and "112" in res4["message"]
        report["scenarios"].append(s4)
        print(json.dumps(s4, default=str))

        # ---- 5. network lost halfway: venue info saved on the phone beforehand
        v = conn.execute(f"INSERT INTO venues (name, kind, radius_m, geom) VALUES (%s, 'market', 300, {pt(*market)}) RETURNING id",
                         (m["name"],)).fetchone()
        conn.execute(f"INSERT INTO venue_exits (venue_id, name, geom) VALUES (%s, 'North gate', {pt(*offset(market, north_m=120))})", (v["id"],))
        conn.execute("UPDATE relief_places SET closed = false")
        saved = misc.venues_near(conn, *offset(market, east_m=600))
        s5 = {"name": "5. Network lost halfway: saved venue information", "venues_saved": len(saved),
              "exits_saved": sum(len(x["exits"]) for x in saved), "relief_saved": sum(len(x["relief_places"]) for x in saved),
              "note": "The app stores this within 1 km of a venue and shows it marked 'Saved information, not live'."}
        s5["pass"] = s5["exits_saved"] >= 1 and s5["relief_saved"] >= 1
        report["scenarios"].append(s5)
        print(json.dumps(s5, default=str))

        # ---- 6. quiet RED lane at night
        s6 = {"name": "6. Quiet unlit lane vs lit main road, at night", **scenario_6_lane(conn)}
        s6["pass"] = s6["chosen_with_both"] == "main road" and s6["chosen_when_lane_is_only_way"] == "lane"
        report["scenarios"].append(s6)
        print(json.dumps(s6, default=str))

        reset(conn)
    report["all_pass"] = all(s["pass"] for s in report["scenarios"])
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (OUT / "report.html").write_text(render_html(report, viz), encoding="utf-8")
    print("ALL PASS" if report["all_pass"] else "SOME CHECKS FAILED", "->", OUT / "report.html")


def render_html(report, viz) -> str:
    data = json.dumps({"report": report, "viz": viz}, default=str)
    return """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Haven crowd escape simulations</title>
<style>
body{margin:0;background:#0a0a0c;color:#ececef;font:14px/1.5 'Segoe UI',system-ui,sans-serif}
main{max-width:1200px;margin:0 auto;padding:24px}h1{font-weight:400;text-transform:uppercase;letter-spacing:-.02em}
.grid{display:grid;grid-template-columns:1.2fr 1fr;gap:16px}.card{border:1px solid #2a2a30;background:#111113;padding:16px}
svg{width:100%;height:auto;background:#0f1012;border:1px solid #2a2a30}
.pass{color:#4aa874}.fail{color:#e0473b}code{font-family:Consolas,monospace;font-size:12px;color:#a2a2ab}
table{border-collapse:collapse;width:100%}td{padding:4px 6px;border-top:1px solid #222;vertical-align:top}
.mono{font-family:Consolas,monospace;font-size:11px;text-transform:uppercase;color:#a2a2ab;letter-spacing:.04em}
</style></head><body><main>
<div class="mono">Haven / Phase 8 / crowd escape simulations</div>
<h1>Leaving a blocked market</h1>
<p>Each dot is a simulated person walking from inside or beside the blocked area (red) to one of the relief places (green squares), on the real Bengaluru walking network. Paths are computed by the same engine the app uses.</p>
<div class="grid"><div class="card"><svg id="map" viewBox="0 0 800 640"></svg><p class="mono" id="clock"></p></div>
<div class="card" id="results"></div></div></main>
<script>
const D = __DATA__;
const svg = document.getElementById('map'), V = D.viz;
const all = [V.market, ...V.relief.map(r=>[r.lon,r.lat]), ...V.paths.flat(), ...V.blocked.flat()];
const xs = all.map(p=>p[0]), ys = all.map(p=>p[1]);
const x0=Math.min(...xs), x1=Math.max(...xs), y0=Math.min(...ys), y1=Math.max(...ys);
const k = Math.min(760/(x1-x0), 600/(y1-y0));
const X = p => 20 + (p[0]-x0)*k, Y = p => 620 - (p[1]-y0)*k;
const NS='http://www.w3.org/2000/svg';
const add=(t,a)=>{const e=document.createElementNS(NS,t);for(const[k2,v]of Object.entries(a))e.setAttribute(k2,v);svg.appendChild(e);return e};
V.blocked.forEach(c=>add('polygon',{points:c.map(p=>X(p)+','+Y(p)).join(' '),fill:'rgba(224,71,59,.35)',stroke:'#e0473b'}));
V.paths.forEach(p=>add('polyline',{points:p.map(q=>X(q)+','+Y(q)).join(' '),fill:'none',stroke:'rgba(122,165,255,.18)','stroke-width':1}));
V.relief.forEach(r=>{add('rect',{x:X([r.lon,r.lat])-7,y:Y([r.lon,r.lat])-7,width:14,height:14,fill:'#4aa874'});
  add('text',{x:X([r.lon,r.lat])+10,y:Y([r.lon,r.lat])+4,fill:'#a2a2ab','font-size':11}).textContent=r.name});
const dots = V.paths.map(p=>({p, el:add('circle',{r:3,fill:'#ececef'}), len:p.length}));
let t=0; function step(){ t=(t+0.004)%1.15; const f=Math.min(1,t);
  dots.forEach(d=>{const i=Math.min(d.len-1,Math.floor(f*(d.len-1)));d.el.setAttribute('cx',X(d.p[i]));d.el.setAttribute('cy',Y(d.p[i]))});
  document.getElementById('clock').textContent = f<1 ? 'walking out… '+Math.round(f*100)+'%' : 'everyone has reached a relief place';
  requestAnimationFrame(step)} step();
const R = D.report; let h = `<div class="mono">Generated ${R.generated}</div><h2 class="${R.all_pass?'pass':'fail'}">${R.all_pass?'All checks pass':'Some checks failed'}</h2><table>`;
R.scenarios.forEach(s=>{ h += `<tr><td class="${s.pass?'pass':'fail'}">${s.pass?'PASS':'FAIL'}</td><td><strong>${s.name}</strong><br><code>${
  Object.entries(s).filter(([k])=>!['name','pass'].includes(k)).map(([k,v])=>k+': '+JSON.stringify(v)).join('<br>')}</code></td></tr>`});
document.getElementById('results').innerHTML = h + '</table>';
</script></body></html>""".replace("__DATA__", data)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, default=1000)
    main(ap.parse_args().users)
