import asyncio
import json
import os
import shutil
import re
import sqlite3
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, StrictBool

from . import admission, auth, media, state as s, youtube
from .auth import owner

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
DUPLICATE_SOURCE = "This source already has a mock video record"
UPLOAD_BUFFER = 4 * 1024 * 1024
uploading: set[UUID] = set()
app.include_router(auth.router)


def _int_env(name, default, minimum=1):
    try:
        value = int(os.getenv(name, ""))
    except (TypeError, ValueError):
        return default
    return value if value >= minimum else default


INTENT_WINDOW = 3600
INTENT_MAX = _int_env("CP_MAX_INTENTS_PER_HOUR", 20)


@app.middleware("http")
async def response_security(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    errors = [{"loc": error["loc"], "type": error["type"]} for error in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)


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
    channel_id: str | None = Field(default=None, max_length=24)


class CaptionEdits(BaseModel):
    en: str = Field(max_length=200_000)
    te: str = Field(max_length=200_000)


class Reconcile(BaseModel):
    confirmed_not_uploaded: StrictBool = False


def lookup(db, job_id, customer=s.LOCAL_OWNER):
    row = db.execute("SELECT * FROM jobs WHERE id = ? AND customer_id = ?", (str(job_id), customer)).fetchone()
    if row is None:
        raise HTTPException(404, "Job not found")
    return row


def public_job(row):
    return {key: row[key] for key in (
        "id", "size", "created", "updated", "status", "error", "video_id"
    )}


def check_intent_rate(db, customer):
    recent = db.execute("SELECT COUNT(*) FROM jobs WHERE customer_id = ? AND created > ?",
                        (customer, s.now() - INTENT_WINDOW)).fetchone()[0]
    if recent >= INTENT_MAX:
        raise HTTPException(429, "Too many uploads started recently. Try again later.")


@app.get("/health")
def health():
    try:
        with s.database(readonly=True) as db:
            db.execute("SELECT mode FROM runtime WHERE singleton = 1").fetchone()
            row = db.execute("SELECT checked FROM worker_health WHERE singleton = 1").fetchone()
    except (sqlite3.Error, OSError):
        return JSONResponse({"status": "error", "database": "unavailable"}, status_code=503)
    return {"status": "ok", "database": "ok",
            "worker_age_seconds": (s.now() - row["checked"]) if row else None}


@app.get("/api/limits", dependencies=[Depends(owner)])
def limits():
    return {"max_upload_bytes": s.MAX_BYTES, "max_duration_seconds": s.MAX_DURATION,
            "max_width": s.MAX_WIDTH, "max_height": s.MAX_HEIGHT, "active_jobs": 1,
            "session_seconds": auth.SESSION_SECONDS}


@app.post("/api/jobs/upload-intent")
def intent(body: Intent, customer: str = Depends(owner)):
    with s.database() as db:
        key = f"{customer}:{body.request_key}" if s.CUSTOMERS else str(body.request_key)
        existing = db.execute("SELECT * FROM jobs WHERE request_key = ? AND customer_id = ?", (key, customer)).fetchone()
        if existing:
            language = db.execute("SELECT language FROM job_languages WHERE job_id = ?",
                                  (existing["id"],)).fetchone()
            if existing["size"] != body.size or (language[0] if language else "auto") != body.speech_language:
                raise HTTPException(409, "Request key already used")
            return public_job(existing)
        check_intent_rate(db, customer)
        job_id = str(uuid4())
        try:
            db.execute("INSERT INTO jobs(id, request_key, size, created, updated, status, customer_id)"
                       " VALUES (?, ?, ?, ?, ?, 'UPLOADING', ?)", (job_id, key, body.size, s.now(), s.now(), customer))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "An active job already exists") from None
        db.execute("INSERT INTO job_languages VALUES (?, ?)", (job_id, body.speech_language))
        s.transition(db, job_id, "UPLOADING")
        return public_job(lookup(db, job_id, customer))


