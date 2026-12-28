import asyncio
import json
import os
import secrets
import shutil
import sqlite3
import time
import re
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field, StrictBool

from . import media, state as s, youtube

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
ORIGIN = os.getenv("CP_ORIGIN", "http://127.0.0.1:8000")
OWNER_KEY = os.getenv("CP_OWNER_KEY", "")
COOKIE = "creatorpilot"
DUPLICATE_SOURCE = "This source already has a mock video record"
sessions: dict[str, float] = {}
uploading: set[UUID] = set()
oauth_pending: dict[str, tuple[str, str, float]] = {}
OAUTH_COOKIE = "creatorpilot-oauth"


class Login(BaseModel):
    key: str


class Intent(BaseModel):
    size: int = Field(gt=0, le=s.MAX_BYTES)
    request_key: UUID
    speech_language: Literal["auto", "en", "te"] = "auto"


class Approval(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(max_length=5000)
    made_for_kids: StrictBool
    altered_content: StrictBool
    license: str = Field(pattern="^(youtube|creativeCommon)$")
    notify_subscribers: StrictBool
    visibility: str = Field(pattern="^private$")
    live_private: StrictBool = False


class CaptionEdits(BaseModel):
    en: str = Field(max_length=200_000)
    te: str = Field(max_length=200_000)


def same_origin(request: Request):
    if request.headers.get("origin") != ORIGIN:
        raise HTTPException(403, "Invalid origin")


def owner(request: Request):
    token = request.cookies.get(COOKIE, "")
    if sessions.get(token, 0) <= time.monotonic():
        raise HTTPException(401, "Owner sign-in required")
    if request.method not in {"GET", "HEAD"}:
        same_origin(request)


def lookup(db, job_id):
    row = db.execute("SELECT * FROM jobs WHERE id = ?", (str(job_id),)).fetchone()
    if row is None:
        raise HTTPException(404, "Job not found")
    return row


def public_job(row):
    return {key: row[key] for key in (
        "id", "size", "created", "updated", "status", "error", "video_id"
    )}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/auth/login", dependencies=[Depends(same_origin)])
def login(body: Login, response: Response):
    if len(OWNER_KEY) < 32 or not secrets.compare_digest(body.key.encode(), OWNER_KEY.encode()):
        raise HTTPException(401, "Owner sign-in failed")
    for key, expires in list(sessions.items()):
        if expires <= time.monotonic():
            sessions.pop(key, None)
    if len(sessions) >= 20:
        raise HTTPException(429, "Too many active sessions")
    token = secrets.token_urlsafe(32)
    sessions[token] = time.monotonic() + 3600
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict",
                        secure=ORIGIN.startswith("https:"), max_age=3600)
    return {"signed_in": True}


@app.post("/api/auth/logout", dependencies=[Depends(owner)])
def logout(request: Request, response: Response):
    sessions.pop(request.cookies[COOKIE], None)
    response.delete_cookie(COOKIE)
    return {"signed_in": False}


@app.get("/api/me", dependencies=[Depends(owner)])
def me():
    with s.database() as db:
        channel = youtube.get_connection(db)
    return {"mode": s.MODE, "cloud": False, "youtube": "private-test" if youtube.enabled() else "mock",
            "youtube_channel": dict(channel) if channel else None}


@app.post("/api/youtube/connect", dependencies=[Depends(owner)])
def youtube_connect(request: Request, response: Response):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    try:
        url = youtube.authorization_url(ORIGIN + "/api/youtube/callback", state, verifier)
    except youtube.YouTubeError as exc:
        raise HTTPException(409, str(exc)) from None
    now = time.monotonic()
    for key, (_, _, expires) in list(oauth_pending.items()):
        if expires <= now or key == request.cookies.get(OAUTH_COOKIE):
            oauth_pending.pop(key, None)
    if len(oauth_pending) >= 20:
        raise HTTPException(429, "Too many pending YouTube connections")
    oauth_pending[state] = (request.cookies[COOKIE], verifier, now + 300)
    response.set_cookie(OAUTH_COOKIE, state, path="/api/youtube/callback", httponly=True,
                        samesite="lax", secure=ORIGIN.startswith("https:"), max_age=300)
    return {"url": url}


