# Hardening pass

What changed after the code review on 2026-12-29, and what is still open.

## Real uploads work by default for customers

- `backend/youtube.py`: a customer who has connected a channel now gets the real
  private upload as the primary action, as soon as the Google client is
  configured. The simulation stays available as an explicit **Simulate only**
  button. Setting `CP_CUSTOMER_PRIVATE_UPLOADS=0` keeps every customer on the
  simulation.
- The single-owner profile still requires `CP_YOUTUBE_TEST_SHA256`, so a local
  run cannot publish an unapproved file.

## Limits that let more than one customer use the service

- `backend/admission.py`: the daily and monthly counters are now per customer
  (`CP_MAX_DAY`, `CP_MAX_MONTH`). The global slot count (`CP_MAX_ACTIVE`) only
  bounds staging disk use.
- `backend/state.py`: the active-job index is keyed by customer in every
  profile, so one customer uploading no longer blocks another. A single owner
  still holds one job at a time.
- `backend/api.py`: the daily admission is taken when an upload finishes, not
  when it starts, so an abandoned upload no longer uses the day's allowance.
  Cancelled and expired jobs give their admission back.
- Intake limits are configuration: `CP_MAX_BYTES` (default 512 MB),
  `CP_MAX_DURATION` (900 s), `CP_MAX_WIDTH`/`CP_MAX_HEIGHT` (1920×1080). The
  dashboard reads them from `/api/limits`.
- `CP_MAX_INTENTS_PER_HOUR` (default 20) limits how many uploads one customer
  can start per hour.

## The launch evidence gate no longer pauses the site

- `CP_REQUIRE_LAUNCH_EVIDENCE` defaults to 0, so intake does not stop when the
  evidence file goes stale. Set it to 1 to make fresh evidence mandatory, with
  `CP_LAUNCH_EVIDENCE_TTL` (default 30 days) as the window.

## Sessions and sign-in

- Sessions live in SQLite (`owner_sessions`, `customer_sessions`), so a restart
  no longer signs everybody out.
- Sessions slide while in use and default to 12 hours (`CP_SESSION_SECONDS`).
- The dashboard returns to the sign-in screen when a request comes back 401.
- OAuth state is stored in `oauth_states`, so a restart between the Google
  redirect and the callback no longer loses the flow.
- Failed owner sign-ins are rate limited (`CP_LOGIN_MAX_ATTEMPTS` per
  `CP_LOGIN_WINDOW_SECONDS`) and Google sign-in starts are capped per client.
- Origins are compared by scheme, host and port, and `CP_ALLOWED_ORIGINS` adds
  extra origins such as a `www` host or a proxy front end.
- Customers now store the Google email and name. `CP_ALLOWED_EMAILS` turns
  sign-in into an invite list, and `GET /api/admin/summary` (owner key) lists
  customers and recent jobs.

## YouTube failures are retried, and a retry is possible

- `backend/youtube.py`: transient HTTP and network failures are retried on safe
  requests, and the post-upload verification loops tolerate them instead of
  failing the job on the first blip.
- If finishing an upload still fails, the job error names the private video id
  and asks for a Studio check.
- `POST /api/jobs/{id}/reset-attempt` clears the one-attempt record after the
  customer confirms in Studio that nothing was uploaded. The dashboard shows
  the button on a failed live job.

## SQLite, uploads and models

- WAL journal mode, a 30 second busy timeout, one schema pass per process, and
  read-only connections for read requests (`backend/state.py`).
- Upload bytes are written off the event loop in 4 MB batches
  (`backend/api.py`), so a large upload no longer freezes other requests.
- Speech and translation models load once per worker process
  (`backend/media.py`, `CP_MODEL_CACHE=0` disables). Hosted mode runs each job
  in a child process; `CP_HOSTED_INPROCESS=1` keeps the models loaded instead.
- `/health` checks the database and reports worker heartbeat age. The worker
  container now has its own healthcheck (`python -m backend.worker --health`).
- `edit_captions` derives a missing duration from the submitted cues instead of
  calling ffprobe in the API image.

## Dependencies and images

- `pytest` moved to `requirements-dev.txt`, so the runtime image stays lean.
- Pillow is pinned to `>=13.0.0,<14` so the 13.1.0 fix for
  GHSA-rr9w-vmjp-9cg9 is picked up on the next rebuild. CreatorPilot only
  decodes JPEG frames from FFmpeg and never calls ImageMath, so the reported
  path is not reachable here.

## Still open, and why

- **Google OAuth verification.** Publishing the app is his to do. Until then the
  consent screen says the app is unverified and, in Testing status, refresh
  tokens expire after 7 days.
- **Job-finished notifications.** Needs an email or push provider. Nothing was
  signed up for under the zero-cost rule. The dashboard still polls; a webhook
  or mail switch can be added behind a config flag later.
- **Billing and plans.** No payment provider, no usage metering per customer
  beyond the admission counters.
- **Multi-worker scaling.** One API process, one serial worker and SQLite remain
  the design. PostgreSQL, object storage and a shared queue are still the step
  before real volume.
- **HTTPS.** The app expects a reverse proxy in front of `127.0.0.1:8002` with
  `CP_ORIGIN` set to the exact public origin. No proxy or certificate config is
  shipped in the repository.
- **YouTube quota.** Two caption tracks cost 800 units per video against the
  shared 10,000 unit daily pool, so roughly 10 to 12 videos a day on the default
  free quota.
