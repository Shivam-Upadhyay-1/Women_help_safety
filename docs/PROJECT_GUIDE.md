# Haven: project guide

What Haven is, what was built, how each feature works, and how to set it up from a fresh clone.
Deeper detail per feature: [MAP_FEATURE.md](MAP_FEATURE.md), [COMPANION.md](COMPANION.md),
[gateway_phone/README.md](../gateway_phone/README.md).

---

## 1. The idea

Women in Indian cities face specific risks moving around: isolated or unlit streets, dangerous crowds, being
followed, and not being able to call for help quickly. Most safety apps only send an SOS. Haven covers the whole
trip:

- **Before:** choose the better-lit, busier route, and see staffed places you can wait in.
- **During:** people you trust follow you live on a map; crowds are reported and avoided.
- **In an emergency:** one tap alerts your circle by email, in-app alert, SMS and phone call, shares your live
  position and route, and a companion chatbot tells you what to do next.

Areas covered today: **Bengaluru** and **Haryana, centred on Gurugram**.

---

## 2. What was built

| Feature | State |
|---|---|
| Safety map (search, routes, safety scoring, nearby places, reports, crowds, crowd escape) | Built, tested |
| Accounts (email code sign-in, per-tab sessions) and trusted circle | Built, tested |
| SOS alerts: email, in-app, SMS and calls through a gateway phone | Built, tested on a real phone |
| Live location sharing with trails and the Live page | Built, tested |
| Companion chatbot (safety guidance search, normal and SOS modes, actions) | Built, tested with the real AI service |
| Second area: Haryana / Gurugram | Built, tested |
| Test profiles for quick manual testing | Built |
| Site check: bug fixes and security scan | Done |
| Overview page: project purpose, hover/tap/entrance animations | Done |

Automated tests: **162 passed** (`backend/tests`, on the test database only). The changes made after that run
(Overview text and animations) are frontend-only.

The Overview's stat tiles, the Monitoring page and the Activity page still show sample data.

---

## 3. How each feature works

### 3.1 Safety map (page: Safe Map)

**Map.** MapLibre draws OpenFreeMap vector tiles. Tiles, fonts and icons are cached on disk (`data/tile-cache`) and
served by the API at `/v1/tiles/...`, because the public tile server was too slow (up to 12 s per tile). The map
is limited to the covered areas; a switch at the top flies between Bengaluru and Gurugram, and the area follows your
position.

**Search.** Haven's own place and street tables first (fast, using trigram indexes), then the Photon address
service for anything not found (neighbourhood names such as "Cyber Hub" come from Photon).

**Routes.** A self-hosted GraphHopper engine (OpenStreetMap, no Google) gives up to 4 walking, two-wheeler or
driving routes. Each route is scored:

- Every 200 m, a point scores five factors: lighting, people (shops, places open at that hour), help nearby
  (police, hospitals), road type, and ratings from other users.
- A route's score combines its average and its worst stretch (70 / 30).
- Routes are labelled **Shortest / Best / Safest**, with colour and a word, distance, time, confidence and
  reasons. Safest must be within 1.5× the shortest. Too little data shows "Not enough data" (white) instead of
  guessing. The wording never says "safe route".

**Nearby places.** Staffed, open places (police, hospitals, petrol pumps, shops open now) within 1.5 km,
deduplicated (same name and kind within 150 m counts once).

**Reports.** Signed-in users can report a crowd (one tap), danger or a broken light, and answer "Did you feel safe?"
after a trip. The server enforces all limits (distance, one per place per 10 minutes, half weight for new
accounts).

**Crowds.** The city is divided into H3 cells. Reports from the last 20 minutes, admin instructions and weak signals
(consenting users, events) set each cell's level. Old reports become "Unknown", never "Normal". A third valid
"can't move" report blocks the area at once.

**Crowd escape.** Inside a blocked area, Haven's own engine (pgRouting) finds a way out: it never goes towards the
centre and never enters a blocked cell. It spreads people across relief places (no place over 40 %) and rechecks
every 30 s. Simulated with 1,000 people (`backend/scripts/simulate_crowd.py`). If you are already within 40 m of an
open space, the plan says so instead of moving you.

