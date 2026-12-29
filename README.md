# CreatorPilot AI

CreatorPilot runs a local, single-owner upload, review, and private YouTube simulation. The worker uses a durable SQLite queue. It keeps running after the browser closes while your PC and worker are running. Cloud execution and real YouTube are blocked. See [deployment feasibility](docs/FEASIBILITY.md) and [acceptance](docs/ACCEPTANCE.md).

## Run with Docker Desktop

Start Docker Desktop in Linux containers mode. From the repository root, run these commands in PowerShell. Enter a random key of at least 32 characters from your password manager at the prompt.

```powershell
$env:CP_OWNER_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Local owner key' -AsSecureString)).Password
docker compose up --build -d --wait
docker compose ps
docker compose logs -f api worker
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and sign in with the same key. Upload a small MP4 and wait for **Awaiting approval**. The review shows a synthetic thumbnail, Telugu and English sample captions, and editable title and description. Choose the review settings and click **Approve simulation**. The timeline ends at **Completed** and shows a simulated video ID. The initial build downloads the base images and dependencies. The Docker build runs the mock workflow locally.

Press Ctrl+C to exit the log view. To stop the app, run `docker compose down` in the same PowerShell session. The local Docker volume preserves the SQLite job history and any staging files awaiting worker cleanup across restarts.

## Windows setup without Docker

Use Python 3.11 and Node.js 24. Run these commands in PowerShell at the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
$env:CP_OWNER_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Local owner key' -AsSecureString)).Password
.\.venv\Scripts\python.exe -m uvicorn backend.api:app --host 127.0.0.1 --port 8000 --no-access-log
```

Use a randomly generated key of at least 32 characters from your local password manager. Enter the same key at startup and in the dashboard. Keep the API on loopback and use one API process.

Start the worker in a second PowerShell terminal at the same repository root.

```powershell
.\.venv\Scripts\python.exe -m backend.worker
```

Open [the local dashboard](http://127.0.0.1:8000). Upload an MP4 and wait for review. The default mock worker uses clearly marked synthetic artifacts. Review both captions, thumbnail and metadata and explicitly choose the policy fields before approving a private simulation. A mock video ID confirms a local simulation only.

## Offline media processing

Use the [manual media test guide](docs/MEDIA_TEST.md) to run real local processing in Docker on port 8001. The media stack has its own queue and uses offline model files mounted read-only. It prepares real review assets while YouTube actions are simulated.

From PowerShell, run `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start-local.ps1` to start the offline dashboard. It creates an ignored local `.env` if needed and reuses existing settings. Use the `CP_OWNER_KEY` in that file to sign in. Use the `-PrivateYouTube` switch only after configuring the OAuth credentials and authorized test file.

Review includes the source video, thumbnail, and editable SRT tracks. If automatic captions fail, enter both tracks and validate them before approval. For the optional authorized live private test, see [YouTube setup](docs/OAUTH.md).

For the separate customer profile with Google sign-in and per-customer YouTube connections, see the [customer pilot setup](docs/CUSTOMER_PILOT.md).

The intake cap defaults to 512,000,000 bytes, 900 seconds and 1920×1080, and is set with `CP_MAX_BYTES`, `CP_MAX_DURATION`, `CP_MAX_WIDTH` and `CP_MAX_HEIGHT`. Each customer holds one active job at a time. Offline media validation allows H.264/AAC MP4 at up to 60 fps. The mock worker checks byte integrity and uses fixture output regardless of media duration. Preview assets are removed on successful simulation. Cancellation and expired drafts are cleaned when the worker is running. Keep your source recording outside the staging folder.

## Verification

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\venv\Scripts\python.exe -m pytest -q
npm.cmd --prefix frontend run build
node frontend/smoke.mjs
```

The browser smoke test uses installed Chrome in headless mode. Set CP_BROWSER_CHANNEL to msedge to use installed Edge.

- [API](docs/API.md)
- [Hardening pass and open items](docs/HARDENING.md)
- [Architecture and recovery](docs/OPERATIONS.md)
- [Privacy and retention](docs/PRIVACY.md)
- [OAuth prerequisites](docs/OAUTH.md)
- [Benchmarks](docs/BENCHMARKS.md)
- [Progress](docs/PROGRESS.md)
- [Security practices and repository handoff](docs/SECURITY.md)