@app.put("/api/jobs/{job_id}/source")
async def upload(job_id: UUID, request: Request, customer: str = Depends(owner)):
    with s.database(readonly=True) as db:
        lookup(db, job_id, customer)
    if job_id in uploading:
        raise HTTPException(409, "Source transfer is already running")
    uploading.add(job_id)
    try:
        async with asyncio.timeout(600):
            return await receive_source(job_id, request, customer)
    except TimeoutError:
        raise HTTPException(408, "Source transfer timed out") from None
    finally:
        uploading.discard(job_id)


async def receive_source(job_id: UUID, request: Request, customer: str):
    with s.database(readonly=True) as db:
        job = lookup(db, job_id, customer)
        if job["status"] != "UPLOADING" or job["created"] + s.LIFETIME <= s.now():
            raise HTTPException(409, "Upload is closed")
        if request.headers.get("content-length") != str(job["size"]):
            raise HTTPException(400, "Content length must match upload intent")
        headroom = max(64_000_000, job["size"])
        if shutil.disk_usage(s.ROOT).free < job["size"] + headroom:
            raise HTTPException(507, "Insufficient local staging space")
    folder = s.ROOT / str(job_id)
    folder.mkdir(exist_ok=True)
    partial = folder / f"{uuid4()}.part"
    received = 0
    try:
        with partial.open("xb") as target:
            buffer = bytearray()
            async for chunk in request.stream():
                received += len(chunk)
                if received > job["size"]:
                    raise HTTPException(413, "Upload exceeds declared size")
                buffer.extend(chunk)
                if len(buffer) >= UPLOAD_BUFFER:
                    await asyncio.to_thread(target.write, bytes(buffer))
                    buffer.clear()
            if buffer:
                await asyncio.to_thread(target.write, bytes(buffer))
            await asyncio.to_thread(target.flush)
            await asyncio.to_thread(os.fsync, target.fileno())
        if received != job["size"]:
            raise HTTPException(400, "Upload is incomplete")
        with s.database() as db:
            current = lookup(db, job_id, customer)
            if current["status"] != "UPLOADING" or current["created"] + s.LIFETIME <= s.now():
                raise HTTPException(409, "Upload is closed")
            source = folder / "original.mp4"
            if source.exists():
                raise HTTPException(409, "Source already received")
            partial.replace(source)
    finally:
        partial.unlink(missing_ok=True)
    return {"received": received}


@app.post("/api/jobs/{job_id}/complete-upload")
def finalize(job_id: UUID, customer: str = Depends(owner)):
    with s.database() as db:
        row = lookup(db, job_id, customer)
        if row["status"] != "UPLOADING":
            if row["error"] == DUPLICATE_SOURCE:
                raise HTTPException(409, DUPLICATE_SOURCE)
            return public_job(row)
        source = s.ROOT / str(job_id) / "original.mp4"
        if row["created"] + s.LIFETIME <= s.now() or not source.is_file() or source.stat().st_size != row["size"]:
            raise HTTPException(409, "No complete current upload")
        digest = s.source_hash(source)
        live_candidate = youtube.accepts_source(digest)
        duplicate = db.execute(
            "SELECT 1 FROM jobs WHERE digest = ? AND id != ? AND customer_id = ? AND video_id IS NOT NULL "
            "AND (? = 0 OR video_id NOT LIKE 'mock-%')",
            (digest, str(job_id), customer, live_candidate),
        ).fetchone()
        if duplicate:
            s.transition(db, str(job_id), "CLEANUP_PENDING", error=DUPLICATE_SOURCE)
        else:
            try:
                admission.reserve(db, str(job_id), customer)
            except admission.AdmissionError as exc:
                raise HTTPException(503, str(exc)) from None
            s.transition(db, str(job_id), "QUEUED", digest=digest)
            return public_job(lookup(db, job_id, customer))
    raise HTTPException(409, DUPLICATE_SOURCE)


@app.get("/api/jobs")
def jobs(customer: str = Depends(owner)):
    with s.database(readonly=True) as db:
        rows = db.execute("SELECT * FROM jobs WHERE customer_id = ? ORDER BY created DESC, rowid DESC LIMIT 50",
                          (customer,))
        return [public_job(row) for row in rows]


