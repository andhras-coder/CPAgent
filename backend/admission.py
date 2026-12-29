"""Fail-closed admission for the bounded hosted profile."""

import json
import os
from pathlib import Path

from . import state as s

MAX_ACTIVE = 4
MAX_DAY = 1
MAX_MONTH = 10
MAX_EVIDENCE_SECONDS = 3600
MAX_WORKER_AGE = 45


class AdmissionError(Exception):
    pass


def require_fresh_authorization(*, youtube=False):
    if not s.HOSTED:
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
        "SELECT COALESCE(SUM(accepted > ?), 0), COUNT(*) FROM hosted_admissions WHERE accepted > ?",
        (now - s.LIFETIME, now - 30 * s.LIFETIME),
    ).fetchone()
    if day >= MAX_DAY or month >= MAX_MONTH:
        raise AdmissionError("The hosted processing limit has been reached. Try again later.")
    db.execute("INSERT INTO hosted_admissions VALUES (?, ?, ?)", (job_id, customer, now))
