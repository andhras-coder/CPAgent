import json
import os
import subprocess
import sys
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend import admission, api, auth, state, youtube

ORIGIN = {"Origin": "http://127.0.0.1:8000"}
KEY = "owner-test-key-" * 3


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "ROOT", tmp_path)
    monkeypatch.setattr(state, "MODE", "mock")
    monkeypatch.setattr(auth, "OWNER_KEY", KEY)
    with TestClient(api.app) as browser:
        yield browser


def sign_in(client):
    assert client.post("/api/auth/login", headers=ORIGIN, json={"key": KEY}).status_code == 200


def worker_once():
    subprocess.run([sys.executable, "-m", "backend.worker", "--once"], check=True, timeout=30,
                   env={**os.environ, "CP_DATA": str(state.ROOT), "CP_MODE": "mock"})


def test_database_uses_write_ahead_logging(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "ROOT", tmp_path)
    with state.database() as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_owner_session_survives_a_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "ROOT", tmp_path)
    monkeypatch.setattr(state, "MODE", "mock")
    monkeypatch.setattr(auth, "OWNER_KEY", KEY)
    with TestClient(api.app) as first:
        sign_in(first)
        token = first.cookies.get(auth.COOKIE)
    assert token
    state._INITIALIZED.clear()
    with TestClient(api.app) as second:
        second.cookies.set(auth.COOKIE, token)
        assert second.get("/api/me").status_code == 200


def test_session_expiry_slides_while_in_use(client):
    sign_in(client)
    soon = state.now() + 30
    with state.database() as db:
        db.execute("UPDATE owner_sessions SET expires = ?", (soon,))
    assert client.get("/api/jobs").status_code == 200
    with state.database(readonly=True) as db:
        expires = db.execute("SELECT expires FROM owner_sessions").fetchone()[0]
    assert expires > soon


def test_expired_session_requires_sign_in(client):
    sign_in(client)
    with state.database() as db:
        db.execute("UPDATE owner_sessions SET expires = ?", (state.now() - 1,))
    assert client.get("/api/jobs").status_code == 401


def test_login_rate_limit(client):
    for _ in range(10):
        assert client.post("/api/auth/login", headers=ORIGIN, json={"key": "wrong"}).status_code == 401
    blocked = client.post("/api/auth/login", headers=ORIGIN, json={"key": KEY})
    assert blocked.status_code == 429


def test_extra_origin_is_accepted_when_configured(client, monkeypatch):
    extra = auth.normalize_origin("https://www.example.com")
    monkeypatch.setattr(auth, "ALLOWED_ORIGINS", set(auth.ALLOWED_ORIGINS) | {extra})
    reply = client.post("/api/auth/login", headers={"Origin": "https://www.example.com"}, json={"key": KEY})
    assert reply.status_code == 200
    assert client.post("/api/auth/login", headers={"Origin": "https://evil.example.net"},
                       json={"key": KEY}).status_code == 403


def test_limits_follow_configuration(client, monkeypatch):
    monkeypatch.setattr(state, "MAX_BYTES", 123456789)
    monkeypatch.setattr(state, "MAX_DURATION", 1200)
    sign_in(client)
    body = client.get("/api/limits").json()
    assert body["max_upload_bytes"] == 123456789
    assert body["max_duration_seconds"] == 1200
    assert body["session_seconds"] == auth.SESSION_SECONDS


def test_two_customers_each_hold_their_own_job(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "ROOT", tmp_path)
    monkeypatch.setattr(state, "MODE", "mock")
    monkeypatch.setattr(state, "CUSTOMERS", True)
    monkeypatch.setattr(auth, "COOKIE", "creatorpilot-customer")
    monkeypatch.setattr(auth, "OWNER_KEY", KEY)
    with state.database() as db:
        for name in ("google:aaa", "google:bbb"):
            db.execute("INSERT INTO customers(id, created) VALUES (?, ?)", (name, state.now()))
            db.execute("INSERT INTO customer_sessions VALUES (?, ?, ?)",
                       (auth.session_digest("token-" + name), name, state.now() + 3600))
    with TestClient(api.app) as browser:
        for name in ("google:aaa", "google:bbb"):
            browser.cookies.set(auth.COOKIE, "token-" + name)
            reply = browser.post("/api/jobs/upload-intent", headers=ORIGIN,
                                 json={"size": 10, "request_key": str(uuid4())})
            assert reply.status_code == 200, reply.text
        browser.cookies.set(auth.COOKIE, "token-google:aaa")
        again = browser.post("/api/jobs/upload-intent", headers=ORIGIN,
                             json={"size": 10, "request_key": str(uuid4())})
        assert again.status_code == 409


