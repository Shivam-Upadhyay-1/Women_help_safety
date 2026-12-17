"""Haven map API (FastAPI). Run:  uvicorn app.main:app --port 8000"""
import asyncio
import json
import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, contextmanager

import httpx
import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse, Response
from pydantic import BaseModel, Field

from . import db, gateway, tiles
from .areas import area_or_default, public as areas_public
from . import settings as S
from .geo import bearing, haversine, is_night, offset_point
from .providers.base import ProviderError
from .providers.graphhopper import GraphHopperProvider
from .realtime import hub
from .scoring.point import LEVEL_WORDS, WHITE
from .companion import service as companion
from .companion import store as companion_store
from .services import accounts, alerts, crowd, escape, misc, places, reports, routes, sharing
from .settings import SETTINGS
from .usage import CapReached
from .usage import today as usage_today

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("haven")


class _HideTokens(logging.Filter):
    """Uvicorn logs WebSocket requests with their query string (even with the access log off); the session
    and gateway keys travel there, so they are replaced before any line is written."""
    _pat = __import__("re").compile(r"(token=)[^&\s\"']+")

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = tuple(self._pat.sub(r"\1[hidden]", a) if isinstance(a, str) else a for a in record.args)
        if isinstance(record.msg, str):
            record.msg = self._pat.sub(r"\1[hidden]", record.msg)
        return True


for _name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
    logging.getLogger(_name).addFilter(_HideTokens())


@contextmanager
def conn_factory():
    with db.connection() as c:
        yield c


provider = GraphHopperProvider(conn_factory=conn_factory)


# ---------------------------------------------------------------- lifecycle
async def background_loop():
    every = SETTINGS["crowd_route"]["recheck_seconds"]
    tick = 0
    while True:
        await asyncio.sleep(every)
        tick += 1
        try:
            await asyncio.to_thread(_background_once, tick)
        except Exception as e:
            log.error("background job failed: %s", e.__class__.__name__)


def _background_once(tick: int):
    with db.connection() as c:
        crowd.sweep(c)
        for uid, msg in misc.trip_alerts(c):
            hub.push(uid, msg)
        for uid, msg in misc.watches_cleared(c):
            hub.push(uid, msg)
        sharing.housekeeping(c)
        companion.cleanup(c)
        for owner, viewers in sharing.end_expired(c):
            for v in viewers:
                hub.push(v, {"type": "share_ended", "owner": owner})
        if tick % 10 == 0:
            misc.presence_usual_update(c)
            gateway.delete_old_jobs(c)
        # Pre-load the walking network around Busy and Blocked areas so escape paths come back fast.
        for r in c.execute("SELECT cell FROM crowd_state WHERE level IN ('busy', 'blocked')").fetchall()[:20]:
            from .geo import cell_center
            escape.prewarm(c, cell_center(r["cell"]))


def _companion_warmup():
    """Load the embedder and any new or changed safety guidance, without delaying start-up."""
    try:
        with db.connection() as c:
            r = companion_store.sync_guidance(c)
        log.info("companion guidance: %s", r)
    except Exception as e:
        log.error("companion warm-up failed: %s", e.__class__.__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    hub.loop = asyncio.get_running_loop()
    try:
        db.init_pool()
    except Exception as e:
        log.error("database not available at start: %s", e.__class__.__name__)
    tasks = [asyncio.create_task(background_loop()), asyncio.create_task(gateway.dispatcher()),
             asyncio.create_task(asyncio.to_thread(_companion_warmup))]
    if S.GATEWAY_BEACON:
        tasks.append(asyncio.create_task(gateway.beacon()))
    yield
    for t in tasks:
        t.cancel()
    db.close_pool()
    await tiles.close()


# ORJSONResponse: large coordinate lists serialise far faster than with the default encoder.
app = FastAPI(title="Haven map API", version="0.1", lifespan=lifespan, default_response_class=ORJSONResponse)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])

# ---------------------------------------------------------------- timing log + rate limits (10.1, 11.2)
_hits: dict[tuple[str, str], deque] = defaultdict(deque)
LIMITS = {"/v1/auth/code": (5, 600), "/v1/auth/verify": (10, 600), "/v1/reports": (30, 600), "/v1/sos": (5, 600),
          "/v1/companion/message": (60, 600)}


@app.middleware("http")
async def timing_and_limits(request: Request, call_next):
    path = request.url.path
    limit = LIMITS.get(path)
    if limit and request.method == "POST":
        key = (request.client.host if request.client else "?", path)
        q, now = _hits[key], time.time()
        while q and q[0] < now - limit[1]:
            q.popleft()
        if len(q) >= limit[0]:
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "Too many requests. Please wait a few minutes."}, status_code=429)
        q.append(now)
    t0 = time.perf_counter()
    response = await call_next(request)
    route = request.scope.get("route")
    name = getattr(route, "path", "other")     # template only: never coordinates, emails or tokens
    log.info("timing %s %s %s %.0fms", request.method, name, response.status_code, (time.perf_counter() - t0) * 1000)
    return response


