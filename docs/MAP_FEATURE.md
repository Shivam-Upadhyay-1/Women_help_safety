# Haven map feature

Built from `map_feature_workflow.txt` (build order) and `map_feature_working.txt` (scoring).
Launch city: **Bengaluru**. Routing: **OpenStreetMap + GraphHopper** (no Google, task 3.6).
App: the existing **React web app** (owner decision, not Flutter).

All weights and limits live in [`config/map_settings.json`](../config/map_settings.json). Nothing is hard-coded.

## Run it

You need the three servers below. First-time setup is under "Install from scratch".

```powershell
# 1. Database (portable PostgreSQL 17 + PostGIS 3.7 + pgRouting 4.0 + h3, in E:\tools)
E:\tools\pgsql\bin\pg_ctl.exe -D E:\tools\pgdata -l E:\tools\pg.log start

# 2. Route engine (GraphHopper 11.1, imports the city graph on first start)
backend\.venv\Scripts\python.exe backend\scripts\run_graphhopper.py

# 3. API  (--no-access-log: the access log would record search text and coordinates)
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8000 --no-access-log

# 4. Web app: the built, minified site (fast; use this for demos)
npm --prefix frontend run serve      # http://localhost:4173  ->  Safe Map
#    or the development server, which reloads on code changes but is much heavier:
npm --prefix frontend run dev        # http://localhost:5173
```

Map tiles, fonts and icons come from `data/tile-cache` through the API (`/v1/tiles/...`), not from the
public tile server, which took up to 12 s per tile on this connection. Fill the cache once for the whole
city (about 1,570 tiles, 39 MB, 3–4 minutes); anything missing is fetched and kept on first view:

```powershell
backend\.venv\Scripts\python.exe backend\scripts\cache_tiles.py
```

Sign-in codes and location emails are written to the API log while `EMAIL_MODE=log` (the default).
Set `EMAIL_MODE=smtp` plus `ALERT_SENDER_EMAIL` / `ALERT_APP_PASSWORD` in `.env` to send real email.
Make someone an admin by adding their email to `ADMIN_EMAILS` in `.env`.

### Install from scratch

1. Python packages: `python -m venv backend\.venv` then `backend\.venv\Scripts\pip install -r backend\requirements.txt`.
2. PostgreSQL 17 binaries zip (EnterpriseDB) and the PostGIS bundle for pg17 (download.osgeo.org) into one folder;
   `initdb`, add the settings at the end of `E:\tools\pgdata\postgresql.conf` (port 5433), create role `haven`,
   databases `haven` and `haven_test`, and as superuser `CREATE EXTENSION postgis, pgrouting, h3, h3_postgis` in both.
3. `psql -f backend/sql/schema.sql` in both databases.
4. OSM data. Haven covers the areas in `config/map_settings.json` → `areas` (now Bengaluru and Haryana,
   centred on Gurugram). For each, download its state extract from download.openstreetmap.fr, clip it, merge
   the clips into one file, and load that:
   ```
   python backend/scripts/clip_city.py karnataka-latest.osm.pbf data/osm/bengaluru.osm.pbf bengaluru
   python backend/scripts/clip_city.py haryana-latest.osm.pbf data/osm/haryana.osm.pbf haryana
   python backend/scripts/merge_osm.py data/osm/haven_areas.osm.pbf data/osm/bengaluru.osm.pbf data/osm/haryana.osm.pbf
   python backend/scripts/load_osm.py data/osm/haven_areas.osm.pbf      # add --database-url <test url> for tests
   ```
   GraphHopper reads `data/osm/haven_areas.osm.pbf` (heap 1.5 GB by default for both areas). To add an area,
   add it to `areas` (bbox, centre, extract URL, and a `detail_bbox` city whose tiles are cached in full).
   Map tiles: `cache_tiles.py` caches every area at zoom 0–12 and each `detail_bbox` at 13–14.
5. GraphHopper 11.1 jar from GitHub releases; Java 17+.
6. As superuser, `CREATE EXTENSION pg_trgm` in both databases (fast name search); `schema.sql` does this too.

Weekly refresh: `python backend/scripts/refresh_osm.py` (schedule command in the file). It loads into a
separate schema, refuses a load with 20% fewer places or paths, and swaps only if every check passes.

## What was built, by phase