@app.get("/api/jobs/{job_id}")
def job_details(job_id: UUID, customer: str = Depends(owner)):
    with s.database(readonly=True) as db:
        row = lookup(db, job_id, customer)
        events = db.execute("SELECT at, status FROM events WHERE job_id = ? ORDER BY seq", (str(job_id),))
        return {**public_job(row), "events": [dict(event) for event in events]}


@app.get("/api/jobs/{job_id}/preview")
def preview(job_id: UUID, customer: str = Depends(owner)):
    with s.database(readonly=True) as db:
        row = lookup(db, job_id, customer)
        if row["status"] != "AWAITING_APPROVAL":
            raise HTTPException(409, "Review is unavailable")
        draft = json.loads(row["metadata"])
        language = db.execute("SELECT language FROM job_languages WHERE job_id = ?",
                              (str(job_id),)).fetchone()
        draft["can_retry_telugu"] = (s.MODE == "local-media" and bool(draft.get("caption_issue"))
                                     and (not language or language[0] != "te"))
        draft["live_eligible"] = (bool(youtube.get_connection(db, customer)) and youtube.accepts_source(row["digest"]))
        return draft


@app.put("/api/jobs/{job_id}/captions")
def edit_captions(job_id: UUID, body: CaptionEdits, customer: str = Depends(owner)):
    with s.database() as db:
        row = lookup(db, job_id, customer)
        if row["status"] != "AWAITING_APPROVAL" or row["created"] + s.LIFETIME <= s.now():
            raise HTTPException(409, "Job is outside the review window")
        draft = json.loads(row["metadata"])
        folder = s.ROOT / str(job_id)
        try:
            tracks = {language: media.parse_srt(text) for language, text in body.model_dump().items()}
            duration = draft.get("duration")
            if duration is None:
                duration = max((end for track in tracks.values() for _, end, _ in track), default=0)
            if not duration:
                raise media.MediaError("Captions need at least one cue")
            media.write_captions(folder, tracks, duration)
        except media.MediaError as exc:
            raise HTTPException(422, str(exc)) from None
        draft.update(caption_issue=None, duration=duration)
        db.execute("UPDATE jobs SET metadata = ? WHERE id = ?",
                   (json.dumps(draft, ensure_ascii=False), str(job_id)))
        draft["live_eligible"] = (bool(youtube.get_connection(db, customer)) and youtube.accepts_source(row["digest"]))
        return draft


@app.post("/api/jobs/{job_id}/retry-telugu")
def retry_telugu(job_id: UUID, customer: str = Depends(owner)):
    with s.database() as db:
        row = lookup(db, job_id, customer)
        if (s.MODE != "local-media" or row["status"] != "AWAITING_APPROVAL"
                or row["created"] + s.LIFETIME <= s.now() or row["video_id"]):
            raise HTTPException(409, "This job is outside the caption review window.")
        language = db.execute("SELECT language FROM job_languages WHERE job_id = ?",
                              (str(job_id),)).fetchone()
        if (language and language[0] == "te") or not json.loads(row["metadata"]).get("caption_issue"):
            raise HTTPException(409, "A Telugu retry is only available after caption failure in another mode.")
        db.execute("INSERT OR REPLACE INTO job_languages VALUES (?, 'te')", (str(job_id),))
        s.transition(db, str(job_id), "QUEUED", metadata=None, error=None)
        return public_job(lookup(db, job_id, customer))


@app.get("/api/jobs/{job_id}/preview/{asset}")
def preview_asset(job_id: UUID, asset: str, customer: str = Depends(owner)):
    allowed = {"thumbnail.jpg": "image/jpeg", "te.srt": "text/plain", "en.srt": "text/plain"}
    if s.MODE == "local-media":
        allowed["original.mp4"] = "video/mp4"
    vtt = asset in {"en.vtt", "te.vtt"} and s.MODE == "local-media"
    with s.database(readonly=True) as db:
        row = lookup(db, job_id, customer)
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