# ---------------------------------------------------------------- auth helpers
def _token(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def optional_user(authorization: str | None = Header(default=None)) -> dict | None:
    token = _token(authorization)
    if not token:
        return None
    try:
        with db.connection() as c:
            return accounts.user_for_token(c, token)
    except psycopg.Error:
        return None


def require_user(user: dict | None = Depends(optional_user)) -> dict:
    if not user:
        raise HTTPException(401, "Please sign in first.")
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    if not user["is_admin"]:
        raise HTTPException(403, "Admins only.")
    return user


def bad(e: Exception, code: int = 400):
    raise HTTPException(code, str(e))


# ---------------------------------------------------------------- models
LonLat = tuple[float, float]


class RouteReq(BaseModel):
    origin: LonLat
    destination: LonLat
    mode: str = "walk"


class PointReq(BaseModel):
    lon: float
    lat: float


class EscapeReq(BaseModel):
    lon: float
    lat: float
    device: str | None = Field(default=None, max_length=64)
    current: dict | None = None


class AltReq(BaseModel):
    user: LonLat
    destination: LonLat
    kind: str | None = None


class RerouteReq(BaseModel):
    origin: LonLat
    destination: LonLat
    mode: str = "walk"
    route_set: str | None = None


class CodeReq(BaseModel):
    email: str


class VerifyReq(BaseModel):
    email: str
    code: str


class ConsentReq(BaseModel):
    location: bool | None = None
    presence: bool | None = None


class ProfileReq(BaseModel):
    name: str = Field(max_length=60)


class ContactReq(BaseModel):
    name: str = Field(max_length=80)
    email: str
    relation: str | None = Field(default=None, max_length=40)
    phone: str | None = Field(default=None, max_length=20)


class MarkerReq(BaseModel):
    name: str = Field(default="", max_length=80)
    lon: float
    lat: float


class ReportReq(BaseModel):
    type: str
    level: str | None = None
    lon: float
    lat: float
    reporter_lon: float | None = None
    reporter_lat: float | None = None


class TripReq(BaseModel):
    mode: str = "walk"
    coords: list[LonLat] = []
    destination: dict | None = None    # {"name", "lon", "lat"}: shown to the people you share the trip with


class TrackReq(BaseModel):
    points: list[dict]


class RatingReq(BaseModel):
    trip_id: int
    score: int


class ShareReq(BaseModel):
    contact_ids: list[int]
    minutes: int | None = None
    destination: dict | None = None
    trip_id: int | None = None         # share this trip's planned route and destination too


class PositionReq(BaseModel):
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)
    accuracy: float | None = Field(default=None, ge=0, le=100000)


class SosReq(BaseModel):
    lon: float | None = Field(default=None, ge=-180, le=180)
    lat: float | None = Field(default=None, ge=-90, le=90)


class WatchReq(BaseModel):
    lon: float
    lat: float
    name: str | None = None


class VenueReq(BaseModel):
    name: str
    lon: float
    lat: float
    kind: str | None = None
    radius_m: float = 300
    reviewed: bool = False


class ReliefReq(BaseModel):
    name: str
    lon: float
    lat: float
    area_m2: float
    exits: int = 1
    venue_id: int | None = None
    reviewed: bool = False
    closed: bool = False


class ExitReq(BaseModel):
    venue_id: int
    name: str | None = None
    lon: float
    lat: float
    reviewed: bool = False


class EventReq(BaseModel):
    name: str
    lon: float
    lat: float
    starts_at: str
    ends_at: str


class BlockReq(BaseModel):
    lon: float
    lat: float
    level: str = "blocked"
    radius_m: float | None = None
    note: str | None = None


def pt(lon, lat):
    return f"ST_Transform(ST_SetSRID(ST_MakePoint({float(lon)}, {float(lat)}), 4326), {SETTINGS['city']['metric_srid']})"


# ---------------------------------------------------------------- map tiles from the local cache
_TILE_HEADERS = {"Cache-Control": "public, max-age=604800"}


@app.get("/v1/tiles/style")
async def tile_style():
    try:
        return ORJSONResponse(await tiles.style(), headers={"Cache-Control": "public, max-age=3600"})
    except httpx.HTTPError:
        raise HTTPException(503, "Map style not available")


@app.get("/v1/tiles/t/{version}/{z}/{x}/{y}.pbf")
async def tile(version: str, z: int, x: int, y: int):
    try:
        data = await tiles.tile(version, z, x, y)
    except httpx.HTTPError:
        raise HTTPException(503, "Tile not available")
    if data is None:
        raise HTTPException(404)
    if not data:
        return Response(status_code=204, headers=_TILE_HEADERS)
    return Response(data, media_type="application/x-protobuf",
                    headers={**_TILE_HEADERS, "Content-Encoding": "gzip"})


