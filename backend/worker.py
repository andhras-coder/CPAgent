import json
import logging
import shutil
import os
import signal
import socket
import subprocess
import sys
import time
from uuid import uuid4

from . import admission, media, youtube
from . import state as s


def _int_env(name, default, minimum=1):
    try:
        value = int(os.getenv(name, ""))
    except (TypeError, ValueError):
        return default
    return value if value >= minimum else default


# One process owns local processing. Binding is released by the OS on abrupt exit.
LOCK_PORT = _int_env("CP_WORKER_LOCK_PORT", 48762)
BUSY = ("VALIDATING", "TRANSCRIBING", "TRANSLATING", "GENERATING_METADATA",
        "GENERATING_THUMBNAIL", "VALIDATING_OUTPUT", "UPLOADING_PRIVATE", "VERIFYING_ASSETS", "CLEANUP")
MAX_ATTEMPT_SECONDS = _int_env("CP_MAX_ATTEMPT_SECONDS", 1800, 60)
# Hosted runs each job in a child process for crash isolation. Set
# CP_HOSTED_INPROCESS=1 to run in the parent instead, which keeps the speech
# models loaded between jobs at the cost of that isolation.
IN_PROCESS = os.getenv("CP_HOSTED_INPROCESS") == "1"


def patch(job_id, status, **fields):
    with s.database() as db:
        s.transition(db, job_id, status, **fields)
    logging.info("Job %s: %s", job_id, status)


def prepare(row, folder):
    job_id = row["id"]
    source = folder / "original.mp4"
    if not source.is_file() or source.stat().st_size != row["size"] or s.source_hash(source) != row["digest"]:
        raise media.MediaError("Staged source integrity check failed")
    issue = None
    rows = []
    tracks = None
    if s.MODE == "mock":
        duration, video_index = 10, None
        rows = [(0, 3, "Explain a programming concept.")]
        tracks = {"en": rows, "te": [(0, 3, "ప్రోగ్రామింగ్ భావన వివరణ.")]}
        patch(job_id, "TRANSCRIBING")
        patch(job_id, "TRANSLATING")
    else:
        duration, video_index, audio_index = media.inspect_media(folder)
        patch(job_id, "TRANSCRIBING")
        try:
            language = None if row["speech_language"] == "auto" else row["speech_language"]
            rows, whisper, audio = media.transcribe(folder, audio_index, language)
            patch(job_id, "TRANSLATING")
            tracks = media.translate(rows, whisper, audio)
        except media.MediaError as exc:
            issue = str(exc)
        finally:
            (folder / "audio.wav").unlink(missing_ok=True)
    patch(job_id, "GENERATING_METADATA")
    draft = media.draft_metadata(rows, duration)
    patch(job_id, "GENERATING_THUMBNAIL")
    media.thumbnail(folder, duration, video_index)
    patch(job_id, "VALIDATING_OUTPUT")
    if tracks is not None:
        try:
            media.write_captions(folder, tracks, duration)
        except media.MediaError as exc:
            issue = str(exc)
    if issue:
        draft = media.draft_metadata([], duration)
    draft.update(duration=duration, caption_issue=issue)
    patch(job_id, "AWAITING_APPROVAL", lease=None, metadata=json.dumps(draft, ensure_ascii=False))


def cleanup(row, folder, outcome, error=None):
    try:
        if folder.exists():
            shutil.rmtree(folder)
    except OSError:
        patch(row["id"], "CLEANUP_PENDING", lease=None, error=error or outcome)
    else:
        patch(row["id"], outcome, lease=None, error=error, metadata=None, consent=None)
    if outcome in {"CANCELLED", "EXPIRED"}:
        with s.database() as db:
            admission.release(db, row["id"])