@app.post("/api/jobs/{job_id}/approve")
def approve(job_id: UUID, body: Approval, customer: str = Depends(owner)):
    if not body.title.strip() or any(char in body.title + body.description for char in "<>"):
        raise HTTPException(422, "Use a nonempty title and plain text")
    if len(body.description.encode()) > 5000:
        raise HTTPException(422, "Description exceeds 5000 UTF-8 bytes")
    with s.database() as db:
        row = lookup(db, job_id, customer)
        if row["status"] != "AWAITING_APPROVAL" or row["created"] + s.LIFETIME <= s.now():
            raise HTTPException(409, "Job is outside the approval window")
        folder = s.ROOT / str(job_id)
        if (json.loads(row["metadata"]).get("caption_issue")
                or any(not (folder / f"{language}.srt").is_file() for language in ("en", "te"))):
            raise HTTPException(409, "Save valid English and Telugu captions before approval")
        policy = {"policy": "local-mock-v1"}
        if body.live_private:
            channel = youtube.get_connection(db, customer)
            try:
                admission.require_fresh_authorization(youtube=True)
            except admission.AdmissionError as exc:
                raise HTTPException(503, str(exc)) from None
            if (not channel or not youtube.accepts_source(row["digest"])
                    or (s.CUSTOMERS and body.channel_id != channel["channel_id"])):
                raise HTTPException(409, "This exact file and channel must be authorized for a private test.")
            if body.notify_subscribers:
                raise HTTPException(422, "Choose No for subscriber notifications in a private test.")
            if db.execute("SELECT 1 FROM youtube_attempts WHERE channel_id = ? AND digest = ?",
                          (channel["channel_id"], row["digest"])).fetchone():
                raise HTTPException(409, "This file already had a live test attempt. Check YouTube Studio.")
            policy = {"policy": "youtube-private-test-v1", "channel_id": channel["channel_id"],
                      "digest": row["digest"]}
        s.transition(db, str(job_id), "APPROVED", consent=json.dumps(
            {**body.model_dump(exclude={"channel_id"}), **policy, "approved_at": s.now()}
        ))
        return public_job(lookup(db, job_id, customer))


@app.post("/api/jobs/{job_id}/cancel")
def cancel(job_id: UUID, customer: str = Depends(owner)):
    with s.database() as db:
        row = lookup(db, job_id, customer)
        if job_id in uploading:
            raise HTTPException(409, "Wait for source transfer to end")
        if row["lease"] or row["status"] not in {"UPLOADING", "QUEUED", "AWAITING_APPROVAL", "APPROVED"}:
            raise HTTPException(409, "Job is past the cancellable stage")
        s.transition(db, str(job_id), "CLEANUP_PENDING", error="cancelled")
        admission.release(db, str(job_id))
        return public_job(lookup(db, job_id, customer))


@app.post("/api/jobs/{job_id}/reset-attempt")
def reset_attempt(job_id: UUID, body: Reconcile, customer: str = Depends(owner)):
    """Let a failed live upload be retried after the customer checks Studio."""
    if not body.confirmed_not_uploaded:
        raise HTTPException(422, "Confirm you checked YouTube Studio first")
    with s.database() as db:
        row = lookup(db, job_id, customer)
        if row["status"] != "FAILED_PERMANENT":
            raise HTTPException(409, "Only a failed job can be reset")
        consent = json.loads(row["consent"]) if row["consent"] else {}
        if consent.get("policy") != "youtube-private-test-v1":
            raise HTTPException(409, "This job never started a YouTube upload")
        db.execute("DELETE FROM youtube_attempts WHERE job_id = ?", (str(job_id),))
    return {"cleared": True}


@app.get("/api/admin/summary", dependencies=[Depends(auth.admin)])
def admin_summary():
    with s.database(readonly=True) as db:
        customers = db.execute("SELECT id, email, name, created FROM customers "
                               "ORDER BY created DESC LIMIT 200").fetchall()
        counts = db.execute("SELECT status, COUNT(*) AS total FROM jobs GROUP BY status").fetchall()
        recent = db.execute("SELECT id, customer_id, status, created, video_id FROM jobs "
                            "ORDER BY created DESC LIMIT 100").fetchall()
    return {"customers": [dict(row) for row in customers],
            "job_counts": {row["status"]: row["total"] for row in counts},
            "recent_jobs": [dict(row) for row in recent]}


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
