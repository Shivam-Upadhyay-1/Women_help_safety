"""The SMS/call gateway phone: its WebSocket link, the job dispatcher and LAN discovery.

The phone only executes one job at a time and reports back; the backend decides what, who and when
(see gateway_phone/README.md).

Wi-Fi changes: the laptop gets a new address on every network, so the phone does not keep a fixed
address. The backend broadcasts a small UDP beacon on the local network, and the phone can also scan
its own subnet. Before the phone sends its token anywhere it asks that address to prove it knows the
token (GET /v1/gateway/hello), bound to the address it contacted, so a stranger's laptop on the same
Wi-Fi cannot collect the token.
"""
import asyncio
import hashlib
import hmac
import json
import logging
import math
import socket
import time
from datetime import datetime, timezone

from fastapi import WebSocket

from . import db
from . import settings as S
from .realtime import hub
from .services.alerts import mask_phone

log = logging.getLogger("haven")
TICK_SECONDS = 1.0


def cfg() -> dict:
    return S.SETTINGS["sos_gateway"]


def token_ok(token: str) -> bool:
    return bool(S.GATEWAY_TOKEN) and hmac.compare_digest(token.encode(), S.GATEWAY_TOKEN.encode())


def hello_signature(nonce: str, host: str, port: int) -> str:
    msg = f"hello:{nonce}:{host}:{port}".encode()
    return hmac.new(S.GATEWAY_TOKEN.encode(), msg, hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- the link to the phone
class GatewayLink:
    def __init__(self):
        self.ws: WebSocket | None = None
        self.last_seen: float | None = None        # time.monotonic()
        self.last_seen_at: datetime | None = None  # wall clock, for status
        self.device: str | None = None
        self.waiting: dict[int, asyncio.Future] = {}

    @property
    def online(self) -> bool:
        return (self.ws is not None and self.last_seen is not None
                and time.monotonic() - self.last_seen <= cfg()["offline_after_seconds"])

    def seen(self) -> None:
        self.last_seen = time.monotonic()
        self.last_seen_at = datetime.now(timezone.utc)

    async def attach(self, ws: WebSocket) -> None:
        old, self.ws = self.ws, ws
        self.seen()
        if old is not None and old is not ws:
            try:
                await old.close(code=4000)   # replaced by a newer connection
            except Exception:
                pass
        log.info("gateway phone connected")

    def detach(self, ws: WebSocket) -> None:
        if self.ws is ws:
            self.ws = None
            log.info("gateway phone disconnected")

    def on_message(self, msg: dict) -> None:
        self.seen()
        kind = msg.get("type")
        if kind == "hello":
            self.device = str(msg.get("device") or "")[:40]
        elif kind == "result":
            fut = self.waiting.get(msg.get("job"))
            if fut is not None and not fut.done():
                fut.set_result(str(msg.get("result") or "error: empty reply")[:200])
        # pong and anything unknown: only last_seen changes.

    async def send_job(self, job: dict) -> str:
        """Send one job and wait for its result. Never retried, so a call is never placed twice."""
        ws = self.ws
        if ws is None:
            return "error: phone offline"
        fut = asyncio.get_running_loop().create_future()
        self.waiting[job["id"]] = fut
        msg = {"type": "job", "job": job["id"], "action": "call" if job["kind"] == "call" else "sms", "to": job["to_phone"]}
        if job["kind"] != "call":
            msg["text"] = job["body"]
        try:
            await ws.send_text(json.dumps(msg))
            return await asyncio.wait_for(fut, cfg()["reply_timeout_seconds"])
        except asyncio.TimeoutError:
            return "error: no reply"
        except Exception:
            return "error: no reply"
        finally:
            self.waiting.pop(job["id"], None)


link = GatewayLink()


async def serve_phone(ws: WebSocket) -> None:
    """Runs one phone connection: hello/result/pong in, ping out, closed when silent too long."""
    await ws.accept()
    await link.attach(ws)

    async def pinger():
        while True:
            await asyncio.sleep(cfg()["ping_seconds"])
            await ws.send_text('{"type": "ping"}')

    ping_task = asyncio.create_task(pinger())
    try:
        while True:
            try:
                text = await asyncio.wait_for(ws.receive_text(), cfg()["offline_after_seconds"])
            except asyncio.TimeoutError:
                log.info("gateway phone silent too long; closing")
                await ws.close(code=4408)
                break
            try:
                msg = json.loads(text)
            except ValueError:
                continue
            if isinstance(msg, dict) and link.ws is ws:
                link.on_message(msg)
    except Exception:
        pass   # disconnects end the loop
    finally:
        ping_task.cancel()
        link.detach(ws)


# ---------------------------------------------------------------- the dispatcher
_last_call_started: float | None = None   # time.monotonic(), in memory only


def call_gap_passed() -> bool:
    return _last_call_started is None or time.monotonic() - _last_call_started >= cfg()["call_gap_seconds"]


def next_call_in() -> int | None:
    """Whole seconds until the next call may start, for display only."""
    if _last_call_started is None:
        return None
    left = cfg()["call_gap_seconds"] - (time.monotonic() - _last_call_started)
    return max(0, math.ceil(left))


def _expire_and_pick(call_allowed: bool, online: bool) -> dict | None:
    c = cfg()
    with db.connection() as conn:
        for r in conn.execute("""WITH x AS (
                                   UPDATE sos_jobs j SET status = 'expired', done_at = now(), error = 'phone offline'
                                   FROM sos_events e
                                   WHERE j.sos_id = e.id AND j.status = 'queued'
                                     AND j.created_at < now() - make_interval(secs => %s)
                                   RETURNING e.user_id, e.id)
                                 SELECT DISTINCT user_id, id FROM x""", (c["job_expiry_seconds"],)).fetchall():
            hub.push(r["user_id"], {"type": "sos_update", "sos_id": r["id"]})
        if not online:
            return None
        # "Safe now" first, then SOS SMS (oldest alert first, then seq), then calls when the gap allows.
        kinds = ["safe_sms", "sms"] + (["call"] if call_allowed else [])
        job = conn.execute("""
            SELECT j.*, e.user_id FROM sos_jobs j JOIN sos_events e ON e.id = j.sos_id
            WHERE j.status = 'queued' AND j.kind = ANY (%s)
              AND (j.kind = 'safe_sms' OR e.status = 'active')
            ORDER BY CASE j.kind WHEN 'safe_sms' THEN 0 WHEN 'sms' THEN 1 ELSE 2 END, e.started_at, e.id, j.seq
            LIMIT 1""", (kinds,)).fetchone()
        if job:
            conn.execute("UPDATE sos_jobs SET status = 'sending', sent_at = now() WHERE id = %s", (job["id"],))
        return job


def _finish(job: dict, result: str) -> None:
    ok = result == "ok"
    with db.connection() as conn:
        conn.execute("UPDATE sos_jobs SET status = %s, error = %s, done_at = now() WHERE id = %s",
                     ("ok" if ok else "error", None if ok else result[:200], job["id"]))


async def dispatch_once() -> bool:
    """One dispatcher step. Returns True if a job was sent."""
    global _last_call_started
    job = await asyncio.to_thread(_expire_and_pick, call_gap_passed(), link.online)
    if not job:
        return False
    hub.push(job["user_id"], {"type": "sos_update", "sos_id": job["sos_id"]})
    if job["kind"] == "call":
        _last_call_started = time.monotonic()
    result = await link.send_job(job)
    await asyncio.to_thread(_finish, job, result)
    log.info("gateway %s to %s: %s", job["kind"], mask_phone(job["to_phone"]), "ok" if result == "ok" else "error")
    hub.push(job["user_id"], {"type": "sos_update", "sos_id": job["sos_id"]})
    if job["kind"] != "call":
        await asyncio.sleep(cfg()["sms_gap_seconds"])
    return True


def recover_after_restart() -> None:
    with db.connection() as conn:
        n = conn.execute("""UPDATE sos_jobs SET status = 'error', error = 'error: backend restarted', done_at = now()
                            WHERE status = 'sending' RETURNING id""").fetchall()
    if n:
        log.info("gateway: %d job(s) interrupted by a restart marked as errors", len(n))


async def dispatcher() -> None:
    try:
        await asyncio.to_thread(recover_after_restart)
    except Exception as e:
        log.error("gateway recovery failed: %s", e.__class__.__name__)
    while True:
        try:
            if not await dispatch_once():
                await asyncio.sleep(TICK_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error("gateway dispatcher error: %s", e.__class__.__name__)
            await asyncio.sleep(TICK_SECONDS)


def queued_count() -> int:
    with db.connection() as conn:
        return conn.execute("SELECT count(*) AS n FROM sos_jobs WHERE status = 'queued'").fetchone()["n"]


def delete_old_jobs(conn) -> None:
    conn.execute("DELETE FROM sos_jobs WHERE created_at < now() - make_interval(days => %s)", (cfg()["keep_jobs_days"],))


# ---------------------------------------------------------------- LAN discovery beacon
def _broadcast_addresses() -> set[str]:
    """255.255.255.255 plus the /24 broadcast of each local IPv4 (Windows sends the first only on one interface)."""
    out = {"255.255.255.255"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                out.add(ip.rsplit(".", 1)[0] + ".255")
    except OSError:
        pass
    return out


async def beacon() -> None:
    """Tells the gateway phone where this backend is, on whatever network the laptop is on now.
    Carries no secret: the phone verifies the address with /v1/gateway/hello before trusting it."""
    msg = json.dumps({"haven_gateway": 1, "port": S.API_PORT}).encode()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setblocking(False)
    try:
        while True:
            if S.GATEWAY_TOKEN:
                for addr in _broadcast_addresses():
                    try:
                        sock.sendto(msg, (addr, cfg()["discovery_udp_port"]))
                    except OSError:
                        pass   # no network right now
            await asyncio.sleep(cfg()["beacon_seconds"])
    finally:
        sock.close()