**Failure handling.** Route engine down → clear message, map still works. Database down → routes still shown,
uncoloured. No GPS → pick a point on the map. No internet → saved venue information and 112.

### 3.2 Accounts and the trusted circle (pages: sign-in, Trusted circle, Settings)

- **Sign-in by email code.** Codes expire in 10 minutes, 5 attempts. Codes and session tokens are stored only as
  HMAC hashes. In development (`EMAIL_MODE=log`) the code is printed in the API log instead of emailed.
- **One session per browser tab.** Each tab keeps its own session, so two accounts can be open in two tabs. A new
  tab starts from the last account used, then gets its own session (`POST /v1/auth/session`). Signing out in one
  tab ends only that tab's session.
- **Trusted circle.** Contacts by email, with an optional 10-digit Indian mobile for SMS and calls. Removing a
  contact also removes their access to your live location.
- **Admins** (emails in `ADMIN_EMAILS`) get the Admin page: venues, exits, relief places, events, block/clear an
  area, review reports.

### 3.3 SOS alerts (page: Emergency; SOS button top right)

1. Press SOS. After a 5-second countdown, every contact gets an **email** and an **in-app alert**, and your
   **live location and route** are shared with them for 7 days.
2. Contacts with a phone number get an **SMS** with the time and a map link, then a **phone call**, one at a time,
   45 seconds apart.
3. SMS and calls go through a **spare Android phone** (the gateway) running `gateway_phone/gateway.py` in Termux. It
   connects to the API over a WebSocket with a shared token and takes one job at a time. It finds the laptop again
   by itself when the Wi-Fi changes (last address → UDP beacon on port 47321 → network scan).
4. The Emergency page shows what really happened per person: Sent, Called, Failed or Not possible. "Called" means
   dialling started, never that someone answered.
5. "I'm safe, end alert" cancels waiting calls and texts "safe now" to everyone who got the SMS.

Numbers come only from your saved contacts. If the gateway phone is offline, jobs wait 10 minutes and then show
"Not sent"; email and 112 still work.

### 3.4 Live location sharing (page: Live)

- Choose contacts and a duration (1 h default, 24 h maximum). Your position is sent every 5 seconds.
- Viewers must have a Haven account and be in your circle; permission is checked inside each database query.
- Viewers see your position, your **trail** (points less accurate than 50 m are dropped; long trails are simplified)
  and, during a trip, your destination and route. A position older than 2 minutes shows "last updated N min ago".
- **During an SOS** sharing starts automatically with the route, and a trip started during the SOS updates the
  shared route. Normal sharing is refused while an SOS share is running.
- **Retention:** a normal share's live data is deleted when it stops; the owner keeps a record of the route and
  places visited, with date and time, for 30 days. SOS viewers keep access for 7 days.

### 3.5 Companion chatbot (page: Companion; compact version on the Emergency page)

- **Guidance search.** 32 safety guidance entries in `backend/knowledge/*.md` (being followed, crowds, transport,
  night, medical, after an assault, helplines and more) are stored with embeddings in one table,
  `companion_docs`, together with each user's own notes ("remember that I take the 9 pm bus"). Embeddings come from
  `all-MiniLM-L6-v2`, run in plain numpy (no torch, about 0.1 s per message). Each entry also lists example
  questions (`asks:`), so "people are pushing and I can't breathe" finds the crowd-crush entry.
- **Two modes**:
  - **Normal:** your notes, relevant guidance, a short status line and the last 8 turns; a full, friendly answer.
  - **SOS** (an alert is active, or the message sounds like danger, and for 15 minutes after): live status first
    (alert time, who was told, position, crowd, nearest places P1–P3), emergency guidance only, the last 4 turns, at
    most 70 words with numbered steps and one check-in question.
- **Actions.** Done directly: check in, suggest places, open the walking route to a place, open a page, remember or
  forget a note. **Need your tap** (the bot can only offer a button): Start SOS, Call my trusted circle, I'm safe,
  end alert, Share my location.
