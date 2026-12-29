# Local test report

Environment Windows, Python 3.11.6, Node.js 24.16.0, installed Chrome in headless mode.

| Check | Result | Evidence |
| --- | --- | --- |
| Python integration tests | PASS, 5 tests | Owner origin checks, exact transfer size, one active job, durable worker handoff after logout, finalized upload idempotency, private-only consent, staged integrity failure, interrupted worker recovery, expiry, cancellation, SRT timing and staging deletion. |
| Frontend build | PASS | TypeScript type checking and Vite production build. |
| Chrome smoke test | PASS | Separate worker processed the job after the first tab closed. A new tab displayed review, submitted explicit private mock consent, and reached completion. The staging directory contained only the SQLite database afterward. |
| Docker Desktop Linux build and mock workflow | PASS | Both containers started, host health returned ok, and the Docker-hosted app served the dashboard, both synthetic SRTs and a JPEG. The worker completed the private simulation and removed the job staging directory. |
| Offline media regression checks | PASS | Seven Python tests and the frontend production build passed after adding media mode and spoken-language hints. |
| Offline audio and translation | PARTIAL | English-to-Telugu inference succeeded with Docker networking disabled. A native English synthetic speech test produced timed bilingual SRTs and three chapter entries, but misheard “arrays” as “a ray.” Telugu and mixed synthetic attempts remained unreliable after lowering the voice detection threshold and using the Telugu hint. |
| Offline video stack | PARTIAL | A network-disabled Docker run processed the English fixture with FFmpeg, produced both timed SRTs and chapter suggestions, and extracted an actual frame thumbnail. The three-clip dashboard API test did not pass under Docker build load. Telugu and mixed speech still need model-quality validation. |
| Core Python dependency consistency | PASS | pip check found no broken requirements. Starlette emitted a TestClient deprecation warning for HTTPX. |
| Natural speech and live cloud | NOT TESTED | Natural English, Telugu and mixed recordings still need owner review. No live account or approved YouTube test asset was used. |

Earlier, the multilingual model failed to produce usable Telugu text for the owner's 10-second generated clip. The Telugu-tuned checkpoint processed that exact clip in Docker with **Telugu** selected. In Chrome the job reached review with both timed SRT tracks, a source video preview and a frame thumbnail. Saving the caption text and cancelling the review both succeeded. The first cold run exceeded 150 seconds, and the session reconnected to finish review. Caption meaning and mixed-language accuracy still require owner review.

The optional YouTube API and worker images built using placeholder configuration. No live Google authorization or YouTube upload was attempted.

Reproduce with the commands in [the setup guide](../README.md). The mock fixture is intentionally plain synthetic bytes. No live data or credentials are sent to a cloud service by these tests.

Re-run on 2026-12-29 after the hardening pass: 21 Python tests, the frontend type check and the production build pass. The browser smoke test was not re-run here (no Chrome available); its staging assertion now ignores the SQLite WAL sidecar files.
