import hashlib
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(os.getenv("CP_DATA", ".creatorpilot")).resolve()
MAX_BYTES = 45_000_000
MAX_DURATION = 600
LIFETIME = 86_400
MODE = os.getenv("CP_MODE", "mock")
CUSTOMERS = os.getenv("CP_CUSTOMER_MODE") == "1"
HOSTED = os.getenv("CP_HOSTED_PROFILE") == "1"
LOCAL_OWNER = "local-owner"
ACTIVE = ("UPLOADING", "QUEUED", "VALIDATING", "TRANSCRIBING", "TRANSLATING",
          "GENERATING_METADATA", "GENERATING_THUMBNAIL", "VALIDATING_OUTPUT", "AWAITING_APPROVAL",
          "APPROVED", "UPLOADING_PRIVATE", "VERIFYING_ASSETS", "CLEANUP", "CLEANUP_PENDING")
if MODE not in {"mock", "local-media"}:
    raise RuntimeError("Only mock and local-media modes are implemented.")
if HOSTED and (not CUSTOMERS or MODE != "local-media"):
    raise RuntimeError("Hosted mode requires customer media processing.")


@contextmanager
def database():
    ROOT.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(ROOT / "jobs.sqlite3", timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(Path(__file__).with_name("schema.sql").read_text())
        db.execute("BEGIN IMMEDIATE")
        if not any(row["name"] == "customer_id" for row in db.execute("PRAGMA table_info(jobs)")):
            db.execute("ALTER TABLE jobs ADD COLUMN customer_id TEXT NOT NULL DEFAULT 'local-owner'")
        db.execute("CREATE INDEX IF NOT EXISTS jobs_by_customer ON jobs(customer_id, created)")
        runtime_mode = f"{MODE}:hosted" if HOSTED else f"{MODE}:customers" if CUSTOMERS else MODE
        db.execute("INSERT OR IGNORE INTO runtime VALUES (1, ?)", (runtime_mode,))
        if db.execute("SELECT mode FROM runtime WHERE singleton = 1").fetchone()[0] != runtime_mode:
            raise RuntimeError("Use identical modes for API and worker and separate data directories per mode.")
        active = ", ".join(repr(status) for status in ACTIVE)
        scope = "customer_id" if HOSTED else "(1)"
        db.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS active_job_scope ON jobs ({scope}) "
                   f"WHERE status IN ({active})")
        db.execute("DROP INDEX IF EXISTS one_active")
        yield db
        db.commit()
    finally:
        db.close()


def now():
    return int(time.time())


def transition(db, job_id, status, **fields):
    invalid = fields.keys() - {"lease", "digest", "metadata", "consent", "video_id", "error"}
    if invalid:
        raise ValueError("Invalid job columns")
    values = {"status": status, "updated": now(), **fields}
    assignments = ", ".join(f"{column} = ?" for column in values)
    db.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", (*values.values(), job_id))
    db.execute("INSERT INTO events(job_id, at, status) VALUES (?, ?, ?)", (job_id, now(), status))


def source_hash(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()