@app.get("/v1/tiles/fonts/{fontstack}/{rng}.pbf")
async def tile_font(fontstack: str, rng: str):
    try:
        data = await tiles.font(fontstack, rng)
    except httpx.HTTPError:
        raise HTTPException(503, "Font not available")
    if data is None:
        raise HTTPException(404)
    return Response(data, media_type="application/x-protobuf", headers=_TILE_HEADERS)


@app.get("/v1/tiles/sprite/{name}")
async def tile_sprite(name: str):
    try:
        data = await tiles.sprite(name)
    except httpx.HTTPError:
        raise HTTPException(503, "Icons not available")
    if data is None:
        raise HTTPException(404)
    return Response(data, media_type="application/json" if name.endswith(".json") else "image/png",
                    headers=_TILE_HEADERS)


# ---------------------------------------------------------------- public: config, health, search
@app.get("/v1/config")
def config():
    c = SETTINGS["city"]
    return {"city": c["name"], "bbox": c["bbox"], "center": c["center"], "areas": areas_public(),
            "levels": SETTINGS["levels"],
            "level_words": LEVEL_WORDS, "off_route_warn_m": SETTINGS["off_route_warn_m"],
            "recheck_seconds": SETTINGS["crowd_route"]["recheck_seconds"], "sharing": SETTINGS["sharing"],
            "offline_venue_radius_m": SETTINGS["offline_venue_radius_m"], "night": is_night(),
            "attribution": "© OpenStreetMap contributors"}


@app.get("/v1/health")
def health():
    return {"database": db.db_available(), "routing": provider.healthy()}


@app.get("/v1/search")
def search(q: str = Query(min_length=2, max_length=80), lon: float | None = None, lat: float | None = None,
           part: str = Query("all", pattern="^(all|local|remote)$")):
    with db.connection() as c:
        return {"results": misc.search(c, q, (lon, lat) if lon is not None and lat is not None else None, part=part)}


# ---------------------------------------------------------------- routes (Phases 3 to 5)
@app.post("/v1/routes")
def create_routes(req: RouteReq):
    if req.mode not in ("drive", "walk", "two_wheeler"):
        bad(ValueError("Unknown mode"))
    try:
        rs = routes.create_route_set(provider, req.origin, req.destination, req.mode)
    except CapReached:
        raise HTTPException(429, "Today's route limit is reached. Saved places and the crowd map still work.")
    except ProviderError as e:
        raise HTTPException(503, f"Routes are unavailable right now ({e}). Saved places and the crowd map still work.")
    except psycopg.Error:
        # Usage counter unavailable. GraphHopper costs nothing per call, so routes are still served.
        p = GraphHopperProvider(conn_factory=None)
        rs = routes.create_route_set(p, req.origin, req.destination, req.mode)
    if not rs["routes"]:
        raise HTTPException(404, "No route found between these points.")
    return rs


@app.get("/v1/routes/{set_id}/scores")
def route_scores(set_id: str):
    data = routes.get_route_set(set_id)
    if not data:
        raise HTTPException(404, "These routes have expired. Search again.")
    try:
        with db.connection() as c:
            return routes.score_route_set(c, provider, set_id)
    except psycopg.Error:
        return {"id": set_id, "note": "Safety data is unavailable right now. Routes are shown without colours.",
                "routes": data["routes"],
                "scores": [{"id": r["id"], "level": WHITE, "word": LEVEL_WORDS[WHITE], "score": None, "labels": [],
                            "confidence": "LOW", "reasons": ["Safety data unavailable"], "warnings": [], "removed": None,
                            "points": []} for r in data["routes"]]}


@app.post("/v1/places/safe")
def safe_places(req: PointReq):
    with db.connection() as c:
        return places.safe_places(c, (req.lon, req.lat))


# ---------------------------------------------------------------- crowd (Phases 7 and 8)
@app.get("/v1/crowd")
def crowd_map(bbox: str = Query(description="west,south,east,north")):
    try:
        w, s, e, n = map(float, bbox.split(","))
    except ValueError:
        bad(ValueError("bbox must be west,south,east,north"))
    with db.connection() as c:
        return {"cells": crowd.levels_in_bbox(c, (w, s, e, n)), "note": "No reports means unknown, not empty."}


@app.post("/v1/crowd/alternatives")
def crowd_alternatives(req: AltReq):
    with db.connection() as c:
        return escape.alternatives(c, req.user, req.destination, req.kind)


