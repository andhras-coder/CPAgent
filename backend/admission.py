"""Admission control for the bounded hosted profile.

Limits are per customer for the daily and monthly counters, so one customer
cannot use up the whole service. The global slot count still bounds how much
video sits on the staging disk at once.

The launch evidence file is an optional operator safety valve. It is off by
default because a stale file used to close intake; set CP_REQUIRE_LAUNCH_EVIDENCE=1
to make fresh evidence mandatory before any hosted job is accepted.
"""

import json
import os
from pathlib import Path

from . import state as s


def _int_env(name, default, minimum=1):
    try:
        value = int(os.getenv(name, ""))
    except (TypeError, ValueError):
        return default
    return value if value >= minimum else default


MAX_ACTIVE = _int_env("CP_MAX_ACTIVE", 4)
MAX_DAY = _int_env("CP_MAX_DAY", 5)
MAX_MONTH = _int_env("CP_MAX_MONTH", 60)
MAX_EVIDENCE_SECONDS = _int_env("CP_LAUNCH_EVIDENCE_TTL", 30 * s.LIFETIME, 60)
REQUIRE_EVIDENCE = os.getenv("CP_REQUIRE_LAUNCH_EVIDENCE") == "1"
MAX_WORKER_AGE = _int_env("CP_MAX_WORKER_AGE", 45)


class AdmissionError(Exception):
    pass


def require_fresh_authorization(*, youtube=False):
    if not s.HOSTED or not REQUIRE_EVIDENCE:
        return
    now = s.now()
    evidence_path = Path(os.getenv("CP_LAUNCH_EVIDENCE", "/run/creatorpilot/launch.json"))
    try:
        with evidence_path.open("rb") as handle:
            payload = handle.read(8193)
        if len(payload) > 8192:
            raise ValueError("Evidence exceeds limit")
        evidence = json.loads(payload)
        checked = evidence["checked_at"]
        expiry = evidence["expires_at"]
        authorized = (type(checked) is int and type(expiry) is int
                      and checked <= now < expiry <= checked + MAX_EVIDENCE_SECONDS
                      and evidence.get("provider_zero_charge_verified") is True
                      and evidence.get("processing_headroom_verified") is True
                      and (not youtube or evidence.get("youtube_quota_verified") is True))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        authorized = False
    if not authorized:
        raise AdmissionError("Hosted processing is paused pending current spending and quota verification.")


def reserve(db, job_id, customer):
    if not s.HOSTED:
        return
    require_fresh_authorization()
    now = s.now()
    heartbeat = db.execute("SELECT checked FROM worker_health WHERE singleton = 1").fetchone()
    if not heartbeat or not now - MAX_WORKER_AGE <= heartbeat[0] <= now:
        raise AdmissionError("The media worker is unavailable. Try again later.")
    slots = ", ".join("?" for _ in s.ACTIVE)
    active = db.execute(f"SELECT COUNT(*) FROM jobs WHERE status IN ({slots})", s.ACTIVE).fetchone()[0]
    if active >= MAX_ACTIVE:
        raise AdmissionError("The hosted processing queue is full. Try again later.")
    db.execute("DELETE FROM hosted_admissions WHERE accepted <= ?", (now - 30 * s.LIFETIME,))
    day, month = db.execute(
        "SELECT COALESCE(SUM(accepted > ?), 0), COUNT(*) FROM hosted_admissions "
        "WHERE customer_id = ? AND accepted > ?",
        (now - s.LIFETIME, customer, now - 30 * s.LIFETIME),
    ).fetchone()
    if day >= MAX_DAY:
        raise AdmissionError("Your daily upload limit is reached. Try again tomorrow.")
    if month >= MAX_MONTH:
        raise AdmissionError("Your monthly upload limit is reached.")
    db.execute("INSERT INTO hosted_admissions VALUES (?, ?, ?)", (job_id, customer, now))


def release(db, job_id):
    """Give the admission back when a job ends without being processed."""
    if not s.HOSTED:
        return
    db.execute("DELETE FROM hosted_admissions WHERE job_id = ?", (str(job_id),))
