"""Run the local media dashboard API against generated synthetic fixtures."""

import http.cookiejar
import json
import os
import sys
import time
from pathlib import Path
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4


def run(fixtures):
    origin = os.getenv("CP_MEDIA_TEST_ORIGIN", "http://127.0.0.1:8001")
    base = os.getenv("CP_MEDIA_TEST_BASE", origin)
    browser = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(path, method="GET", data=None):
        headers = {"Origin": origin}
        if isinstance(data, dict):
            headers["Content-Type"] = "application/json"
            data = json.dumps(data).encode()
        with browser.open(Request(base + "/api" + path, data=data, headers=headers, method=method),
                          timeout=60) as reply:
            return json.load(reply) if reply.headers.get_content_type() == "application/json" else reply.read()

    request("/auth/login", "POST", {"key": os.environ["CP_OWNER_KEY"]})
    assert request("/me")["mode"] == "local-media"
    failures = []
    for name in ("english", "telugu", "mixed"):
        data = (fixtures / f"{name}.mp4").read_bytes()
        language = {"english": "en", "telugu": "te", "mixed": "auto"}[name]
        intent = request("/jobs/upload-intent", "POST", {
            "size": len(data), "request_key": str(uuid4()), "speech_language": language,
        })
        job = f"/jobs/{intent['id']}"
        request(job + "/source", "PUT", data)
        request(job + "/complete-upload", "POST")
        start = time.monotonic()
        while time.monotonic() - start < 180:
            state = request(job)
            if state["status"] in {"AWAITING_APPROVAL", "FAILED_PERMANENT"}:
                break
            time.sleep(1)
        print(name, state["status"], f"{time.monotonic() - start:.1f}s", state["error"] or "", flush=True)
        if state["status"] != "AWAITING_APPROVAL":
            failures.append(name)
            if state["status"] == "FAILED_PERMANENT":
                continue
            break
        assert request(job + "/preview/thumbnail.jpg").startswith(b"\xff\xd8")
        for language in ("en", "te"):
            captions = request(job + f"/preview/{language}.srt").decode("utf-8")
            assert " --> " in captions
            print(language, captions.encode("ascii", "backslashreplace").decode(), flush=True)
        draft = request(job + "/preview")
        print(draft["chapters_reason"], flush=True)
        request(job + "/cancel", "POST")
        for _ in range(10):
            if request(job)["status"] == "CANCELLED":
                break
            time.sleep(1)
        else:
            raise AssertionError("Cancelled job did not finish cleanup")
    assert not failures, f"Media pipeline failed for {', '.join(failures)}"


if __name__ == "__main__":
    run(Path(sys.argv[1]))
