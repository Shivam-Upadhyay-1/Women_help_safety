"""Email login codes, sessions and outgoing email (task 6.1, owner decision: email accounts)."""
import hashlib
import hmac
import logging
import os
import re
import secrets
import smtplib
import threading
from email.mime.text import MIMEText

from ..settings import ADMIN_EMAILS, EMAIL_MODE, SESSION_SECRET

log = logging.getLogger("haven")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CODE_MINUTES = 10
SESSION_DAYS = 30
MAX_ATTEMPTS = 5


class AuthError(Exception):
    pass


def _hash(value: str) -> str:
    key = (SESSION_SECRET or "dev-only-secret").encode()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def normalise_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email) or len(email) > 254:
        raise AuthError("Enter a valid email address.")
    return email


def send_email(conn, to: str, subject: str, body: str) -> None:
    """EMAIL_MODE=log (default): write to the server log only. EMAIL_MODE=smtp: send via the Gmail account in .env."""
    conn.execute("INSERT INTO email_log (to_email, subject, mode) VALUES (%s, %s, %s)", (to, subject, EMAIL_MODE))
    if EMAIL_MODE != "smtp":
        log.warning("EMAIL (log mode, not sent) to=%s subject=%s\n%s", to, subject, body)
        return
    sender, password = os.getenv("ALERT_SENDER_EMAIL"), os.getenv("ALERT_APP_PASSWORD")
    if not sender or not password:
        log.error("EMAIL_MODE=smtp but ALERT_SENDER_EMAIL / ALERT_APP_PASSWORD are not set; email not sent")
        return

    def _send():
        try:
            msg = MIMEText(body)
            msg["Subject"], msg["From"], msg["To"] = subject, sender, to
            with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as server:
                server.starttls()
                server.login(sender, password)
                server.send_message(msg)
        except Exception as e:  # never let email failure break the request
            log.error("Email to %s failed: %s", to, e.__class__.__name__)

    threading.Thread(target=_send, daemon=True).start()


def request_code(conn, email: str) -> None:
    email = normalise_email(email)
    recent = conn.execute("""SELECT 1 FROM login_codes WHERE email = %s
                             AND expires_at > now() + make_interval(mins => %s) - interval '60 seconds'""",
                          (email, CODE_MINUTES)).fetchone()
    if recent:
        raise AuthError("A code was sent less than a minute ago. Please wait.")
    code = f"{secrets.randbelow(1_000_000):06d}"
    conn.execute("""INSERT INTO login_codes (email, code_hash, expires_at, attempts)
                    VALUES (%s, %s, now() + make_interval(mins => %s), 0)
                    ON CONFLICT (email) DO UPDATE SET code_hash = EXCLUDED.code_hash,
                      expires_at = EXCLUDED.expires_at, attempts = 0""", (email, _hash(code), CODE_MINUTES))
    send_email(conn, email, "Your Haven sign-in code",
               f"Your Haven sign-in code is {code}. It expires in {CODE_MINUTES} minutes.\n"
               "If you did not ask for it, ignore this email.")


def verify_code(conn, email: str, code: str) -> tuple[str, dict]:
    email = normalise_email(email)
    row = conn.execute("SELECT code_hash, expires_at > now() AS live, attempts FROM login_codes WHERE email = %s",
                       (email,)).fetchone()
    if not row or not row["live"]:
        raise AuthError("This code has expired. Ask for a new one.")
    if row["attempts"] >= MAX_ATTEMPTS:
        raise AuthError("Too many wrong codes. Ask for a new one.")
    if not hmac.compare_digest(row["code_hash"], _hash((code or "").strip())):
        conn.execute("UPDATE login_codes SET attempts = attempts + 1 WHERE email = %s", (email,))
        raise AuthError("That code is not right.")
    conn.execute("DELETE FROM login_codes WHERE email = %s", (email,))
    user = conn.execute("""INSERT INTO users (email, is_admin) VALUES (%s, %s)
                           ON CONFLICT (email) DO UPDATE SET is_admin = users.is_admin OR EXCLUDED.is_admin
                           RETURNING *""", (email, email in ADMIN_EMAILS)).fetchone()
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s, %s, now() + make_interval(days => %s))",
                 (_hash(token), user["id"], SESSION_DAYS))
    return token, public_user(user)


def new_session(conn, user_id: int) -> str:
    """A new, separate session for an already signed-in user. It gives nothing the caller does not already
    have, and signing it out leaves the original session alone (used for one session per browser tab)."""
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s, %s, now() + make_interval(days => %s))",
                 (_hash(token), user_id, SESSION_DAYS))
    return token


def user_for_token(conn, token: str | None) -> dict | None:
    if not token:
        return None
    return conn.execute("""SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
                           WHERE s.token_hash = %s AND s.expires_at > now()""", (_hash(token),)).fetchone()


def sign_out(conn, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = %s", (_hash(token),))


def public_user(u: dict) -> dict:
    return {"id": u["id"], "email": u["email"], "name": u["name"], "is_admin": u["is_admin"],
            "consent_location": u["consent_location"], "consent_presence": u["consent_presence"],
            "created_at": u["created_at"].isoformat()}


def delete_account(conn, user_id: int) -> None:
    """DPDP: withdrawal and deletion. Reports stay but lose their link to the person."""
    conn.execute("DELETE FROM users WHERE id = %s", (user_id,))
