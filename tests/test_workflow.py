import hashlib
import os
import subprocess
import sys
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend import api, auth, state, worker

ORIGIN = {"Origin": "http://127.0.0.1:8000"}
POLICY = {
    "title": "Programming exercise",
    "description": "Educational example",
    "visibility": "private",
    "made_for_kids": False,
    "altered_content": True,
    "license": "youtube",
    "notify_subscribers": False,
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "ROOT", tmp_path)
    monkeypatch.setattr(state, "MODE", "mock")
    monkeypatch.setattr(auth, "OWNER_KEY", "owner-test-key-" * 3)
    auth.sessions.clear()
    with TestClient(api.app) as browser:
        yield browser
    auth.sessions.clear()


def login(client):
    assert client.post("/api/auth/login", headers=ORIGIN, json={"key": auth.OWNER_KEY}).status_code == 200


def new_job(client, source):
    reply = client.post("/api/jobs/upload-intent", headers=ORIGIN,
                        json={"size": len(source), "request_key": str(uuid4())})
    assert reply.status_code == 200
    return "/api/jobs/" + reply.json()["id"]


def worker_process():
    subprocess.run([sys.executable, "-m", "backend.worker", "--once"], check=True, timeout=15,
                   env={**os.environ, "CP_DATA": str(state.ROOT), "CP_MODE": "mock"})


def test_durable_workflow(client):
    login(client)
    source = b"Explicit mock fixture, no real media."
    path = new_job(client, source)
    assert client.post(path + "/complete-upload", headers=ORIGIN).status_code == 409
    assert client.put(path + "/source", headers=ORIGIN, content=source).status_code == 200
    queued = client.post(path + "/complete-upload", headers=ORIGIN)
    assert queued.json()["status"] == "QUEUED"
    assert client.post(path + "/complete-upload", headers=ORIGIN).json() == queued.json()
    assert client.post("/api/auth/logout", headers=ORIGIN).status_code == 200
    worker_process()
    login(client)
    assert client.get(path + "/preview").status_code == 200
    for language in ("en", "te"):
        response = client.get(f"{path}/preview/{language}.srt")
        assert response.status_code == 200
        assert "00:00:00,000 --> 00:00:03,000" in response.text
    assert client.get(path + "/preview/thumbnail.jpg").content.startswith(b"\xff\xd8")
    assert client.post(path + "/approve", headers=ORIGIN, json={**POLICY, "visibility": "public"}).status_code == 422
    assert client.post(path + "/approve", headers=ORIGIN, json={"title": "Missing choices"}).status_code == 422
    assert client.post(path + "/approve", headers=ORIGIN, json=POLICY).status_code == 200
    worker_process()
    result = client.get(path).json()
    assert result["status"] == "COMPLETED"
    assert result["video_id"].startswith("mock-")
    assert not (state.ROOT / result["id"]).exists()
    assert client.get(path + "/preview/te.srt").status_code == 404
    duplicate = new_job(client, source)
    assert client.put(duplicate + "/source", headers=ORIGIN, content=source).status_code == 200
    assert client.post(duplicate + "/complete-upload", headers=ORIGIN).status_code == 409
    assert client.get(duplicate).json()["status"] == "CLEANUP_PENDING"
    worker_process()
    assert client.get(duplicate).json()["status"] == "FAILED_PERMANENT"
    assert client.post(duplicate + "/complete-upload", headers=ORIGIN).status_code == 409
    assert not (state.ROOT / duplicate.rsplit("/", 1)[-1]).exists()
    assert client.get(path).json()["video_id"] == result["video_id"]
    new_job(client, b"A new distinct fixture")


def test_owner_origin_and_single_job(client):
    assert client.get("/api/jobs").status_code == 401
    assert client.post("/api/auth/login", json={"key": auth.OWNER_KEY}).status_code == 403
    login(client)
    path = new_job(client, b"123")
    response = client.post("/api/jobs/upload-intent", headers=ORIGIN,
                           json={"size": 1, "request_key": str(uuid4())})
    assert response.status_code == 409
    assert client.put(path + "/source", headers=ORIGIN, content=b"x").status_code == 400
    assert client.put(path + "/source", content=b"123").status_code == 403
    assert client.post(path + "/cancel", headers=ORIGIN).status_code == 200
    worker_process()
    assert client.get(path).json()["status"] == "CANCELLED"


def test_integrity_and_worker_recovery(client):
    login(client)
    source = b"fixture"
    path = new_job(client, source)
    assert client.put(path + "/source", headers=ORIGIN, content=source).status_code == 200
    client.post(path + "/complete-upload", headers=ORIGIN)
    job_id = path.rsplit("/", 1)[-1]
    stage = state.ROOT / job_id / "original.mp4"
    stage.write_bytes(b"changed")
    worker_process()
    assert client.get(path).json()["status"] == "FAILED_PERMANENT"
    assert not stage.exists()
    second = new_job(client, source).rsplit("/", 1)[-1]
    with state.database() as db:
        state.transition(db, second, "TRANSCRIBING", lease="abandoned",
                         digest=hashlib.sha256(source).hexdigest())
    worker_process()
    recovered = client.get("/api/jobs/" + second).json()
    assert recovered["status"] == "FAILED_PERMANENT"
    assert recovered["error"] == "Worker interrupted"


def test_caption_overlap_is_rejected(tmp_path):
    from backend.media import MediaError, write_captions

    with pytest.raises(MediaError, match="Invalid timing"):
        write_captions(tmp_path, {"te": [(0, 2, "తెలుగు"), (1, 3, "తెలుగు")],
                                  "en": [(0, 2, "English")]}, 6)


def test_expired_upload_cleanup(client):
    login(client)
    path = new_job(client, b"fixture")
    client.put(path + "/source", headers=ORIGIN, content=b"fixture")
    job_id = path.rsplit("/", 1)[-1]
    with state.database() as db:
        db.execute("UPDATE jobs SET created = ? WHERE id = ?", (state.now() - state.LIFETIME - 1, job_id))
    assert client.post(path + "/complete-upload", headers=ORIGIN).status_code == 409
    worker_process()
    assert client.get(path).json()["status"] == "EXPIRED"
    assert not (state.ROOT / job_id).exists()