@app.get("/api/youtube/callback")
def youtube_callback(request: Request, state: str = "", code: str = ""):
    if not state or not secrets.compare_digest(state.encode(), request.cookies.get(OAUTH_COOKIE, "").encode()):
        raise HTTPException(403, "Invalid YouTube connection state")
    pending = oauth_pending.pop(state, None)
    if not pending or pending[2] <= time.monotonic() or sessions.get(pending[0], 0) <= time.monotonic():
        raise HTTPException(403, "YouTube connection expired. Start again from the dashboard.")
    if not code:
        raise HTTPException(400, "YouTube authorization was declined. Return to the dashboard to retry.")
    try:
        youtube.connect(code, ORIGIN + "/api/youtube/callback", pending[1])
    except youtube.YouTubeError as exc:
        raise HTTPException(409, str(exc), headers={"Referrer-Policy": "no-referrer"}) from None
    response = RedirectResponse("/", status_code=303, headers={"Referrer-Policy": "no-referrer"})
    response.delete_cookie(OAUTH_COOKIE, path="/api/youtube/callback")
    return response


@app.post("/api/youtube/disconnect", dependencies=[Depends(owner)])
def youtube_disconnect():
    with s.database() as db:
        if db.execute("SELECT 1 FROM jobs WHERE status IN "
                      "('APPROVED','UPLOADING_PRIVATE','VERIFYING_ASSETS')").fetchone():
            raise HTTPException(409, "Wait for the approved upload to finish before disconnecting.")
        db.execute("DELETE FROM youtube_connection")
    return {"disconnected": True}


@app.get("/api/limits", dependencies=[Depends(owner)])
def limits():
    return {"max_upload_bytes": s.MAX_BYTES, "max_duration_seconds": s.MAX_DURATION,
            "max_width": 1280, "max_height": 720, "active_jobs": 1}


@app.post("/api/jobs/upload-intent", dependencies=[Depends(owner)])
def intent(body: Intent):
    with s.database() as db:
        key = str(body.request_key)
        existing = db.execute("SELECT * FROM jobs WHERE request_key = ?", (key,)).fetchone()
        if existing:
            language = db.execute("SELECT language FROM job_languages WHERE job_id = ?",
                                  (existing["id"],)).fetchone()
            if existing["size"] != body.size or (language[0] if language else "auto") != body.speech_language:
                raise HTTPException(409, "Request key already used")
            return public_job(existing)
        job_id = str(uuid4())
        try:
            db.execute("INSERT INTO jobs(id, request_key, size, created, updated, status)"
                       " VALUES (?, ?, ?, ?, ?, 'UPLOADING')", (job_id, key, body.size, s.now(), s.now()))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "An active job already exists") from None
        db.execute("INSERT INTO job_languages VALUES (?, ?)", (job_id, body.speech_language))
        s.transition(db, job_id, "UPLOADING")
        return public_job(lookup(db, job_id))


@app.put("/api/jobs/{job_id}/source", dependencies=[Depends(owner)])
async def upload(job_id: UUID, request: Request):
    if job_id in uploading:
        raise HTTPException(409, "Source transfer is already running")
    uploading.add(job_id)
    try:
        async with asyncio.timeout(180):
            return await receive_source(job_id, request)
    except TimeoutError:
        raise HTTPException(408, "Source transfer timed out") from None
    finally:
        uploading.discard(job_id)


async def receive_source(job_id: UUID, request: Request):
    with s.database() as db:
        job = lookup(db, job_id)
        if job["status"] != "UPLOADING" or job["created"] + s.LIFETIME <= s.now():
            raise HTTPException(409, "Upload is closed")
        if request.headers.get("content-length") != str(job["size"]):
            raise HTTPException(400, "Content length must match upload intent")
        if shutil.disk_usage(s.ROOT).free < job["size"] + 64_000_000:
            raise HTTPException(507, "Insufficient local staging space")
    folder = s.ROOT / str(job_id)
    folder.mkdir(exist_ok=True)
    partial = folder / f"{uuid4()}.part"
    received = 0
    try:
        with partial.open("xb") as target:
            async for chunk in request.stream():
                received += len(chunk)
                if received > job["size"]:
                    raise HTTPException(413, "Upload exceeds declared size")
                target.write(chunk)
            target.flush()
            os.fsync(target.fileno())
        if received != job["size"]:
            raise HTTPException(400, "Upload is incomplete")
        with s.database() as db:
            current = lookup(db, job_id)
            if current["status"] != "UPLOADING" or current["created"] + s.LIFETIME <= s.now():
                raise HTTPException(409, "Upload is closed")
            source = folder / "original.mp4"
            if source.exists():
                raise HTTPException(409, "Source already received")
            partial.replace(source)
    finally:
        partial.unlink(missing_ok=True)
    return {"received": received}