- **AI service:** Groq, model `openai/gpt-oss-120b`. A key router (`backend/app/companion/keys.py`) rotates
  several keys: a rate-limited key rests for the time Groq gives, a refused key is set aside for an hour, and if
  every key is resting it waits up to 10 s. Keys appear in logs only as their last 4 characters.
- **Without the AI service** (no key, limit, no internet) a built-in script answers: in SOS mode with the best
  guidance, the nearest place, 112 and the same buttons.
- **Rules it follows:** replies in the language of your latest message, never says "safe" (in any language), names
  places exactly as listed, and refers to buttons by their exact labels.
- **Privacy:** conversations are kept 7 days and can be deleted; notes stay until forgotten.

### 3.6 Second area: Haryana / Gurugram

Areas are listed in `config/map_settings.json` → `areas` (bounding box, centre, download link, and a `detail_bbox`
city whose close-up tiles are cached). Map data for all areas is merged into one file for the database and route
engine. The search, places and route code picks the area from your position.

Loaded: 38,700 places in Haryana (2,888 in Gurugram), 1.5 million path segments, 9,442 lights, 17,065 streets.
Haryana has few street lights mapped in OpenStreetMap, so many Gurugram routes show "Not enough data".

### 3.7 Test profiles

`backend/scripts/make_test_profiles.py` creates three linked accounts (all `@example.test`, no phone numbers, so an
SOS never texts a real person): **Riya** (admin), **Lakshmi** and **Arjun**, each in the others' circles. Their
30-day sign-in keys go to `data/test_profiles.json` (never committed). The test build of the site
(`npm run serve:test`) shows one-click sign-in buttons for them; the normal build does not. Remove them with
`--remove`.

### 3.8 Site check and security

Every page and feature was exercised. Fixed: a misleading escape-plan message, the contacts table on phones,
duplicate places, chat formatting, button names in chat, the route start point, missing accessibility labels, and
session tokens appearing in server logs.

Security scan results:
- **Passed:** no protected endpoint answers without sign-in (69 checked); other websites are refused (CORS); the
  sign-in rate limit works; injection attempts are harmless; `.env` is not served; no secrets in the site bundle;
  WebSockets reject bad tokens.
- **Still open:** `/docs` and `/openapi.json` are public; no security headers; the frontend's development tools
  (Vite/esbuild) have known issues fixed only in Vite 8.

### 3.9 Speed (4-core, 4 GB laptop)

| Step | Time |
|---|---|
| Map ready (cached tiles) | 0.57 s first time, 0.03 s after |
| Search (own data) | about 0.25 s |
| Routes drawn / coloured | 0.5 s / 1.0 s |
| Nearby places | 95 ms median |
| Escape plan | 237 ms median |
| 100 random route searches with 4G delay added | 100 of 100 under 1.5 s (median 204 ms) |

---

## 4. Set it up from a fresh clone

Paths below assume Windows. Any folder works for the tools; `E:\tools` is only where they live on the
development laptop.

### 4.1 Install

| What | Version | Where to get it |
|---|---|---|
| Python | 3.13 | python.org |
| Node.js | 24 | nodejs.org |
| Java | 17 or newer | adoptium.net |
| PostgreSQL | 17 | EnterpriseDB "binaries" zip |
| PostGIS bundle (includes pgRouting, h3) | for PostgreSQL 17 | download.osgeo.org/postgis/windows/pg17 |
| GraphHopper | 11.1 (`graphhopper-web-11.1.jar`) | github.com/graphhopper/graphhopper/releases |

```powershell
git clone https://github.com/Shivam-Upadhyay-1/Women_help_safety.git
cd Women_help_safety
python -m venv backend\.venv
backend\.venv\Scripts\pip install -r backend\requirements.txt
npm --prefix frontend install
```

### 4.2 Database

1. Unzip PostgreSQL and the PostGIS bundle into one folder, then create a data folder:
   ```powershell
   E:\tools\pgsql\bin\initdb.exe -D E:\tools\pgdata -U postgres -W -E UTF8
   ```
