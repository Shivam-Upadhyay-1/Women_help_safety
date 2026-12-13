"""Haven SMS/call gateway: runs on the spare Android phone inside Termux (with Termux:API).

It keeps one WebSocket open to the Haven backend, executes one job at a time (send an SMS or
start a call) and reports the result. The backend decides who, what and when; this script never
acts on anything else. See gateway_phone/README.md for setup.

Wi-Fi changes: with SERVER=auto (the default) the script finds the backend by itself on whatever
network the phone is on, in this order:
  1. the last address that worked (~/haven/last_server),
  2. the backend's UDP beacon on the local network,
  3. a scan of the phone's own /24 network for the API port.
Before it sends the token anywhere it asks that address to prove it knows the token
(/v1/gateway/hello), bound to the address it contacted. A stranger's laptop cannot pass this.

Config: ~/haven/gateway.env
  TOKEN=<same value as GATEWAY_TOKEN in the backend's .env>
  SERVER=auto                 # or a fixed ws://host:8000/v1/gateway/ws (wss:// when hosted online)
  PORT=8000                   # API port to look for when SERVER=auto
Set HAVEN_FAKE_TERMUX=1 to print jobs instead of sending (for testing on a computer).
"""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import time
from pathlib import Path

try:
    import websockets
except ImportError:
    sys.exit("Missing package: run  pip install websockets")

HOME = Path(os.getenv("HAVEN_HOME", Path.home() / "haven"))
ENV_FILE = HOME / "gateway.env"
LAST_SERVER = HOME / "last_server"
VERSION = 1
DISCOVERY_PORT = 47321
BEACON_WAIT_S = 7
SCAN_TIMEOUT_S = 0.8
SCAN_PARALLEL = 64
RETRY_S = 5
JOB_TIMEOUT_S = 30
SILENT_LIMIT_S = 60          # backend pings every 20 s; nothing for 60 s means the link is dead
FAKE = os.getenv("HAVEN_FAKE_TERMUX") == "1"
PHONE_OK = re.compile(r"\+91[6-9]\d{9}")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def mask(phone: str) -> str:
    return phone[:3] + "*" * max(0, len(phone) - 7) + phone[-4:] if phone else "-"


def load_env() -> dict:
    env = {"SERVER": "auto", "PORT": "8000", "TOKEN": ""}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip().upper()] = v.strip()
    for k in ("SERVER", "PORT", "TOKEN"):       # environment variables win (handy for testing)
        if os.getenv(f"HAVEN_{k}"):
            env[k] = os.environ[f"HAVEN_{k}"]
    return env


# ---------------------------------------------------------------- finding the backend
def expected_sig(token: str, nonce: str, host: str, port: int) -> str:
    return hmac.new(token.encode(), f"hello:{nonce}:{host}:{port}".encode(), hashlib.sha256).hexdigest()


async def http_get_json(host: str, port: int, path: str, timeout: float) -> dict | None:
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return None
    try:
        writer.write(f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n".encode())
        await writer.drain()
        # Read to the end (Connection: close): headers and body can arrive in separate packets.
        data = b""
        deadline = time.monotonic() + timeout + 1
        while len(data) < 16384:
            chunk = await asyncio.wait_for(reader.read(4096), max(0.05, deadline - time.monotonic()))
            if not chunk:
                break
            data += chunk
        head, _, body = data.partition(b"\r\n\r\n")
        if not head.startswith(b"HTTP/1.1 200"):
            return None
        return json.loads(body.decode("utf-8", "replace"))
    except (OSError, asyncio.TimeoutError, ValueError):
        return None
    finally:
        writer.close()


async def verify(host: str, port: int, token: str, timeout: float = 2.0) -> bool:
    """True only if this address proves it knows our token, for this exact address."""
    nonce = secrets.token_hex(16)
    r = await http_get_json(host, port, f"/v1/gateway/hello?nonce={nonce}", timeout)
    if not r or r.get("haven") != "gateway":
        return False
    return hmac.compare_digest(str(r.get("sig", "")), expected_sig(token, nonce, host, port))


def own_ip() -> str | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))     # sends nothing; picks the interface with the default route
        ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None
    finally:
        s.close()


async def from_beacon(token: str, wait_s: float = BEACON_WAIT_S) -> tuple[str, int] | None:
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("", DISCOVERY_PORT))
    except OSError as e:
        log("beacon: cannot listen:", e)
        sock.close()
        return None
    sock.setblocking(False)
    end = time.monotonic() + wait_s
    try:
        while time.monotonic() < end:
            try:
                data, (ip, _) = await asyncio.wait_for(loop.sock_recvfrom(sock, 512), end - time.monotonic())
            except (asyncio.TimeoutError, OSError):
                break
            try:
                port = int(json.loads(data).get("port"))
            except (ValueError, TypeError, AttributeError):
                continue
            if await verify(ip, port, token):
                return ip, port
    finally:
        sock.close()
    return None