@app.post("/api/jobs/{job_id}/complete-upload", dependencies=[Depends(owner)])
def finalize(job_id: UUID):
    with s.database() as db:
        row = lookup(db, job_id)
        if row["status"] != "UPLOADING":
            if row["error"] == DUPLICATE_SOURCE:
                raise HTTPException(409, DUPLICATE_SOURCE)
            return public_job(row)
        source = s.ROOT / str(job_id) / "original.mp4"
        if row["created"] + s.LIFETIME <= s.now() or not source.is_file() or source.stat().st_size != row["size"]:
            raise HTTPException(409, "No complete current upload")
        digest = s.source_hash(source)
        live_candidate = youtube.enabled() and digest == youtube.authorized_digest()
        duplicate = db.execute(
            "SELECT 1 FROM jobs WHERE digest = ? AND id != ? AND video_id IS NOT NULL "
            "AND (? = 0 OR video_id NOT LIKE 'mock-%')",
            (digest, str(job_id), live_candidate),
        ).fetchone()
        if duplicate:
            s.transition(db, str(job_id), "CLEANUP_PENDING", error=DUPLICATE_SOURCE)
        else:
            s.transition(db, str(job_id), "QUEUED", digest=digest)
            return public_job(lookup(db, job_id))
    raise HTTPException(409, DUPLICATE_SOURCE)


@app.get("/api/jobs", dependencies=[Depends(owner)])
def jobs():
    with s.database() as db:
        rows = db.execute("SELECT * FROM jobs ORDER BY created DESC, rowid DESC LIMIT 50")
        return [public_job(row) for row in rows]


@app.get("/api/jobs/{job_id}", dependencies=[Depends(owner)])
def job_details(job_id: UUID):
    with s.database() as db:
        row = lookup(db, job_id)
        events = db.execute("SELECT at, status FROM events WHERE job_id = ? ORDER BY seq", (str(job_id),))
        return {**public_job(row), "events": [dict(event) for event in events]}


@app.get("/api/jobs/{job_id}/preview", dependencies=[Depends(owner)])
def preview(job_id: UUID):
    with s.database() as db:
        row = lookup(db, job_id)
        if row["status"] != "AWAITING_APPROVAL":
            raise HTTPException(409, "Review is unavailable")
        draft = json.loads(row["metadata"])
        draft["live_eligible"] = (bool(youtube.get_connection(db)) and bool(row["digest"])
                                  and row["digest"] == youtube.authorized_digest())
        return draft


@app.put("/api/jobs/{job_id}/captions", dependencies=[Depends(owner)])
def edit_captions(job_id: UUID, body: CaptionEdits):
    with s.database() as db:
        row = lookup(db, job_id)
        if row["status"] != "AWAITING_APPROVAL" or row["created"] + s.LIFETIME <= s.now():
            raise HTTPException(409, "Job is outside the review window")
        draft = json.loads(row["metadata"])
        folder = s.ROOT / str(job_id)
        try:
            tracks = {language: media.parse_srt(text) for language, text in body.model_dump().items()}
            duration = draft.get("duration")
            if duration is None:
                duration = media.inspect_media(folder)[0] if s.MODE == "local-media" else 10
            media.write_captions(folder, tracks, duration)
        except media.MediaError as exc:
            raise HTTPException(422, str(exc)) from None
        draft.update(caption_issue=None, duration=duration)
        db.execute("UPDATE jobs SET metadata = ? WHERE id = ?",
                   (json.dumps(draft, ensure_ascii=False), str(job_id)))
        draft["live_eligible"] = (bool(youtube.get_connection(db)) and bool(row["digest"])
                                  and row["digest"] == youtube.authorized_digest())
        return draft


