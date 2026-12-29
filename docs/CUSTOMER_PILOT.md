# Customer pilot

The customer profile adds Google sign-in, a separate encrypted YouTube connection for each customer, and owner-scoped jobs and preview assets. The personal Docker profile remains available on port 8001. The customer profile uses a separate data volume and binds to loopback on port 8002.

## Try Google sign-in locally

Add both authorized redirect URIs to the Google OAuth web client used for your test:

- `http://localhost:8002/api/auth/google/callback`
- `http://localhost:8002/api/youtube/callback`

Leave the existing port 8001 redirect URI in place for the personal profile. From the repository in PowerShell, run:

```powershell
$env:CP_CUSTOMER_ORIGIN = 'http://localhost:8002'
$env:CP_CUSTOMER_PRIVATE_UPLOADS = '1'
docker compose --env-file .env -p creatorpilot-customers -f compose.yaml -f compose.media.yaml -f compose.customers.yaml up --build -d --wait
```

Open http://localhost:8002 and click **Continue with Google**. Use the same hostname as the configured redirect URIs. Local customer mode allows sign-in, channel linking, and simulated jobs.

## Start an authorized pilot

1. Configure an HTTPS reverse proxy under an origin you control. Route it to the loopback service at port 8002. Keep the pilot restricted to invited users at the proxy or through the OAuth test user allowlist.
2. In the pilot Google Cloud project, enable YouTube Data API v3 and create a web OAuth client. Register both callback paths on the exact HTTPS origin.
   - `/api/auth/google/callback`
   - `/api/youtube/callback`
3. Use a separate local configuration file copied from .env.example. Set CP_CUSTOMER_ORIGIN to the exact origin without a trailing slash, CP_YOUTUBE_CLIENT_ID and CP_YOUTUBE_CLIENT_SECRET to the pilot client, and CP_YOUTUBE_TOKEN_KEY to a stable Fernet key. Compose also requires an owner key during configuration. The customer profile disables owner-key sign-in.
4. Download the local models with scripts/download-media-models.ps1. Live uploads are on by default once the Google client is set; set CP_CUSTOMER_PRIVATE_UPLOADS=0 to keep the pilot on the simulation.

```powershell
docker compose --env-file .env.customer -p creatorpilot-customers -f compose.yaml -f compose.media.yaml -f compose.customers.yaml up --build -d --wait
```

Sign in as two different Google users in separate browser profiles and connect a different channel for each. Check that each user sees their own channel and job history. Confirm that following a copied job or preview link from the other browser returns 404. Each customer holds one active job, and the worker processes one job at a time.

Each customer reviews the processed video and explicitly approves the displayed channel. The worker checks the stored file hash and re-verifies the channel using that customer's token before sending video bytes. The existing private-test upload caps also apply to the pilot. To limit sign-in to invited accounts, set CP_ALLOWED_EMAILS to a comma-separated list of Google emails.

## Public launch gates

The [hosted deployment profile](../deploy/README.md) adds bounded admission, process recovery, and isolated host storage. It requires a qualifying host and an operator's current spending and quota evidence.

The pilot uses SQLite, one host, a serial worker, and temporary local staging. Before opening public signup, complete durable multi-worker storage and queue design, capacity and quota controls, security and privacy review, OAuth verification, and a live private test for each of two channel owners. Hosting is subject to the previously agreed spending and retention constraints. Public publishing and scheduling are pending.

- [Google OpenID Connect](https://developers.google.com/identity/openid-connect/openid-connect)
- [Google OAuth verification](https://support.google.com/cloud/answer/13463073)
- [YouTube channel discovery](https://developers.google.com/youtube/data/reference/rest/v3/channels/list)