def private_youtube_test(row, folder, consent):
    admission.require_fresh_authorization(youtube=True)
    source = folder / "original.mp4"
    customer = row["customer_id"]
    channel_id = consent["channel_id"]
    digest = row["digest"]
    if (not youtube.accepts_source(digest)
            or (not s.CUSTOMERS and channel_id != youtube.configured_channel()) or consent["digest"] != digest
            or consent["notify_subscribers"] or not source.is_file()
            or source.stat().st_size != row["size"] or s.source_hash(source) != digest):
        raise youtube.YouTubeError("The private test authorization no longer matches this file and channel.")
    with youtube.google_client(youtube.access_token(customer, channel_id)) as client:
        youtube.verify_channel(client, channel_id)
        admission.require_fresh_authorization(youtube=True)
        with s.database() as db:
            now = s.now()
            daily, monthly = db.execute(
                "SELECT COALESCE(SUM(started >= ?), 0), COUNT(*) FROM youtube_attempts WHERE started >= ?",
                (now - s.LIFETIME, now - 30 * s.LIFETIME),
            ).fetchone()
            if daily >= 1 or monthly >= 10:
                raise youtube.YouTubeError("The private-test upload limit has been reached.")
            reserved = db.execute("INSERT OR IGNORE INTO youtube_attempts VALUES (?, ?, ?, ?)",
                                  (channel_id, digest, row["id"], now)).rowcount
        if not reserved:
            raise youtube.YouTubeError("This video already had an upload attempt. Check YouTube Studio.")
        session = youtube.video_session(client, row["size"], consent)
        video_id = youtube.upload_video(client, session, source, row["size"])
        patch(row["id"], "VERIFYING_ASSETS", video_id=video_id)
        try:
            youtube.verify_video(client, video_id, channel_id)
            youtube.upload_assets(client, video_id, folder)
        except youtube.YouTubeError as exc:
            raise youtube.YouTubeError(
                f"The video reached YouTube as private video {video_id}, but finishing it failed: {exc} "
                "Check that video in YouTube Studio before trying again.") from exc


def step():
    with s.database() as db:
        db.execute("DELETE FROM jobs WHERE created < ? AND status IN "
                   "('COMPLETED','FAILED_PERMANENT','EXPIRED','CANCELLED')", (s.now() - 30 * s.LIFETIME,))
        row = db.execute(
            "SELECT jobs.*, COALESCE(job_languages.language, 'auto') AS speech_language "
            "FROM jobs LEFT JOIN job_languages ON jobs.id = job_languages.job_id "
            "WHERE status IN ('QUEUED','APPROVED','CLEANUP_PENDING') "
            "OR (status IN ('AWAITING_APPROVAL','UPLOADING') AND created <= ?) "
            "ORDER BY CASE WHEN status = 'CLEANUP_PENDING' OR created <= ? THEN 0 ELSE 1 END, created LIMIT 1",
            (s.now() - s.LIFETIME,) * 2,
        ).fetchone()
        if row is None:
            return False
        job_id, prior = row["id"], row["status"]
        expired = row["created"] <= s.now() - s.LIFETIME
        stage = "CLEANUP"
        if not expired and prior in {"QUEUED", "APPROVED"}:
            try:
                admission.require_fresh_authorization()
            except admission.AdmissionError:
                return False
            stage = "VALIDATING" if prior == "QUEUED" else "UPLOADING_PRIVATE"
        s.transition(db, job_id, stage, lease=str(uuid4()))
    folder = s.ROOT / job_id
    if stage == "CLEANUP":
        if row["error"] == "cancelled":
            cleanup(row, folder, "CANCELLED")
        elif row["error"] and row["error"] != "EXPIRED":
            if row["error"] == "COMPLETED":
                cleanup(row, folder, "COMPLETED")
            else:
                cleanup(row, folder, "FAILED_PERMANENT", row["error"])
        else:
            cleanup(row, folder, "EXPIRED")
        return True
    try:
        if stage == "VALIDATING":
            prepare(row, folder)
        else:
            consent = json.loads(row["consent"])
            if consent["visibility"] != "private":
                raise media.MediaError("Private approval required")
            for asset in ("en.srt", "te.srt", "thumbnail.jpg"):
                if not (folder / asset).is_file():
                    raise media.MediaError("Review asset missing")
            if consent["policy"] == "youtube-private-test-v1":
                private_youtube_test(row, folder, consent)
            elif consent["policy"] == "local-mock-v1":
                patch(job_id, "VERIFYING_ASSETS", video_id="mock-" + job_id)
            else:
                raise media.MediaError("Unrecognized approval policy")
            patch(job_id, "CLEANUP", error="COMPLETED")
            cleanup(row, folder, "COMPLETED")
    except (admission.AdmissionError, media.MediaError, youtube.YouTubeError) as exc:
        cleanup(row, folder, "FAILED_PERMANENT", str(exc))
    except Exception as exc:
        logging.error("Job failed with %s", type(exc).__name__)
        cleanup(row, folder, "FAILED_PERMANENT", "Worker or offline model failed")
    return True