@app.get("/api/jobs/{job_id}/preview/{asset}", dependencies=[Depends(owner)])
def preview_asset(job_id: UUID, asset: str):
    allowed = {"thumbnail.jpg": "image/jpeg", "te.srt": "text/plain", "en.srt": "text/plain"}
    if s.MODE == "local-media":
        allowed["original.mp4"] = "video/mp4"
    vtt = asset in {"en.vtt", "te.vtt"} and s.MODE == "local-media"
    with s.database() as db:
        row = lookup(db, job_id)
        if row["status"] != "AWAITING_APPROVAL" or (not vtt and asset not in allowed):
            raise HTTPException(404, "Preview asset is unavailable")
        path = s.ROOT / str(job_id) / (asset.replace(".vtt", ".srt") if vtt else asset)
        if not path.is_file():
            raise HTTPException(404, "Preview asset is unavailable")
        if vtt:
            srt = path.read_text(encoding="utf-8")
            converted = re.sub(r"^(\d\d:\d\d:\d\d),(\d\d\d) --> (\d\d:\d\d:\d\d),(\d\d\d)$",
                               r"\1.\2 --> \3.\4", srt, flags=re.MULTILINE)
            return Response("WEBVTT\n\n" + converted, media_type="text/vtt",
                            headers={"Cache-Control": "no-store"})
    return FileResponse(path, media_type=allowed[asset], headers={"Cache-Control": "no-store"})


@app.post("/api/jobs/{job_id}/approve", dependencies=[Depends(owner)])
def approve(job_id: UUID, body: Approval):
    if not body.title.strip() or any(char in body.title + body.description for char in "<>"):
        raise HTTPException(422, "Use a nonempty title and plain text")
    if len(body.description.encode()) > 5000:
        raise HTTPException(422, "Description exceeds 5000 UTF-8 bytes")
    with s.database() as db:
        row = lookup(db, job_id)
        if row["status"] != "AWAITING_APPROVAL" or row["created"] + s.LIFETIME <= s.now():
            raise HTTPException(409, "Job is outside the approval window")
        folder = s.ROOT / str(job_id)
        if any(not (folder / f"{language}.srt").is_file() for language in ("en", "te")):
            raise HTTPException(409, "Save valid English and Telugu captions before approval")
        policy = {"policy": "local-mock-v1"}
        if body.live_private:
            channel = youtube.get_connection(db)
            if not channel or not row["digest"] or row["digest"] != youtube.authorized_digest():
                raise HTTPException(409, "This exact file and channel must be authorized for a private test.")
            if body.notify_subscribers:
                raise HTTPException(422, "Choose No for subscriber notifications in a private test.")
            if db.execute("SELECT 1 FROM youtube_attempts WHERE channel_id = ? AND digest = ?",
                          (channel["channel_id"], row["digest"])).fetchone():
                raise HTTPException(409, "This file already had a live test attempt. Check YouTube Studio.")
            policy = {"policy": "youtube-private-test-v1", "channel_id": channel["channel_id"],
                      "digest": row["digest"]}
        s.transition(db, str(job_id), "APPROVED", consent=json.dumps(
            {**policy, "approved_at": s.now(), **body.model_dump()}
        ))
        return public_job(lookup(db, job_id))


@app.post("/api/jobs/{job_id}/cancel", dependencies=[Depends(owner)])
def cancel(job_id: UUID):
    if job_id in uploading:
        raise HTTPException(409, "Wait for source transfer to end")
    with s.database() as db:
        row = lookup(db, job_id)
        if row["lease"] or row["status"] not in {"UPLOADING", "QUEUED", "AWAITING_APPROVAL", "APPROVED"}:
            raise HTTPException(409, "Job is past the cancellable stage")
        s.transition(db, str(job_id), "CLEANUP_PENDING", error="cancelled")
        return public_job(lookup(db, job_id))


DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"


@app.get("/")
def dashboard():
    page = DIST / "index.html"
    if not page.is_file():
        return Response("Build the frontend with npm run build.", status_code=503)
    return FileResponse(page)


@app.get("/assets/{filename}")
def asset_file(filename: str):
    if not filename.isascii() or any(not (char.isalnum() or char in "-_.") for char in filename):
        raise HTTPException(404)
    file = DIST / "assets" / filename
    if filename in {".", ".."} or not file.is_file():
        raise HTTPException(404)
    return FileResponse(file)
