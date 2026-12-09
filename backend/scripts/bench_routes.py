"""Route speed and sanity check (Phase 3 DONE WHEN: 20 real trips; Phase 10 DONE WHEN: 95 of 100 within 1.5 s).

Runs against the live API. 4G is approximated by adding a typical round-trip time per request
(default 150 ms, see --rtt-ms) to the time measured on this machine.

Usage:  python scripts/bench_routes.py [--n 100] [--rtt-ms 150]
"""
import argparse
import json
import math
import random
import statistics
import time

import httpx

API = "http://127.0.0.1:8000"

# Real Bengaluru places for the 20 named trips (lon, lat)
PLACES = {
    "MG Road metro": (77.6076, 12.9757), "Koramangala 5th Block": (77.6186, 12.9348),
    "Majestic bus station": (77.5713, 12.9766), "Lalbagh west gate": (77.5800, 12.9500),
    "Indiranagar 100 Ft Rd": (77.6408, 12.9784), "Cubbon Park": (77.5946, 12.9763),
    "Malleshwaram 8th Cross": (77.5703, 13.0035), "Jayanagar 4th Block": (77.5838, 12.9250),
    "Shivajinagar bus stand": (77.6045, 12.9857), "Frazer Town": (77.6135, 12.9968),
    "Basavanagudi Bull Temple": (77.5683, 12.9425), "Richmond Circle": (77.5966, 12.9634),
    "Ulsoor Lake": (77.6195, 12.9822), "Rajajinagar": (77.5530, 12.9910), "Domlur": (77.6387, 12.9610),
}
TRIPS = [
    ("MG Road metro", "Koramangala 5th Block", "walk"), ("Majestic bus station", "Lalbagh west gate", "two_wheeler"),
    ("Indiranagar 100 Ft Rd", "Cubbon Park", "drive"), ("Malleshwaram 8th Cross", "Majestic bus station", "walk"),
    ("Jayanagar 4th Block", "Basavanagudi Bull Temple", "walk"), ("Shivajinagar bus stand", "Frazer Town", "walk"),
    ("Richmond Circle", "Ulsoor Lake", "two_wheeler"), ("Rajajinagar", "Malleshwaram 8th Cross", "drive"),
    ("Domlur", "Indiranagar 100 Ft Rd", "walk"), ("Cubbon Park", "Richmond Circle", "walk"),
    ("Koramangala 5th Block", "Domlur", "two_wheeler"), ("Lalbagh west gate", "Jayanagar 4th Block", "walk"),
    ("Frazer Town", "Ulsoor Lake", "walk"), ("Majestic bus station", "MG Road metro", "drive"),
    ("Basavanagudi Bull Temple", "Lalbagh west gate", "walk"), ("Ulsoor Lake", "Shivajinagar bus stand", "two_wheeler"),
    ("Malleshwaram 8th Cross", "Rajajinagar", "walk"), ("Indiranagar 100 Ft Rd", "Koramangala 5th Block", "drive"),
    ("Richmond Circle", "Cubbon Park", "walk"), ("Domlur", "MG Road metro", "two_wheeler"),
]


def straight(a, b):
    k = math.cos(math.radians((a[1] + b[1]) / 2))
    return math.hypot((b[0] - a[0]) * 111_320 * k, (b[1] - a[1]) * 110_574)


def main(n: int, rtt_ms: int):
    c = httpx.Client(timeout=30, trust_env=False)
    print("20 named trips (sanity: route length / straight line between 1.0 and 2.2; walking 3-6 km/h):")
    sane = 0
    for a, b, mode in TRIPS:
        o, d = PLACES[a], PLACES[b]
        r = c.post(f"{API}/v1/routes", json={"origin": o, "destination": d, "mode": mode}).json()
        best = min(r["routes"], key=lambda x: x["distance_m"])
        ratio = best["distance_m"] / straight(o, d)
        kmh = best["distance_m"] / 1000 / (best["duration_s"] / 3600)
        ok = 1.0 <= ratio <= 2.2 and (mode != "walk" or 3 <= kmh <= 6)
        sane += ok
        print(f"  {'ok ' if ok else 'CHECK'} {a} -> {b} ({mode}): {len(r['routes'])} routes, "
              f"{best['distance_m'] / 1000:.1f} km, x{ratio:.2f} straight line, {kmh:.0f} km/h")
    print(f"  {sane}/20 look sensible by these rules (a person who knows the city should still look at them)\n")

    random.seed(5)
    w, s, e, nn = 77.50, 12.90, 77.70, 13.05
    times, score_times = [], []
    for _ in range(n):
        o = (random.uniform(w, e), random.uniform(s, nn))
        d = (o[0] + random.uniform(-0.03, 0.03), o[1] + random.uniform(-0.03, 0.03))
        mode = random.choice(["walk", "walk", "two_wheeler", "drive"])
        t0 = time.perf_counter()
        r = c.post(f"{API}/v1/routes", json={"origin": o, "destination": d, "mode": mode})
        t1 = time.perf_counter()
        if r.status_code != 200:
            times.append(None)
            continue
        c.get(f"{API}/v1/routes/{r.json()['id']}/scores")
        t2 = time.perf_counter()
        times.append((t1 - t0) * 1000 + rtt_ms)
        score_times.append((t2 - t0) * 1000 + 2 * rtt_ms)
    ok = [t for t in times if t is not None]
    within = sum(1 for t in ok if t <= 1500)
    print(f"{n} random searches: {len(ok)} returned routes ({n - len(ok)} had no route, e.g. a point off the road network)")
    print(f"  routes on screen within 1.5 s (incl. {rtt_ms} ms 4G round trip): {within}/{len(ok)}"
          f"  | median {statistics.median(ok):.0f} ms, 95th {sorted(ok)[int(len(ok) * .95) - 1]:.0f} ms")
    print(f"  colours on screen: median {statistics.median(score_times):.0f} ms, "
          f"95th {sorted(score_times)[int(len(score_times) * .95) - 1]:.0f} ms")
    print(json.dumps({"named_sensible": sane, "within_1_5s": within, "searched": len(ok)}))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--rtt-ms", type=int, default=150)
    a = ap.parse_args()
    main(a.n, a.rtt_ms)