def recover():
    with s.database() as db:
        placeholders = ", ".join("?" for _ in BUSY)
        for row in db.execute(f"SELECT * FROM jobs WHERE status IN ({placeholders})", BUSY).fetchall():
            reason = row["error"] if row["status"] == "CLEANUP" else "Worker interrupted"
            s.transition(db, row["id"], "CLEANUP_PENDING", lease=None, error=reason)


def heartbeat():
    with s.database() as db:
        db.execute("INSERT OR REPLACE INTO worker_health VALUES (1, ?)", (s.now(),))


def health_check():
    """Exit 0 when this worker wrote a heartbeat recently, for container healthchecks."""
    try:
        with s.database(readonly=True) as db:
            row = db.execute("SELECT checked FROM worker_health WHERE singleton = 1").fetchone()
    except Exception:
        return 1
    return 0 if row and s.now() - row["checked"] <= 90 else 1


def stop_hosted_child(child):
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    child.wait()


def hosted_worker():
    import fcntl

    s.ROOT.mkdir(parents=True, exist_ok=True)
    with (s.ROOT / "worker.lock").open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A worker already owns this data volume.") from None
        recover()
        while True:
            heartbeat()
            with s.database(readonly=True) as db:
                cutoff = s.now() - s.LIFETIME
                pending = db.execute(
                    "SELECT status, created FROM jobs WHERE status IN ('QUEUED','APPROVED','CLEANUP_PENDING') "
                    "OR (status IN ('UPLOADING','AWAITING_APPROVAL') AND created <= ?) "
                    "ORDER BY CASE WHEN status = 'CLEANUP_PENDING' OR created <= ? THEN 0 ELSE 1 END, created LIMIT 1",
                    (cutoff, cutoff),
                ).fetchone()
            if pending and pending["created"] > cutoff and pending["status"] in {"QUEUED", "APPROVED"}:
                try:
                    admission.require_fresh_authorization()
                except admission.AdmissionError:
                    pending = None
            if pending:
                if IN_PROCESS:
                    try:
                        step()
                    except Exception:
                        logging.exception("Hosted step failed")
                        recover()
                else:
                    fd = lock.fileno()
                    child = subprocess.Popen([sys.executable, "-m", "backend.worker", "--hosted-step", str(fd)],
                                             pass_fds=(fd,), start_new_session=True)
                    budget = MAX_ATTEMPT_SECONDS
                    if pending["status"] in {"QUEUED", "APPROVED"} and pending["created"] > cutoff:
                        budget = min(budget, max(1, pending["created"] + s.LIFETIME - s.now()))
                    deadline = time.monotonic() + budget
                    try:
                        while child.poll() is None:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                logging.error("Hosted job exceeded its processing deadline")
                                stop_hosted_child(child)
                                break
                            try:
                                child.wait(timeout=min(10, remaining))
                            except subprocess.TimeoutExpired:
                                heartbeat()
                    finally:
                        if child.poll() is None:
                            stop_hosted_child(child)
                    if child.returncode:
                        recover()
            time.sleep(2)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if "--health" in sys.argv:
        raise SystemExit(health_check())
    if s.HOSTED:
        if len(sys.argv) == 3 and sys.argv[1] == "--hosted-step":
            with os.fdopen(int(sys.argv[2]), "rb") as lock:
                if not os.path.samestat(os.fstat(lock.fileno()), (s.ROOT / "worker.lock").stat()):
                    raise SystemExit("The hosted job must inherit the worker lock.")
                step()
            return
        hosted_worker()
        return
    with socket.socket() as lock:
        if sys.platform == "win32":
            lock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        lock.bind(("127.0.0.1", LOCK_PORT))
        recover()
        if "--once" in sys.argv:
            step()
            heartbeat()
            return
        beat = 0
        while True:
            step()
            if s.now() - beat >= 10:
                heartbeat()
                beat = s.now()
            time.sleep(1)


if __name__ == "__main__":
    main()