async def from_scan(token: str, port: int) -> tuple[str, int] | None:
    me = own_ip()
    if not me:
        return None
    net = ipaddress.ip_network(f"{me}/24", strict=False)
    found: list[str] = []
    sem = asyncio.Semaphore(SCAN_PARALLEL)

    async def probe(ip: str):
        if found:
            return
        async with sem:
            if found:
                return
            if await verify(ip, port, token, SCAN_TIMEOUT_S):
                found.append(ip)

    log(f"scanning {net} for the backend on port {port}")
    await asyncio.gather(*(probe(str(h)) for h in net.hosts() if str(h) != me))
    return (found[0], port) if found else None


async def find_server(env: dict) -> str | None:
    token, port = env["TOKEN"], int(env.get("PORT") or 8000)
    if env["SERVER"].lower() != "auto":
        return env["SERVER"]
    if LAST_SERVER.exists():
        try:
            host, p = LAST_SERVER.read_text().strip().rsplit(":", 1)
            if await verify(host, int(p), token):
                return f"ws://{host}:{p}/v1/gateway/ws"
        except ValueError:
            pass
    hit = await from_beacon(token) or await from_scan(token, port)
    if not hit:
        return None
    HOME.mkdir(parents=True, exist_ok=True)
    LAST_SERVER.write_text(f"{hit[0]}:{hit[1]}")
    return f"ws://{hit[0]}:{hit[1]}/v1/gateway/ws"


# ---------------------------------------------------------------- jobs
async def run_cmd(*args: str) -> str:
    if FAKE:
        log("FAKE termux:", args[0], mask(args[-2] if args[0] == "termux-sms-send" else args[-1]))
        return "ok"
    try:
        p = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(p.communicate(), JOB_TIMEOUT_S)
    except FileNotFoundError:
        return "error: Termux:API not installed"
    except asyncio.TimeoutError:
        return "error: timed out"
    if p.returncode != 0:
        reason = (err or out).decode("utf-8", "replace").strip().splitlines()
        return "error: " + (reason[0][:80] if reason else f"exit {p.returncode}")
    return "ok"


async def do_job(msg: dict) -> str:
    action, to = msg.get("action"), str(msg.get("to") or "")
    if not PHONE_OK.fullmatch(to):
        return "error: bad number"
    if action == "sms":
        text = str(msg.get("text") or "")
        if not text or len(text) > 480:
            return "error: bad text"
        return await run_cmd("termux-sms-send", "-n", to, text)
    if action == "call":
        return await run_cmd("termux-telephony-call", to)
    return "error: unknown action"


async def session(url: str, token: str) -> None:
    sep = "&" if "?" in url else "?"
    async with websockets.connect(f"{url}{sep}token={token}", ping_interval=20, ping_timeout=20,
                                  open_timeout=10, max_size=64 * 1024) as ws:
        log("connected to", url.split("?")[0])
        await ws.send(json.dumps({"type": "hello", "device": socket.gethostname()[:40] or "spare-phone",
                                  "version": VERSION}))
        busy = asyncio.Lock()

        async def handle(msg: dict):
            async with busy:                       # one job at a time
                result = await do_job(msg)
                log(f"job {msg.get('job')} {msg.get('action')} to {mask(str(msg.get('to')))}: {result}")
                await ws.send(json.dumps({"type": "result", "job": msg.get("job"), "result": result}))

        while True:
            text = await asyncio.wait_for(ws.recv(), SILENT_LIMIT_S)
            try:
                msg = json.loads(text)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "ping":
                await ws.send('{"type": "pong"}')
            elif msg.get("type") == "job":
                asyncio.create_task(handle(msg))
            # anything else is ignored


async def main() -> None:
    env = load_env()
    if not env["TOKEN"]:
        sys.exit(f"No TOKEN in {ENV_FILE}. See gateway_phone/README.md.")
    log(f"Haven gateway v{VERSION} starting{' (FAKE mode: nothing is really sent)' if FAKE else ''}")
    while True:
        url = await find_server(env)
        if not url:
            log(f"backend not found on this network; trying again in {RETRY_S} s")
            await asyncio.sleep(RETRY_S)
            continue
        try:
            await session(url, env["TOKEN"])
        except asyncio.TimeoutError:
            log("no message from the backend for 60 s; reconnecting")
        except websockets.exceptions.InvalidStatus as e:
            log("backend refused the connection (wrong TOKEN?):", getattr(e.response, "status_code", "?"))
        except (OSError, websockets.exceptions.WebSocketException) as e:
            log("connection lost:", e.__class__.__name__)
        await asyncio.sleep(RETRY_S)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