| Phase | Result |
|---|---|
| 0 Setup | Settings file; daily usage counter checked **before** every outside call; route-provider interface (`get_routes`) so Google can be added later without touching scoring. |
| 1 Data | Bengaluru: 28,986 places, 338,755 walkable path segments, 9,064 lamps / lit roads. Nearby-place lookup for 100 points: **36 ms**. Failed refresh leaves live data untouched (tested with a tiny and a corrupt file). Admin page for venues, exits, relief places, events, block/clear. |
| 2 Map | MapLibre on OpenFreeMap tiles; country and state border layers removed; "© OpenStreetMap contributors" shown; locked to Bengaluru; search (own OSM data, then Photon); long-press markers saved per account. Location asked only when needed; "Pick on map" if refused. |
| 3 Routes | Walk, two-wheeler, drive; up to 4 alternatives; routes drawn at once; live position on the route with an off-route warning; "Open in Google Maps" link (no turn-by-turn, per the terms caution). |
| 4 Scoring | Five-factor point score every 200 m; route score 70/30; Safest within 1.5× of Shortest; WHITE kept visible; confidence; safe places near me. **Tests 1–6 pass.** Scoring **50–80 ms** median. |
| 5 Results | Shortest / Best / Safest with colour **and** word, distance, time, confidence and reasons. Wording never says "safe route". |
| 6 Reports | Email sign-in (owner decision); one-tap crowd report; danger and broken-light reports; "Did you feel safe?" after a trip, saved only on streets the GPS track passed. All limits enforced on the server. |
| 7 Crowds | Cell levels from reports (20 min), official instructions, weak signals (app users with consent, events). Expired reports become Unknown, never Normal. **Test 9 passes.** Third valid report blocks the area immediately (well under 10 s). |
| 8 Escape | Own engine on pgRouting with the doc's path cost; inside rule; splitting 40% / 60% / 80% fill; recheck every 30 s with the 15-point rule; venue exits saved for offline use. **Tests 7 and 8 pass.** Simulations below. |
| 9 Sharing / SOS | Share with chosen contacts, 1 h default, 24 h max; permission checked inside the database query; stop deletes the position; SOS emails every contact and alerts those with the app; 112 always one tap. |
| 10 Speed / failures | Route engine down → clear message, markers and crowd map still work; database down → routes still shown, all WHITE; no GPS → pick on map; no internet → saved venue info and 112. |

Automated tests: `backend\.venv\Scripts\python -m pytest` in `backend/` (38 tests: worked examples 1–9, the Phase 0, 6, 7, 9 and 10 DONE WHEN items, Cases A and B, route alerts and safe places on real data; test database only).

## Speed (measured on this laptop: 4 cores, 4 GB RAM)

| Step | Before | After | What changed |
|---|---|---|---|
| Map ready after opening Safe Map | often never (waited on every tile; one tile took 12 s) | 0.57 s first time, 0.03 s after | local tile cache; draw once the style is read, not after every tile; map workers started when the app loads; map page kept alive when you switch pages |
| Search results shown | 3–4 s | about 0.25 s for places and streets; address results added after 1–2 s | local search split from the outside address service; trigram indexes; new street-name table (12,753 streets); one reused connection to the address service and a result cache |
| Routes drawn / coloured | 1.3 s / 1.8 s | 0.5 s / 1.0 s | (the route engine was already warm in the "after" test) |
| JavaScript sent to the browser | 4.2 MB (dev server) | 1.3 MB, 381 KB compressed | `npm run serve` builds the minified site |

The public tile server is still used to fill the cache, and as a fallback if the API cannot serve the style.

## Crowd escape simulations (task 8.9)

`python backend/scripts/simulate_crowd.py --users 1000` (test database only). Opens nothing; writes
[`data/simulations/report.html`](../data/simulations/report.html), an animated map of people walking out of the blocked
market, with every check listed. **Please open it and watch it**: the workflow requires the owner to have seen the simulations.

Last run (1,000 people, Johnson Market, Bengaluru):

