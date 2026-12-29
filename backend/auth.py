import hashlib
import os
import secrets
import time
from dataclasses import dataclass
from threading import Lock
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from . import state as s, youtube

router = APIRouter()
ORIGIN = os.getenv("CP_ORIGIN", "http://127.0.0.1:8000")
OWNER_KEY = os.getenv("CP_OWNER_KEY", "")
LOCAL_CUSTOMER_ORIGIN = ORIGIN in {"http://localhost:8002", "http://127.0.0.1:8002"}
if s.HOSTED:
    origin = urlsplit(ORIGIN)
    if (origin.scheme != "https" or not origin.hostname or origin.username is not None
            or origin.path or origin.query or origin.fragment):
        raise RuntimeError("The hosted profile requires an exact HTTPS origin.")
if s.CUSTOMERS and (s.MODE != "local-media" or (
        not ORIGIN.startswith("https://") and not LOCAL_CUSTOMER_ORIGIN)):
    raise RuntimeError("Customer mode requires media processing and HTTPS or the local port 8002 test origin.")
if s.CUSTOMERS and LOCAL_CUSTOMER_ORIGIN and os.getenv("CP_CUSTOMER_PRIVATE_UPLOADS") == "1":
    raise RuntimeError("Local customer testing has private uploads disabled.")
COOKIE = "creatorpilot-customer" if s.CUSTOMERS else "creatorpilot"
sessions: dict[str, float] = {}
OAUTH_COOKIE = "creatorpilot-customer-oauth" if s.CUSTOMERS else "creatorpilot-oauth"
SIGNIN_COOKIE = "creatorpilot-signin"
SIGNIN_CALLBACK = "/api/auth/google/callback"
YOUTUBE_CALLBACK = "/api/youtube/callback"
SESSION_SECONDS = 3600
AUTHORIZATION_SECONDS = 300
session_lock = Lock()


class Login(BaseModel):
    key: str = Field(max_length=1024)


@dataclass(frozen=True)
class PendingAuthorization:
    verifier: str
    expires: float
    session: str | None


class AuthorizationFlow:
    """Process-local, single-use OAuth state for one callback."""

    def __init__(self, cookie: str, path: str, capacity: int):
        self.cookie = cookie
        self.path = path
        self.capacity = capacity
        self.pending: dict[str, PendingAuthorization] = {}
        self.lock = Lock()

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
        with self.lock:
            now = time.monotonic()
            for key, pending in list(self.pending.items()):
                if pending.expires <= now or key == request.cookies.get(self.cookie):
                    self.pending.pop(key, None)
            if len(self.pending) >= self.capacity:
                raise HTTPException(429, "Too many Google authorizations in progress. Try again shortly.")
            self.pending[state] = PendingAuthorization(verifier, now + AUTHORIZATION_SECONDS, session)
        response.set_cookie(self.cookie, state, path=self.path, httponly=True, samesite="lax",
                            secure=ORIGIN.startswith("https://"), max_age=AUTHORIZATION_SECONDS)
        return {"url": url}

    def consume(self, request: Request, state: str, code: str) -> PendingAuthorization:
        if not state or not secrets.compare_digest(state.encode(), request.cookies.get(self.cookie, "").encode()):
            raise HTTPException(403, "Invalid Google authorization state")
        with self.lock:
            pending = self.pending.pop(state, None)
        if not pending or pending.expires <= time.monotonic() or not code:
            raise HTTPException(403, "Google authorization expired or was declined. Start again from the dashboard.")
        return pending

    def finish(self):
        response = RedirectResponse("/", status_code=303, headers={"Referrer-Policy": "no-referrer"})
        response.delete_cookie(self.cookie, path=self.path)
        return response


signin_flow = AuthorizationFlow(SIGNIN_COOKIE, SIGNIN_CALLBACK, 100)
youtube_flow = AuthorizationFlow(OAUTH_COOKIE, YOUTUBE_CALLBACK, 20)


def same_origin(request: Request):
    if request.headers.get("origin") != ORIGIN:
        raise HTTPException(403, "Invalid origin")


def session_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def session_customer(token):
    if not token:
        return None
    if not s.CUSTOMERS:
        with session_lock:
            return s.LOCAL_OWNER if sessions.get(token, 0) > time.monotonic() else None
    with s.database() as db:
        row = db.execute("SELECT customer_id FROM customer_sessions WHERE digest = ? AND expires > ?",
                         (session_digest(token), s.now())).fetchone()
    return row["customer_id"] if row else None


def owner(request: Request):
    customer = session_customer(request.cookies.get(COOKIE, ""))
    if customer is None:
        raise HTTPException(401, "Sign-in required")
    if request.method not in {"GET", "HEAD"}:
        same_origin(request)
    return customer


@router.get("/api/auth/config")
def auth_config():
    return {"google": s.CUSTOMERS}


@router.post("/api/auth/login", dependencies=[Depends(same_origin)])
def login(body: Login, response: Response):
    if s.CUSTOMERS:
        raise HTTPException(404)
    if len(OWNER_KEY) < 32 or not secrets.compare_digest(body.key.encode(), OWNER_KEY.encode()):
        raise HTTPException(401, "Owner sign-in failed")
    token = secrets.token_urlsafe(32)
    with session_lock:
        now = time.monotonic()
        for key, expires in list(sessions.items()):
            if expires <= now:
                sessions.pop(key, None)
        if len(sessions) >= 20:
            raise HTTPException(429, "Too many active sessions")
        sessions[token] = now + SESSION_SECONDS
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict",
                        secure=ORIGIN.startswith("https://"), max_age=SESSION_SECONDS)
    return {"signed_in": True}


@router.post("/api/auth/logout", dependencies=[Depends(owner)])
def logout(request: Request, response: Response):
    token = request.cookies[COOKIE]
    if s.CUSTOMERS:
        with s.database() as db:
            db.execute("DELETE FROM customer_sessions WHERE digest = ?", (session_digest(token),))
    else:
        with session_lock:
            sessions.pop(token, None)
    response.delete_cookie(COOKIE)
    return {"signed_in": False}


@router.get("/api/me", dependencies=[Depends(owner)])
def me(customer: str = Depends(owner)):
    with s.database() as db:
        channel = youtube.get_connection(db, customer)
    return {"mode": s.MODE, "cloud": False, "youtube": "private-test" if youtube.enabled() else "mock",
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
        customer = youtube.google_subject(code, signin_flow.redirect_uri, pending.verifier)
    except youtube.YouTubeError as exc:
        raise HTTPException(409, str(exc)) from None
    token = secrets.token_urlsafe(32)
    with s.database() as db:
        now = s.now()
        db.execute("INSERT OR IGNORE INTO customers VALUES (?, ?)", (customer, now))
        db.execute("DELETE FROM customer_sessions WHERE expires <= ? OR digest = ?",
                   (now, session_digest(request.cookies.get(COOKIE, ""))))
        db.execute("INSERT INTO customer_sessions VALUES (?, ?, ?)",
                   (session_digest(token), customer, now + SESSION_SECONDS))
    response = signin_flow.finish()
    response.set_cookie(COOKIE, token, httponly=True, secure=not LOCAL_CUSTOMER_ORIGIN,
                        samesite="lax", max_age=SESSION_SECONDS)
    return response


@router.post("/api/youtube/connect", dependencies=[Depends(owner)])
def youtube_connect(request: Request, response: Response):
    return youtube_flow.start(request, response, session=request.cookies[COOKIE])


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