2. Add to the end of `E:\tools\pgdata\postgresql.conf`:
   ```
   port = 5433
   listen_addresses = 'localhost'
   max_connections = 30
   shared_buffers = 64MB
   work_mem = 16MB
   maintenance_work_mem = 128MB
   effective_cache_size = 512MB
   ```
3. Start it, then create the role, both databases and the extensions:
   ```powershell
   E:\tools\pgsql\bin\pg_ctl.exe -D E:\tools\pgdata -l E:\tools\pg.log start
   E:\tools\pgsql\bin\psql.exe -p 5433 -U postgres
   ```
   ```sql
   CREATE ROLE haven LOGIN PASSWORD 'choose-a-password';
   CREATE DATABASE haven OWNER haven;
   CREATE DATABASE haven_test OWNER haven;
   \c haven
   CREATE EXTENSION postgis; CREATE EXTENSION pgrouting; CREATE EXTENSION h3; CREATE EXTENSION h3_postgis; CREATE EXTENSION pg_trgm;
   \c haven_test
   CREATE EXTENSION postgis; CREATE EXTENSION pgrouting; CREATE EXTENSION h3; CREATE EXTENSION h3_postgis; CREATE EXTENSION pg_trgm;
   ```
4. Create the tables in both databases:
   ```powershell
   E:\tools\pgsql\bin\psql.exe -p 5433 -U haven -d haven -f backend\sql\schema.sql
   E:\tools\pgsql\bin\psql.exe -p 5433 -U haven -d haven_test -f backend\sql\schema.sql
   ```

### 4.3 `.env` (project root, never commit it)

```
DATABASE_URL=postgresql://haven:<password>@localhost:5433/haven
TEST_DATABASE_URL=postgresql://haven:<password>@localhost:5433/haven_test
SESSION_SECRET=<long random string>
GRAPHHOPPER_URL=http://127.0.0.1:8989
EMAIL_MODE=log
ADMIN_EMAILS=<your email>
GROQ_API_KEYS=<key1>,<key2>,...        # companion; free keys from console.groq.com
GATEWAY_TOKEN=<long random string>     # only for the SMS/call phone
```

Make a random string with:
```powershell
backend\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
```

Without `GROQ_API_KEYS` the companion uses its built-in script. Without `GATEWAY_TOKEN` SOS still sends email and
in-app alerts. To send real email, set `EMAIL_MODE=smtp`, `ALERT_SENDER_EMAIL` and `ALERT_APP_PASSWORD` (a Gmail app
password).

### 4.4 Map data (downloads, then load)

| File | Size | From |
|---|---|---|
| `karnataka-latest.osm.pbf` | a few hundred MB | download.openstreetmap.fr/extracts/asia/india/karnataka-latest.osm.pbf |
| `haryana-latest.osm.pbf` | about 53 MB | download.openstreetmap.fr/extracts/asia/india/haryana-latest.osm.pbf |

Put them in `data/osm/source/`, then clip each to its area, merge, and load into the database:

```powershell
$py = "backend\.venv\Scripts\python.exe"
& $py backend\scripts\clip_city.py data\osm\source\karnataka-latest.osm.pbf data\osm\bengaluru.osm.pbf bengaluru
& $py backend\scripts\clip_city.py data\osm\source\haryana-latest.osm.pbf data\osm\haryana.osm.pbf haryana
& $py backend\scripts\merge_osm.py data\osm\haven_areas.osm.pbf data\osm\bengaluru.osm.pbf data\osm\haryana.osm.pbf
& $py backend\scripts\load_osm.py data\osm\haven_areas.osm.pbf
& $py backend\scripts\load_osm.py data\osm\haven_areas.osm.pbf --database-url $env:TEST_DATABASE_URL   # for the tests
```

Or do download, clip, merge, load and route-engine rebuild in one go (it loads into a separate schema and swaps only
if the checks pass): `backend\.venv\Scripts\python.exe backend\scripts\refresh_osm.py`.