| Scenario | Result |
|---|---|
| 1. 1,000 people leave a Blocked market, 3 relief places | **Pass.** Split 399 / 378 / 223 (largest share 39.9%, limit 40%). 0 people from outside entered the blocked area; 0 people inside moved towards its centre. Escape path: median 233 ms, 95th percentile 680 ms, first person 679 ms. |
| 2. One relief place fills up | **Pass.** The small place took exactly its capacity (24 app users = 80% full), then nobody more. |
| 3. The busiest path becomes Blocked halfway | **Pass.** All 250 people rechecked; 0 paths enter the new blocked area. People kept their place but took another way (the plan does not flip). |
| 4. No relief place available | **Pass.** Says so, shows the edge of the crowd, staff instructions and 112. |
| 5. Network lost halfway | **Pass.** Venue exit and 3 relief places saved on the phone, shown as "Saved information, not live". |
| 6. Quiet unlit lane vs lit main road, at night | **Pass.** Lane cost 404, main road 374: the main road is used; the lane only when it is the only way out. |

Three faults were found by the first trial run and fixed before this run: path segments that clipped a blocked cell
were not treated as blocked; a straight segment could pass through the centre while both ends looked "further away";
and a nearest path point could be a dead end. The engine now checks every cell a segment touches, the closest approach
of each segment to the centre, and the four nearest path points.

Route speed (`scripts/bench_routes.py`, 100 random Bengaluru searches, 150 ms added for a 4G round trip):
**100 of 100** showed routes within 1.5 s (median 204 ms, 95th percentile 354 ms); safety colours median 470 ms, 95th 702 ms.
20 named trips: 19 pass the automatic sanity rules; the 20th (Ulsoor Lake to Shivajinagar) starts from a point in the lake,
so the route begins at the nearest road and looks shorter than the straight line. It is not a bad route.

## Owner checklist: what still needs a person

- [ ] **Watch the simulations** (`data/simulations/report.html`).
- [ ] **10 random places match reality** (Phase 1): the list is in the build log; check each link.
- [ ] **20 real trips look sensible** (Phase 3): `python backend/scripts/bench_routes.py` prints them; someone who knows
      Bengaluru should look at the routes on the map.
- [ ] **Police or venue staff review exits and relief places** before relying on them (they show "Not checked by local staff" until then).
- [ ] **Google's terms** (question 0.2d) only matter if Google is added later.
- [ ] **Privacy policy and terms** before any public launch (DPDP: most duties start 13 May 2027).
- [ ] **Hosting**: a paid PostgreSQL with PostGIS + pgRouting (free tiers sleep, which the workflow forbids for launch).

## Known limits and deviations (please read)

- **Web, not Android.** Browsers stop sending location when the phone locks. While sharing, the page keeps the screen on
  and viewers see "last updated N min ago", but "sharing works with the phone locked" (Phase 9) cannot pass on the web.
- **No live traffic.** GraphHopper on OSM has none, so drive and two-wheeler times are optimistic (6.2 km in 8 min).
- **Shop hours are not live.** OSM lists hours for few shops; others use the doc's 10 am–9 pm assumption. They count as
  "probably open", never "confirmed open", so confidence tops out at Medium until a live source (e.g. Google) is added.
- **Email accounts** are easier to create in bulk than phone numbers, so the limits on fake reports are weaker than the doc assumes.
- **OSM coverage**: ~1,100 "hospitals" in Bengaluru include many small clinics, so "help nearby" is generous. Parks mapped
  as multipolygon relations are not loaded. A relief space's "ways out" are estimated from paths crossing its edge until an admin sets them.
- **overpass-api.de refused this connection** ("permanently banned"), so data comes from the openstreetmap.fr Karnataka extract instead.
- The documents' caps for Google (drive/walk/two-wheeler/shop hours) are kept in settings for when Google is added; GraphHopper uses `route_requests`.

## Security check (task 11.2)

- **Keys:** none in the code; database password and session secret only in `.env` (git-ignored). Login codes and session
  tokens are stored as HMAC hashes. Codes expire in 10 minutes, 5 attempts.
- **Permissions:** location sharing, markers and contacts are filtered by owner inside each SQL query; admin endpoints
  return 403 to non-admins (tested); reporters are never returned by any endpoint (tested).
- **Rate limits:** sign-in, reports and SOS per IP; report limits (200 m, 10 min per place, half weight for new accounts) on the server.
- **Before going public:** put the API behind HTTPS; the per-IP limiter is in memory and needs `X-Forwarded-For` handling
  behind a proxy; the session token is in `localStorage` (consider an HttpOnly cookie); use `EMAIL_MODE=smtp` (log mode
  writes codes and email addresses to the server log).