def test_hosted_daily_limit_is_per_customer(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "ROOT", tmp_path)
    monkeypatch.setattr(state, "HOSTED", True)
    monkeypatch.setattr(admission, "MAX_DAY", 2)
    monkeypatch.setattr(admission, "REQUIRE_EVIDENCE", False)
    with state.database() as db:
        db.execute("INSERT OR REPLACE INTO worker_health VALUES (1, ?)", (state.now(),))
        admission.reserve(db, "job-one", "google:aaa")
        admission.reserve(db, "job-two", "google:aaa")
        admission.reserve(db, "job-three", "google:bbb")
        with pytest.raises(admission.AdmissionError):
            admission.reserve(db, "job-four", "google:aaa")
        admission.reserve(db, "job-five", "google:bbb")


def test_abandoned_upload_does_not_use_the_daily_admission(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "ROOT", tmp_path)
    monkeypatch.setattr(state, "MODE", "mock")
    monkeypatch.setattr(state, "HOSTED", True)
    monkeypatch.setattr(admission, "MAX_DAY", 1)
    monkeypatch.setattr(auth, "OWNER_KEY", KEY)
    with TestClient(api.app) as browser:
        sign_in(browser)
        reply = browser.post("/api/jobs/upload-intent", headers=ORIGIN,
                             json={"size": 10, "request_key": str(uuid4())})
        assert reply.status_code == 200
    with state.database(readonly=True) as db:
        assert db.execute("SELECT COUNT(*) FROM hosted_admissions").fetchone()[0] == 0


def test_edit_captions_does_not_need_ffprobe(client):
    sign_in(client)
    source = b"Explicit mock fixture"
    job = client.post("/api/jobs/upload-intent", headers=ORIGIN,
                      json={"size": len(source), "request_key": str(uuid4())}).json()["id"]
    assert client.put(f"/api/jobs/{job}/source", headers=ORIGIN, content=source).status_code == 200
    assert client.post(f"/api/jobs/{job}/complete-upload", headers=ORIGIN).status_code == 200
    worker_once()
    with state.database() as db:
        draft = json.loads(db.execute("SELECT metadata FROM jobs WHERE id = ?", (job,)).fetchone()[0])
        draft.pop("duration", None)
        db.execute("UPDATE jobs SET metadata = ? WHERE id = ?", (json.dumps(draft), job))
    captions = {"en": "1\n00:00:00,000 --> 00:00:02,000\nHello there",
                "te": "1\n00:00:00,000 --> 00:00:02,000\nనమస్కారం"}
    reply = client.put(f"/api/jobs/{job}/captions", headers=ORIGIN, json=captions)
    assert reply.status_code == 200, reply.text
    assert reply.json()["duration"] == 2


def test_reset_attempt_clears_a_blocked_live_upload(client):
    sign_in(client)
    job = client.post("/api/jobs/upload-intent", headers=ORIGIN,
                      json={"size": 5, "request_key": str(uuid4())}).json()["id"]
    with state.database() as db:
        db.execute("UPDATE jobs SET status = 'FAILED_PERMANENT', consent = ? WHERE id = ?",
                   (json.dumps({"policy": "youtube-private-test-v1"}), job))
        db.execute("INSERT INTO youtube_attempts VALUES (?, ?, ?, ?)",
                   ("UC" + "a" * 22, "digest", job, state.now()))
    assert client.post(f"/api/jobs/{job}/reset-attempt", headers=ORIGIN,
                       json={"confirmed_not_uploaded": False}).status_code == 422
    assert client.post(f"/api/jobs/{job}/reset-attempt", headers=ORIGIN,
                       json={"confirmed_not_uploaded": True}).status_code == 200
    with state.database(readonly=True) as db:
        assert db.execute("SELECT COUNT(*) FROM youtube_attempts WHERE job_id = ?", (job,)).fetchone()[0] == 0


def test_live_upload_is_on_by_default_for_customers(monkeypatch):
    monkeypatch.setattr(state, "CUSTOMERS", True)
    monkeypatch.setattr(state, "MODE", "local-media")
    monkeypatch.setattr(youtube, "enabled", lambda: True)
    monkeypatch.setattr(youtube, "configured", lambda: True)
    monkeypatch.delenv("CP_CUSTOMER_PRIVATE_UPLOADS", raising=False)
    assert youtube.accepts_source("digest")
    monkeypatch.setenv("CP_CUSTOMER_PRIVATE_UPLOADS", "0")
    assert not youtube.accepts_source("digest")


def test_health_reports_worker_age(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["database"] == "ok"
    assert "worker_age_seconds" in body
