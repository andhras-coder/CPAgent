import hashlib
import os
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from . import state as s, youtube

router = APIRouter()


def _int_env(name, default, minimum=1):
    try:
        value = int(os.getenv(name, ""))
    except (TypeError, ValueError):
        return default
    return value if value >= minimum else default


def normalize_origin(value):
    """Compare origins by scheme, host and port, not by exact string."""
    if not value:
        return None
    parts = urlsplit(value.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return None
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return f"{parts.scheme}://{parts.hostname.lower()}:{port}"


ORIGIN = os.getenv("CP_ORIGIN", "http://127.0.0.1:8000")
ORIGIN_KEY = normalize_origin(ORIGIN)
ALLOWED_ORIGINS = {ORIGIN_KEY} | {
    normalize_origin(item) for item in os.getenv("CP_ALLOWED_ORIGINS", "").split(",") if item.strip()
}
ALLOWED_ORIGINS.discard(None)
OWNER_KEY = os.getenv("CP_OWNER_KEY", "")
ALLOWED_EMAILS = {item.strip().lower() for item in os.getenv("CP_ALLOWED_EMAILS", "").split(",") if item.strip()}
LOCAL_CUSTOMER_ORIGIN = ORIGIN in {"http://localhost:8002", "http://127.0.0.1:8002"}
if s.HOSTED:
    origin = urlsplit(ORIGIN)
    if (origin.scheme != "https" or not origin.hostname or origin.username is not None
            or origin.path or origin.query or origin.fragment):
        raise RuntimeError("The hosted profile requires an exact HTTPS origin.")
if s.CUSTOMERS and (s.MODE != "local-media" or (
        not ORIGIN.startswith("https://") and not LOCAL_CUSTOMER_ORIGIN)):
    raise RuntimeError("Customer mode requires media processing and HTTPS or the local port 8002 test origin.")
if s.CUSTOMERS and LOCAL_CUSTOMER_ORIGIN and os.getenv("CP_CUSTOMER_PRIVATE_UPLOADS") == "0":
    raise RuntimeError("Local customer testing has live uploads disabled.")

COOKIE = "creatorpilot-customer" if s.CUSTOMERS else "creatorpilot"
OWNER_COOKIE = "creatorpilot-owner"
OAUTH_COOKIE = "creatorpilot-customer-oauth" if s.CUSTOMERS else "creatorpilot-oauth"
SIGNIN_COOKIE = "creatorpilot-signin"
SIGNIN_CALLBACK = "/api/auth/google/callback"
YOUTUBE_CALLBACK = "/api/youtube/callback"
SESSION_SECONDS = _int_env("CP_SESSION_SECONDS", 43_200, 300)
SESSION_TOUCH = max(60, SESSION_SECONDS // 4)
AUTHORIZATION_SECONDS = 300
LOGIN_WINDOW = _int_env("CP_LOGIN_WINDOW_SECONDS", 900, 60)
LOGIN_MAX = _int_env("CP_LOGIN_MAX_ATTEMPTS", 10)
OAUTH_MAX = _int_env("CP_OAUTH_MAX_PER_WINDOW", 30)


class Login(BaseModel):
    key: str = Field(max_length=1024)


@dataclass(frozen=True)
class PendingAuthorization:
    verifier: str
    expires: float
    session: str | None


def client_key(request: Request):
    return request.client.host if request.client else "unknown"


def _recent_failures(db, key):
    db.execute("DELETE FROM login_attempts WHERE at <= ?", (s.now() - LOGIN_WINDOW,))
    row = db.execute("SELECT COUNT(*) FROM login_attempts WHERE key = ? AND at > ?",
                     (key, s.now() - LOGIN_WINDOW)).fetchone()
    return row[0]


def check_login_budget(request: Request):
    with s.database() as db:
        if _recent_failures(db, client_key(request)) >= LOGIN_MAX:
            raise HTTPException(429, "Too many sign-in attempts. Wait a few minutes and try again.")


def record_login_failure(request: Request):
    with s.database() as db:
        db.execute("INSERT INTO login_attempts VALUES (?, ?)", (client_key(request), s.now()))


def clear_login_failures(request: Request):
    with s.database() as db:
        db.execute("DELETE FROM login_attempts WHERE key = ?", (client_key(request),))


class AuthorizationFlow:
    """Single-use OAuth state, stored in the database so restarts keep it."""

    def __init__(self, cookie: str, path: str, capacity: int, flow: str):
        self.cookie = cookie
        self.path = path
        self.capacity = capacity
        self.flow = flow

    @property
    def redirect_uri(self):
        return ORIGIN + self.path

    def start(self, request: Request, response: Response, *, sign_in=False, session=None):
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        try:
            url = youtube.authorization_url(self.redirect_uri, state, verifier, sign_in=sign_in)
        except youtube.YouTubeError as exc:
            raise HTTPException(409, str(exc)) from None
        now = s.now()
        with s.database() as db:
            db.execute("DELETE FROM oauth_states WHERE expires <= ?", (now,))
            count = db.execute("SELECT COUNT(*) FROM oauth_states WHERE flow = ?",
                               (self.flow,)).fetchone()[0]
            if count >= self.capacity:
                raise HTTPException(429, "Too many Google authorizations in progress. Try again shortly.")
            client = client_key(request)
            if _recent_failures(db, f"oauth:{client}") >= OAUTH_MAX:
                raise HTTPException(429, "Too many Google authorizations in progress. Try again shortly.")
            db.execute("INSERT INTO login_attempts VALUES (?, ?)", (f"oauth:{client}", now))
            db.execute("INSERT INTO oauth_states VALUES (?, ?, ?, ?, ?, ?)",
                       (state, verifier, self.flow, session, client, now + AUTHORIZATION_SECONDS))
        response.set_cookie(self.cookie, state, path=self.path, httponly=True, samesite="lax",
                            secure=ORIGIN.startswith("https://"), max_age=AUTHORIZATION_SECONDS)
        return {"url": url}

    def consume(self, request: Request, state: str, code: str) -> PendingAuthorization:
        if not state or not secrets.compare_digest(state.encode(), request.cookies.get(self.cookie, "").encode()):
            raise HTTPException(403, "Invalid Google authorization state")
        with s.database() as db:
            row = db.execute("SELECT verifier, expires, session FROM oauth_states "
                             "WHERE state = ? AND flow = ?", (state, self.flow)).fetchone()
            db.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
        if not row or row["expires"] <= s.now() or not code:
            raise HTTPException(403, "Google authorization expired or was declined. Start again from the dashboard.")
        return PendingAuthorization(row["verifier"], float(row["expires"]), row["session"])

    def finish(self):
        response = RedirectResponse("/", status_code=303, headers={"Referrer-Policy": "no-referrer"})
        response.delete_cookie(self.cookie, path=self.path)
        return response


signin_flow = AuthorizationFlow(SIGNIN_COOKIE, SIGNIN_CALLBACK, 100, "signin")
youtube_flow = AuthorizationFlow(OAUTH_COOKIE, YOUTUBE_CALLBACK, 20, "youtube")


def same_origin(request: Request):
    origin = normalize_origin(request.headers.get("origin", ""))
    if origin is not None:
        if origin in ALLOWED_ORIGINS:
            return
        raise HTTPException(403, "Invalid origin")
    if request.headers.get("sec-fetch-site") in {"same-origin", "none"}:
        return
    raise HTTPException(403, "Invalid origin")


def session_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _owner_session(token):
    if not token:
        return False
    digest = session_digest(token)
    with s.database(readonly=True) as db:
        row = db.execute("SELECT expires FROM owner_sessions WHERE digest = ?", (digest,)).fetchone()
    if not row or row["expires"] <= s.now():
        return False
    if row["expires"] - s.now() < SESSION_TOUCH:
        with s.database() as db:
            db.execute("UPDATE owner_sessions SET expires = ? WHERE digest = ?",
                       (s.now() + SESSION_SECONDS, digest))
    return True


def session_customer(token):
    if not token:
        return None
    if not s.CUSTOMERS:
        return s.LOCAL_OWNER if _owner_session(token) else None
    digest = session_digest(token)
    with s.database(readonly=True) as db:
        row = db.execute("SELECT customer_id, expires FROM customer_sessions WHERE digest = ?",
                         (digest,)).fetchone()
    if not row or row["expires"] <= s.now():
        return None
    if row["expires"] - s.now() < SESSION_TOUCH:
        with s.database() as db:
            db.execute("UPDATE customer_sessions SET expires = ? WHERE digest = ?",
                       (s.now() + SESSION_SECONDS, digest))
    return row["customer_id"]


def owner(request: Request):
    customer = session_customer(request.cookies.get(COOKIE, ""))
    if customer is None:
        raise HTTPException(401, "Sign-in required")
    if request.method not in {"GET", "HEAD"}:
        same_origin(request)
    return customer


def admin(request: Request):
    if not _owner_session(request.cookies.get(OWNER_COOKIE, "")):
        raise HTTPException(401, "Owner sign-in required")
    if request.method not in {"GET", "HEAD"}:
        same_origin(request)
    return True


@router.get("/api/auth/config")
def auth_config():
    return {"google": s.CUSTOMERS, "admin": len(OWNER_KEY) >= 32}


@router.post("/api/auth/login", dependencies=[Depends(same_origin)])
def login(body: Login, request: Request, response: Response):
    if len(OWNER_KEY) < 32:
        raise HTTPException(404, "Owner sign-in is not configured")
    check_login_budget(request)
    if not secrets.compare_digest(body.key.encode(), OWNER_KEY.encode()):
        record_login_failure(request)
        raise HTTPException(401, "Owner sign-in failed")
    clear_login_failures(request)
    token = secrets.token_urlsafe(32)
    now = s.now()
    with s.database() as db:
        db.execute("DELETE FROM owner_sessions WHERE expires <= ?", (now,))
        db.execute("INSERT INTO owner_sessions VALUES (?, ?)", (session_digest(token), now + SESSION_SECONDS))
    cookie = COOKIE if not s.CUSTOMERS else OWNER_COOKIE
    response.set_cookie(cookie, token, httponly=True, samesite="strict",
                        secure=ORIGIN.startswith("https://"), max_age=SESSION_SECONDS)
    return {"signed_in": True}


@router.post("/api/auth/logout", dependencies=[Depends(owner)])
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE, "")
    if s.CUSTOMERS:
        with s.database() as db:
            db.execute("DELETE FROM customer_sessions WHERE digest = ?", (session_digest(token),))
    else:
        with s.database() as db:
            db.execute("DELETE FROM owner_sessions WHERE digest = ?", (session_digest(token),))
    response.delete_cookie(COOKIE)
    return {"signed_in": False}


@router.get("/api/me", dependencies=[Depends(owner)])
def me(customer: str = Depends(owner)):
    with s.database(readonly=True) as db:
        channel = youtube.get_connection(db, customer)
    return {"mode": s.MODE, "cloud": False, "youtube": "private-test" if youtube.enabled() else "mock",
            "session_seconds": SESSION_SECONDS,
            "youtube_channel": {key: channel[key] for key in ("channel_id", "title")} if channel else None}


@router.post("/api/auth/google", dependencies=[Depends(same_origin)])
def google_signin(request: Request, response: Response):
    if not s.CUSTOMERS:
        raise HTTPException(404)
    return signin_flow.start(request, response, sign_in=True)


@router.get(SIGNIN_CALLBACK)
def google_callback(request: Request, state: str = "", code: str = ""):
    if not s.CUSTOMERS:
        raise HTTPException(404)
    pending = signin_flow.consume(request, state, code)
    try:
        identity = youtube.google_identity(code, signin_flow.redirect_uri, pending.verifier)
    except youtube.YouTubeError as exc:
        raise HTTPException(409, str(exc)) from None
    email = (identity.get("email") or "").strip().lower()
    if ALLOWED_EMAILS and email not in ALLOWED_EMAILS:
        raise HTTPException(403, "This pilot is limited to invited Google accounts.")
    token = secrets.token_urlsafe(32)
    with s.database() as db:
        now = s.now()
        db.execute("INSERT OR IGNORE INTO customers(id, created) VALUES (?, ?)", (identity["subject"], now))
        db.execute("UPDATE customers SET email = ?, name = ? WHERE id = ?",
                   (email or None, (identity.get("name") or "")[:200] or None, identity["subject"]))
        db.execute("DELETE FROM customer_sessions WHERE expires <= ? OR digest = ?",
                   (now, session_digest(request.cookies.get(COOKIE, ""))))
        db.execute("INSERT INTO customer_sessions VALUES (?, ?, ?)",
                   (session_digest(token), identity["subject"], now + SESSION_SECONDS))
    response = signin_flow.finish()
    response.set_cookie(COOKIE, token, httponly=True, secure=not LOCAL_CUSTOMER_ORIGIN,
                        samesite="lax", max_age=SESSION_SECONDS)
    return response


@router.post("/api/youtube/connect", dependencies=[Depends(owner)])
def youtube_connect(request: Request, response: Response):
    return youtube_flow.start(request, response, session=request.cookies.get(COOKIE))


@router.get(YOUTUBE_CALLBACK)
def youtube_callback(request: Request, state: str = "", code: str = ""):
    pending = youtube_flow.consume(request, state, code)
    token = pending.session or ""
    customer = session_customer(token)
    if not customer or (s.CUSTOMERS and not secrets.compare_digest(token, request.cookies.get(COOKIE, ""))):
        raise HTTPException(403, "YouTube connection expired. Start again from the dashboard.")
    try:
        youtube.connect(code, youtube_flow.redirect_uri, pending.verifier, customer)
    except youtube.YouTubeError as exc:
        raise HTTPException(409, str(exc)) from None
    return youtube_flow.finish()


@router.post("/api/youtube/disconnect", dependencies=[Depends(owner)])
def youtube_disconnect(customer: str = Depends(owner)):
    with s.database() as db:
        if db.execute("SELECT 1 FROM jobs WHERE customer_id = ? AND status IN "
                      "('APPROVED','UPLOADING_PRIVATE','VERIFYING_ASSETS')", (customer,)).fetchone():
            raise HTTPException(409, "Wait for the approved upload to finish before disconnecting.")
        if s.CUSTOMERS:
            db.execute("DELETE FROM customer_youtube WHERE customer_id = ?", (customer,))
        else:
            db.execute("DELETE FROM youtube_connection")
    return {"disconnected": True}
