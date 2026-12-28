# Security and repository handoff

## Secrets and Git

Keep server credentials in an ignored local environment file. Commit the placeholder-only .env.example. For a hosted environment, inject equivalent environment variables from the deployment's secret store. Keep a stable CP_YOUTUBE_TOKEN_KEY for the environment that owns the token database. Customer refresh credentials are encrypted in that database. Limit access to the database and staging directory.

The Git ignore rules cover environment variants, common Google OAuth downloads, local databases, media, and build artifacts. Docker uses a separate allowlist for its build context. Before pushing, review the staged filenames and confirm that .env is ignored. Git ignore rules apply to untracked files. If a credential is ever committed or shared, rotate it and separately address the Git history.

```powershell
git status --short
git check-ignore .env .env.customer .env.production
git diff --cached --name-only
```

Review any changes to OAuth scopes, secrets, or Docker environment variables before releasing. Keep API access logs and proxy request logging configured so authorization callback query strings and cookies are excluded.

The current Pillow release is flagged for [CVE-2026-137940](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9). CreatorPilot limits Pillow decoding to JPEG thumbnails from FFmpeg and does not use ImageMath. Upgrade when a patched compatible package becomes available.

## Code boundaries

- FastAPI route dependencies enforce authenticated job ownership and same-origin writes.
- The authentication router owns sign-in and OAuth callback handling. Both flows reuse the same bounded, single-use authorization state implementation.
- The YouTube module is the external API adapter. The worker owns job execution and state transitions. Media handling and SQL access have separate modules.
- The pilot uses one API process, SQLite, and a serial worker. Public rollout still requires deployed account and channel verification, production storage and worker validation, quota controls, and operational security review.
