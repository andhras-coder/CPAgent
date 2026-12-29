import hashlib
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(os.getenv("CP_DATA", ".creatorpilot")).resolve()


def _int_env(name, default, minimum=1):
    try:
        value = int(os.getenv(name, ""))
    except (TypeError, ValueError):
        return default
    return value if value >= minimum else default


# Intake limits are configuration, not code. The defaults suit a small hosted
# service on one machine: half a gigabyte, fifteen minutes, 1080p.
MAX_BYTES = _int_env("CP_MAX_BYTES", 512_000_000, 1_000_000)
MAX_DURATION = _int_env("CP_MAX_DURATION", 900)
MAX_WIDTH = _int_env("CP_MAX_WIDTH", 1920)
MAX_HEIGHT = _int_env("CP_MAX_HEIGHT", 1080)
LIFETIME = _int_env("CP_JOB_LIFETIME", 86_400, 3_600)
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

_INIT_LOCK = threading.Lock()
_INITIALIZED: set[str] = set()


def _initialize(db, key):
    """Create the schema and migrate once per process instead of on every call."""
    if key in _INITIALIZED:
        return
    with _INIT_LOCK:
        if key in _INITIALIZED:
            return
        db.executescript(Path(__file__).with_name("schema.sql").read_text())
        if "customer_id" not in {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}:
            db.execute("ALTER TABLE jobs ADD COLUMN customer_id TEXT NOT NULL DEFAULT 'local-owner'")
        customer_columns = {row["name"] for row in db.execute("PRAGMA table_info(customers)")}
        for column in ("email", "name"):
            if column not in customer_columns:
                db.execute(f"ALTER TABLE customers ADD COLUMN {column} TEXT")
        runtime_mode = f"{MODE}:hosted" if HOSTED else f"{MODE}:customers" if CUSTOMERS else MODE
        db.execute("INSERT OR IGNORE INTO runtime VALUES (1, ?)", (runtime_mode,))
        if db.execute("SELECT mode FROM runtime WHERE singleton = 1").fetchone()[0] != runtime_mode:
            raise RuntimeError("Use identical modes for API and worker and separate data directories per mode.")
        active = ", ".join(repr(status) for status in ACTIVE)
        db.execute("DROP INDEX IF EXISTS one_active")
        existing = db.execute("SELECT sql FROM sqlite_master WHERE type = 'index' "
                              "AND name = 'active_job_scope'").fetchone()
        if existing is None or "customer_id" not in (existing[0] or ""):
            db.execute("DROP INDEX IF EXISTS active_job_scope")
            db.execute(f"CREATE UNIQUE INDEX active_job_scope ON jobs (customer_id) "
                       f"WHERE status IN ({active})")
        db.execute("CREATE INDEX IF NOT EXISTS jobs_by_customer ON jobs(customer_id, created)")
        _INITIALIZED.add(key)


@contextmanager
def database(readonly=False):
    """Open the queue database.

    Read-only callers skip the write transaction so a dashboard poll never
    blocks the worker. Writes take an immediate lock with a long busy timeout.
    """
    ROOT.mkdir(parents=True, exist_ok=True)
    path = ROOT / "jobs.sqlite3"
    db = sqlite3.connect(path, timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA busy_timeout = 30000")
        db.execute("PRAGMA foreign_keys = ON")
        if not readonly:
            db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA synchronous = NORMAL")
        _initialize(db, str(path))
        if readonly:
            yield db
            return
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
        except BaseException:
            db.execute("ROLLBACK")
            raise
        else:
            db.execute("COMMIT")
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