@app.post("/v1/crowd/reroute")
def crowd_reroute(req: RerouteReq):
    with db.connection() as c:
        if req.mode == "walk":
            return {"mode": "walk", **escape.walk_around(c, req.origin, req.destination)}
        # Driving / two-wheeler: drop routes through Blocked areas, else ask for routes around the area.
        rs = routes.get_route_set(req.route_set) if req.route_set else None
        if rs is None:
            rs = routes.create_route_set(provider, req.origin, req.destination, req.mode)
            rs = routes.get_route_set(rs["id"])
        levels = {r["cell"]: r["level"] for r in c.execute("SELECT cell, level FROM crowd_state WHERE level = 'blocked'").fetchall()}
        ok = [r for r in rs["routes"] if not any(levels.get(x) == "blocked" for x in routes.route_cells(r["coords"]))]
        if ok:
            return {"mode": req.mode, "routes": ok}
        centre = crowd.blocked_centre(c, tuple(rs["routes"][0]["coords"][len(rs["routes"][0]["coords"]) // 2]))
        if not centre:
            return {"mode": req.mode, "routes": [], "message": "No route avoids the blocked area."}
        b = bearing(req.origin, req.destination)
        out = []
        for side in (90, -90):
            via = offset_point(centre, b + side, SETTINGS["crowd"]["block_radius_m"] * 2.5)
            try:
                for r in provider.get_routes(req.origin, req.destination, req.mode, [via]):
                    if not any(levels.get(x) == "blocked" for x in routes.route_cells(r.coords)):
                        out.append({"distance_m": round(r.distance_m), "duration_s": round(r.duration_s), "coords": r.coords})
            except (ProviderError, CapReached):
                break
        return {"mode": req.mode, "routes": out,
                "message": None if out else "No route avoids the blocked area. Wait, or choose another place."}


@app.post("/v1/crowd/escape")
def crowd_escape(req: EscapeReq, user: dict | None = Depends(optional_user)):
    who = f"u:{user['id']}" if user else (f"d:{req.device}" if req.device else None)
    with db.connection() as c:
        try:
            return escape.escape(c, who, (req.lon, req.lat), req.current)
        except escape.NoNetwork as e:
            raise HTTPException(404, str(e))


@app.get("/v1/venues/near")
def venues_near(lon: float, lat: float):
    with db.connection() as c:
        return {"venues": misc.venues_near(c, lon, lat)}


@app.post("/v1/crowd/watch")
def crowd_watch(req: WatchReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        misc.watch_clear(c, user, req.lon, req.lat, req.name)
    return {"ok": True}


# ---------------------------------------------------------------- accounts
@app.post("/v1/auth/code")
def auth_code(req: CodeReq):
    with db.connection() as c:
        try:
            accounts.request_code(c, req.email)
        except accounts.AuthError as e:
            bad(e)
    return {"sent": True}


@app.post("/v1/auth/verify")
def auth_verify(req: VerifyReq):
    with db.connection() as c:
        try:
            token, user = accounts.verify_code(c, req.email, req.code)
        except accounts.AuthError as e:
            bad(e)
    return {"token": token, "user": user}


@app.post("/v1/auth/session")
def auth_new_session(user: dict = Depends(require_user)):
    """A separate session for this user (one per browser tab), so signing out in one tab ends only that tab."""
    with db.connection() as c:
        return {"token": accounts.new_session(c, user["id"]), "user": accounts.public_user(user)}


@app.post("/v1/auth/signout")
def auth_signout(authorization: str | None = Header(default=None)):
    token = _token(authorization)
    if token:
        with db.connection() as c:
            accounts.sign_out(c, token)
    return {"ok": True}


@app.get("/v1/me")
def me(user: dict = Depends(require_user)):
    return accounts.public_user(user)


@app.patch("/v1/me")
def me_update(req: ProfileReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        u = c.execute("UPDATE users SET name = %s WHERE id = %s RETURNING *", (req.name.strip() or None, user["id"])).fetchone()
    return accounts.public_user(u)


@app.post("/v1/me/consent")
def me_consent(req: ConsentReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        if req.location is not None:
            c.execute("UPDATE users SET consent_location = %s, consent_at = now() WHERE id = %s", (req.location, user["id"]))
            if not req.location:
                for v in sharing.stop_share(c, user):
                    hub.push(v, {"type": "share_ended", "owner": user["id"]})
        if req.presence is not None:
            c.execute("UPDATE users SET consent_presence = %s, consent_at = now() WHERE id = %s", (req.presence, user["id"]))
            if not req.presence:
                c.execute("DELETE FROM presence WHERE user_id = %s", (user["id"],))
        u = c.execute("SELECT * FROM users WHERE id = %s", (user["id"],)).fetchone()
    return accounts.public_user(u)


@app.delete("/v1/me")
def me_delete(user: dict = Depends(require_user)):
    with db.connection() as c:
        for v in sharing.stop_share(c, user):
            hub.push(v, {"type": "share_ended", "owner": user["id"]})
        accounts.delete_account(c, user["id"])
    return {"deleted": True}


@app.get("/v1/notifications")
def notifications(user: dict = Depends(require_user)):
    with db.connection() as c:
        rows = c.execute("""SELECT id, kind, payload, read, created_at FROM notifications WHERE user_id = %s
                            ORDER BY id DESC LIMIT 50""", (user["id"],)).fetchall()
    return {"items": [{**r, "created_at": r["created_at"].isoformat()} for r in rows]}


@app.post("/v1/notifications/read")
def notifications_read(user: dict = Depends(require_user)):
    with db.connection() as c:
        c.execute("UPDATE notifications SET read = true WHERE user_id = %s", (user["id"],))
    return {"ok": True}


# ---------------------------------------------------------------- contacts, markers
@app.get("/v1/contacts")
def contacts_list(user: dict = Depends(require_user)):
    with db.connection() as c:
        return {"contacts": sharing.list_contacts(c, user)}


@app.post("/v1/contacts")
def contacts_add(req: ContactReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        try:
            return sharing.add_contact(c, user, req.name, req.email, req.relation, req.phone)
        except sharing.ShareError as e:
            bad(e)


@app.delete("/v1/contacts/{contact_id}")
def contacts_delete(contact_id: int, user: dict = Depends(require_user)):
    with db.connection() as c:
        lost = sharing.delete_contact(c, user, contact_id)
    for v in lost:
        hub.push(v, {"type": "share_ended", "owner": user["id"]})
    return {"ok": True}


@app.get("/v1/markers")
def markers_list(user: dict = Depends(require_user)):
    with db.connection() as c:
        return {"markers": misc.list_markers(c, user)}


@app.post("/v1/markers")
def markers_add(req: MarkerReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        return misc.add_marker(c, user, req.name, req.lon, req.lat)


@app.patch("/v1/markers/{marker_id}")
def markers_rename(marker_id: int, req: MarkerReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        misc.rename_marker(c, user, marker_id, req.name)
    return {"ok": True}


@app.delete("/v1/markers/{marker_id}")
def markers_delete(marker_id: int, user: dict = Depends(require_user)):
    with db.connection() as c:
        misc.delete_marker(c, user, marker_id)
    return {"ok": True}


# ---------------------------------------------------------------- reports, trips, ratings (Phase 6)
@app.post("/v1/reports")
def report(req: ReportReq, user: dict = Depends(require_user)):
    target = (req.lon, req.lat)
    reporter = (req.reporter_lon, req.reporter_lat) if req.reporter_lon is not None and req.reporter_lat is not None else None
    with db.connection() as c:
        try:
            if req.type == "crowd":
                level = reports.crowd_report(c, user, req.level or "", target, reporter)
                return {"ok": True, "cell_level": level["level"], "reason": level["reason"]}
            if req.type == "danger":
                return {"ok": True, **reports.danger_report(c, user, target, reporter),
                        "advice": "If you are in danger now, call 112."}
            if req.type == "light":
                return reports.light_report(c, user, target, reporter)
        except reports.ReportRefused as e:
            bad(e, 422)
    bad(ValueError("Unknown report type"))


@app.post("/v1/trips")
def trip_start(req: TripReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        trip_id = reports.start_trip(c, user, req.mode, req.coords, req.destination)
        # During an SOS, the people following you see the route you just started.
        c.execute("""UPDATE shares s SET trip_id = t.id, route = t.route, dest_name = t.dest_name, destination = t.destination
                     FROM trips t WHERE t.id = %s AND s.owner_id = %s AND s.kind = 'sos' AND s.stopped_at IS NULL""",
                  (trip_id, user["id"]))
        return {"id": trip_id}


@app.post("/v1/trips/{trip_id}/track")
def trip_track(trip_id: int, req: TrackReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        try:
            return {"cells": reports.add_track(c, user, trip_id, req.points[:200])}
        except reports.ReportRefused as e:
            bad(e, 422)


@app.post("/v1/trips/{trip_id}/end")
def trip_end(trip_id: int, user: dict = Depends(require_user)):
    with db.connection() as c:
        reports.end_trip(c, user, trip_id)
        # Sharing that was started for this trip ends with it (an SOS share does not).
        linked = c.execute("""SELECT id FROM shares WHERE owner_id = %s AND trip_id = %s AND kind = 'share'
                              AND stopped_at IS NULL""", (user["id"], trip_id)).fetchone()
        viewers = sharing.stop_share(c, user, linked["id"]) if linked else []
    for v in viewers:
        hub.push(v, {"type": "share_ended", "owner": user["id"]})
    return {"ok": True, "share_ended": bool(linked)}


@app.post("/v1/ratings")
def rate(req: RatingReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        try:
            return reports.rate_trip(c, user, req.trip_id, req.score)
        except reports.ReportRefused as e:
            bad(e, 422)


# ---------------------------------------------------------------- sharing and SOS (Phase 9)
@app.post("/v1/shares")
def share_start(req: ShareReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        try:
            out = sharing.start_share(c, user, req.contact_ids, req.minutes, req.destination, trip_id=req.trip_id)
        except sharing.ShareError as e:
            bad(e)
        for v in c.execute("SELECT viewer_id FROM share_viewers WHERE share_id = %s", (out["id"],)).fetchall():
            hub.push(v["viewer_id"], {"type": "share_started", "from": user["name"] or user["email"], "kind": "share"})
    return out


@app.get("/v1/shares/mine")
def share_mine(user: dict = Depends(require_user)):
    with db.connection() as c:
        s = sharing.active_share(c, user["id"])
        if not s:
            return {"share": None}
        viewers = c.execute("""SELECT coalesce(u.name, u.email) AS name FROM share_viewers v JOIN users u ON u.id = v.viewer_id
                               WHERE v.share_id = %s""", (s["id"],)).fetchall()
    return {"share": {"id": s["id"], "kind": s["kind"], "ends_at": s["ends_at"].isoformat(), "dest_name": s["dest_name"],
                      "with_route": s["route"] is not None, "sos_id": s["sos_id"],
                      "viewers": [v["name"] for v in viewers]}}


# Registered before /v1/shares/{share_id} so "history" is not read as a share id.
@app.delete("/v1/shares/history")
def share_history_clear(user: dict = Depends(require_user)):
    with db.connection() as c:
        return {"deleted": sharing.clear_history(c, user)}


@app.delete("/v1/shares/{share_id}")
def share_stop(share_id: int, user: dict = Depends(require_user)):
    with db.connection() as c:
        sh = c.execute("SELECT kind, stopped_at FROM shares WHERE id = %s AND owner_id = %s", (share_id, user["id"])).fetchone()
        if sh and sh["kind"] == "sos" and sh["stopped_at"] is None:
            raise HTTPException(409, "This is your SOS alert's sharing. Press \"I'm safe, end alert\" to stop it.")
        viewers = sharing.stop_share(c, user, share_id)
    for v in viewers:
        hub.push(v, {"type": "share_ended", "owner": user["id"]})
    return {"stopped": True}


@app.get("/v1/live")
def live(user: dict = Depends(require_user)):
    """Everyone sharing with me now (and SOS trips of the last 7 days): position, trail, planned route."""
    with db.connection() as c:
        return {"shares": sharing.live_for(c, user)}


@app.get("/v1/shares/history")
def share_history(user: dict = Depends(require_user)):
    with db.connection() as c:
        return {"shares": sharing.history(c, user), "keep_days": SETTINGS["sharing"]["history_days"]}


@app.get("/v1/shares/visible")
def share_visible(user: dict = Depends(require_user)):
    with db.connection() as c:
        return {"shares": sharing.visible_to(c, user)}


@app.post("/v1/position")
def position(req: PositionReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        out = sharing.update_position(c, user, req.lon, req.lat, req.accuracy)
        if out["shared"]:
            s = sharing.active_share(c, user["id"])
            msg = {"type": "position", "owner": user["id"], "share_id": s["id"], "lon": req.lon, "lat": req.lat,
                   "accuracy": req.accuracy, "trail": req.accuracy is None or req.accuracy <= SETTINGS["sharing"]["trail_max_accuracy_m"]}
            for v in c.execute("SELECT viewer_id FROM share_viewers WHERE share_id = %s", (s["id"],)).fetchall():
                hub.push(v["viewer_id"], msg)
    return out


@app.post("/v1/sos")
def sos(req: SosReq, user: dict = Depends(require_user)):
    # Body is lon/lat only: phone numbers come from the user's saved contacts, never from the request.
    with db.connection() as c:
        out = sharing.sos(c, user, req.lon, req.lat)
        q = alerts.queue_sos(c, user, req.lon, req.lat)
        live_share = sharing.start_sos_share(c, user, q["sos_id"])   # contacts with accounts follow live
        if req.lon is not None and req.lat is not None:
            sharing.update_position(c, user, req.lon, req.lat, None)
    for uid in out["in_app"]:
        hub.push(uid, {"type": "sos", "from": user["name"] or user["email"], "lon": req.lon, "lat": req.lat})
    hub.push(user["id"], {"type": "sos_update", "sos_id": q["sos_id"]})
    for v in live_share["viewers"]:
        hub.push(v, {"type": "share_started", "from": user["name"] or user["email"], "kind": "sos"})
    return {"live_viewers": len(live_share["viewers"]), "live_share_id": live_share["id"],"emailed": out["emailed"], "in_app": len(out["in_app"]), "dial": out["dial"],
            "sos_id": q["sos_id"], "sms_queued": q["sms_queued"], "calls_queued": q["calls_queued"],
            "no_phone": q["no_phone"], "gateway_online": gateway.link.online and alerts.gateway_enabled(),
            "gateway_enabled": alerts.gateway_enabled(), "email_mode": S.EMAIL_MODE}


@app.get("/v1/sos/active")
def sos_active(user: dict = Depends(require_user)):
    with db.connection() as c:
        ev = alerts.active_sos(c, user["id"])
    return {"sos_id": ev["id"] if ev else None,
            "started_at": ev["started_at"].isoformat() if ev else None}


@app.get("/v1/sos/{sos_id}")
def sos_status(sos_id: int, user: dict = Depends(require_user)):
    with db.connection() as c:
        out = alerts.sos_status(c, user, sos_id, gateway.link.online)
    if out is None:
        raise HTTPException(404, "Not found")
    out["next_call_in"] = gateway.next_call_in() if any(p["call"] == "queued" for p in out["contacts"]) else None
    return out


@app.post("/v1/sos/{sos_id}/end")
def sos_end(sos_id: int, user: dict = Depends(require_user)):
    with db.connection() as c:
        out = alerts.end_sos(c, user, sos_id)
        viewers = sharing.end_sos_share(c, user, sos_id) if out is not None else []
    if out is None:
        raise HTTPException(404, "Not found")
    hub.push(user["id"], {"type": "sos_update", "sos_id": sos_id})
    for v in viewers:
        hub.push(v, {"type": "share_ended", "owner": user["id"], "kind": "sos"})
    return out


@app.post("/v1/sos/{sos_id}/calls")
def sos_calls(sos_id: int, user: dict = Depends(require_user)):
    with db.connection() as c:
        out = alerts.queue_calls(c, user, sos_id)
    if out.get("error") and out["error"].startswith("No active"):
        raise HTTPException(404, out["error"])
    hub.push(user["id"], {"type": "sos_update", "sos_id": sos_id})
    return out


# ---------------------------------------------------------------- companion (chatbot)
class CompanionReq(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    lon: float | None = Field(default=None, ge=-180, le=180)
    lat: float | None = Field(default=None, ge=-90, le=90)
    accuracy: float | None = Field(default=None, ge=0, le=100000)
    mode: str | None = Field(default=None, pattern="^(normal|sos)$")


class CompanionCheckinReq(BaseModel):
    lon: float | None = Field(default=None, ge=-180, le=180)
    lat: float | None = Field(default=None, ge=-90, le=90)
    accuracy: float | None = Field(default=None, ge=0, le=100000)


@app.post("/v1/companion/message")
def companion_message(req: CompanionReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        return companion.respond(c, user, req.text, req.lon, req.lat, req.accuracy, req.mode)


@app.post("/v1/companion/checkin")
def companion_checkin(req: CompanionCheckinReq, user: dict = Depends(require_user)):
    with db.connection() as c:
        return companion.checkin(c, user, req.lon, req.lat, req.accuracy)


@app.get("/v1/companion/history")
def companion_history(user: dict = Depends(require_user)):
    with db.connection() as c:
        return {"messages": companion.history(c, user["id"]), "keep_days": SETTINGS["companion"]["keep_messages_days"]}


@app.delete("/v1/companion/history")
def companion_history_clear(user: dict = Depends(require_user)):
    with db.connection() as c:
        return {"deleted": companion.clear(c, user["id"])}


@app.get("/v1/companion/notes")
def companion_notes(user: dict = Depends(require_user)):
    with db.connection() as c:
        return {"notes": companion_store.list_notes(c, user["id"])}


@app.delete("/v1/companion/notes/{note_id}")
def companion_note_delete(note_id: int, user: dict = Depends(require_user)):
    with db.connection() as c:
        if not companion_store.delete_note(c, user["id"], note_id):
            raise HTTPException(404, "Not found")
    return {"deleted": True}


# ---------------------------------------------------------------- gateway phone (SMS and calls)
@app.get("/v1/gateway/status")
def gateway_status(user: dict = Depends(require_user)):
    with db.connection() as c:
        queued = c.execute("SELECT count(*) AS n FROM sos_jobs WHERE status = 'queued'").fetchone()["n"]
    link = gateway.link
    return {"enabled": alerts.gateway_enabled(), "online": alerts.gateway_enabled() and link.online,
            "last_seen": link.last_seen_at.isoformat() if link.last_seen_at else None, "queued": queued}


@app.get("/v1/gateway/hello")
def gateway_hello(request: Request, nonce: str = Query(pattern="^[0-9a-f]{32,64}$")):
    """Lets the phone check this address really is its Haven backend before it sends the token.
    The proof is bound to the address and port the phone contacted (this socket's own address)."""
    if not S.GATEWAY_TOKEN:
        raise HTTPException(404)
    host, port = (request.scope.get("server") or ("", 0))[:2]
    return {"haven": "gateway", "host": host, "port": port, "sig": gateway.hello_signature(nonce, host, port)}


@app.websocket("/v1/gateway/ws")
async def gateway_ws(websocket: WebSocket, token: str = Query(default="")):
    if not gateway.token_ok(token):
        await websocket.close(code=4401)
        return
    await gateway.serve_phone(websocket)


# ---------------------------------------------------------------- admin (1.5, 6.7, 7.4)
def _admin_list(sql: str):
    with db.connection() as c:
        return c.execute(sql).fetchall()


@app.get("/v1/admin/places")
def admin_places(user: dict = Depends(require_admin)):
    q = "ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat"
    with db.connection() as c:
        return {
            "venues": c.execute(f"SELECT id, name, kind, radius_m, reviewed, {q} FROM venues ORDER BY id").fetchall(),
            "relief": c.execute(f"SELECT id, name, area_m2, exits, venue_id, reviewed, closed, {q} FROM relief_places ORDER BY id").fetchall(),
            "exits": c.execute(f"SELECT id, venue_id, name, reviewed, {q} FROM venue_exits ORDER BY id").fetchall(),
            "events": [{**r, "starts_at": r["starts_at"].isoformat(), "ends_at": r["ends_at"].isoformat()} for r in
                       c.execute(f"SELECT id, name, starts_at, ends_at, {q} FROM events ORDER BY starts_at DESC").fetchall()],
            "blocks": c.execute("SELECT cell, level, note, updated_at FROM crowd_state WHERE official ORDER BY updated_at DESC").fetchall(),
        }


@app.post("/v1/admin/venues")
def admin_venue(req: VenueReq, user: dict = Depends(require_admin)):
    with db.connection() as c:
        return c.execute(f"INSERT INTO venues (name, kind, radius_m, reviewed, geom) VALUES (%s, %s, %s, %s, {pt(req.lon, req.lat)}) RETURNING id",
                         (req.name, req.kind, req.radius_m, req.reviewed)).fetchone()


@app.post("/v1/admin/relief")
def admin_relief(req: ReliefReq, user: dict = Depends(require_admin)):
    with db.connection() as c:
        return c.execute(f"""INSERT INTO relief_places (name, venue_id, area_m2, exits, reviewed, closed, geom)
                             VALUES (%s, %s, %s, %s, %s, %s, {pt(req.lon, req.lat)}) RETURNING id""",
                         (req.name, req.venue_id, req.area_m2, req.exits, req.reviewed, req.closed)).fetchone()


@app.post("/v1/admin/exits")
def admin_exit(req: ExitReq, user: dict = Depends(require_admin)):
    with db.connection() as c:
        return c.execute(f"INSERT INTO venue_exits (venue_id, name, reviewed, geom) VALUES (%s, %s, %s, {pt(req.lon, req.lat)}) RETURNING id",
                         (req.venue_id, req.name, req.reviewed)).fetchone()


@app.post("/v1/admin/events")
def admin_event(req: EventReq, user: dict = Depends(require_admin)):
    with db.connection() as c:
        return c.execute(f"INSERT INTO events (name, starts_at, ends_at, geom) VALUES (%s, %s, %s, {pt(req.lon, req.lat)}) RETURNING id",
                         (req.name, req.starts_at, req.ends_at)).fetchone()


@app.delete("/v1/admin/{kind}/{item_id}")
def admin_delete(kind: str, item_id: int, user: dict = Depends(require_admin)):
    table = {"venues": "venues", "relief": "relief_places", "exits": "venue_exits", "events": "events"}.get(kind)
    if not table:
        raise HTTPException(404, "Unknown kind")
    with db.connection() as c:
        c.execute(f"DELETE FROM {table} WHERE id = %s", (item_id,))
    return {"ok": True}


@app.post("/v1/admin/crowd/block")
def admin_block(req: BlockReq, user: dict = Depends(require_admin)):
    if req.level not in ("blocked", "busy", "normal", "empty"):
        bad(ValueError("Unknown level"))
    with db.connection() as c:
        return {"cells": crowd.set_official(c, (req.lon, req.lat), req.level, req.note, req.radius_m)}


@app.post("/v1/admin/crowd/clear")
def admin_clear(req: BlockReq, user: dict = Depends(require_admin)):
    from .geo import cells_within
    with db.connection() as c:
        cells = cells_within((req.lon, req.lat), req.radius_m or SETTINGS["crowd"]["block_radius_m"],
                             SETTINGS["crowd_cells"]["h3_resolution"])
        crowd.clear_official(c, cells)
    return {"cleared": cells}


@app.get("/v1/admin/reports")
def admin_reports(kind: str = "danger", hours: int = 48, user: dict = Depends(require_admin)):
    if kind not in ("crowd", "danger", "light", "rating"):
        bad(ValueError("Unknown kind"))
    with db.connection() as c:
        return {"reports": reports.list_reports(c, kind, hours)}


@app.delete("/v1/admin/reports/{kind}/{report_id}")
def admin_remove_report(kind: str, report_id: int, user: dict = Depends(require_admin)):
    with db.connection() as c:
        reports.remove_report(c, kind, report_id)
    return {"removed": True}


@app.get("/v1/admin/usage")
def admin_usage(user: dict = Depends(require_admin)):
    with db.connection() as c:
        return {"today": usage_today(c), "caps": {**SETTINGS["daily_caps"], **SETTINGS["external_caps"]}}


# ---------------------------------------------------------------- live updates
@app.websocket("/v1/ws")
async def ws(websocket: WebSocket, token: str = Query(default="")):
    def lookup():
        with db.connection() as c:
            return accounts.user_for_token(c, token)
    user = await asyncio.to_thread(lookup) if token else None
    if not user:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    await hub.add(user["id"], websocket)
    try:
        while True:
            await websocket.receive_text()     # keepalive pings from the app
    except WebSocketDisconnect:
        pass
    finally:
        hub.remove(user["id"], websocket)