**Map tiles** (once, about 7,400 tiles / 145 MB for both areas; anything missing is fetched on first view):
```powershell
backend\.venv\Scripts\python.exe backend\scripts\cache_tiles.py
```

**Route engine.** Put the GraphHopper jar somewhere and set `GRAPHHOPPER_JAR` if it is not at
`E:\tools\downloads\graphhopper-web-11.1.jar`. The first start builds the route graph from
`data/osm/haven_areas.osm.pbf` (several minutes; 1.5 GB of memory, set `GRAPHHOPPER_HEAP` to change).

### 4.5 Companion model and guidance

The embedding model `sentence-transformers/all-MiniLM-L6-v2` is read from the Hugging Face cache. On a new machine,
download `model.safetensors`, `config.json` and `tokenizer.json` from its page on huggingface.co into one folder and
set `HAVEN_EMBED_MODEL_DIR` to that folder. The guidance in `backend/knowledge/` is loaded automatically when the
API starts (or run `backend/scripts/load_guidance.py`).

### 4.6 Start everything

Four terminals, from the project folder:

```powershell
E:\tools\pgsql\bin\pg_ctl.exe -D E:\tools\pgdata -l E:\tools\pg.log start
```
```powershell
backend\.venv\Scripts\python.exe backend\scripts\run_graphhopper.py
```
```powershell
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8000 --no-access-log
```
```powershell
npm --prefix frontend run serve
```

Open **http://localhost:4173**. Check the API with http://localhost:8000/v1/health (should show
`"database":true,"routing":true`). Sign in with any email; the code appears in the API terminal.

For quick testing with the three linked profiles instead:
```powershell
backend\.venv\Scripts\python.exe backend\scripts\make_test_profiles.py
```
```powershell
npm --prefix frontend run serve:test
```

For the SMS/call phone, start the API with `--host 0.0.0.0` and follow
[gateway_phone/README.md](../gateway_phone/README.md).

### 4.7 Run the tests

```powershell
cd backend
.venv\Scripts\python.exe -m pytest -q
```

They use `haven_test` only and never call the AI service or send SMS. Route tests need the route engine running.
`backend/tests/live_check_companion.py` checks the real AI service separately (uses quota).

---

## 5. Data and databases, summary

| Name | What | How it is filled |
|---|---|---|
| `haven` (PostgreSQL) | The app's live database | `schema.sql`, then `load_osm.py`; the API loads guidance |
| `haven_test` | Test database, wiped by the tests | `schema.sql`, `load_osm.py --database-url` |
| OSM tables (places, paths, lights, streets) | From OpenStreetMap | `load_osm.py` |
| App tables (users, sessions, contacts, reports, crowd, trips, shares, SOS, jobs) | User data | Created by `schema.sql`, filled by the app |
| `companion_docs`, `companion_messages` | Guidance, notes, chat history | Guidance from `backend/knowledge/`, the rest by the app |
| `data/osm/haven_areas.osm.pbf` | Merged map data | `clip_city.py` + `merge_osm.py` |
| `data/gh-graph` | Route engine graph | GraphHopper on first start |
| `data/tile-cache` | Map tiles, fonts, icons | `cache_tiles.py` or first view |
| `data/test_profiles.json` | Test profile keys (git-ignored) | `make_test_profiles.py` |

All tunable numbers (weights, limits, timings) are in `config/map_settings.json`.

---

## 6. Known limits

- **Web app, not Android:** browsers stop sending location when the phone locks.
- **No live traffic:** drive and two-wheeler times are optimistic.
- **Shop hours** come from OpenStreetMap where listed; otherwise 10 am–9 pm is assumed ("probably open").
- **Gateway calls are silent:** Android cannot play a message into a call; the SMS carries the details.
- **Companion guidance and helpline numbers** have not been checked by a safety, legal or medical expert.
- **Sparse lighting data in Haryana,** so many Gurugram routes are graded "Not enough data".
- **Before a public launch:** HTTPS, security headers, close `/docs`, real email (SMTP), a privacy policy.
