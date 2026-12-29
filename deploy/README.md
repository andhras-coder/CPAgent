# Hosted customer profile

The supported deployment shape is a **bounded, single-host pilot**. Run one API process and one worker on the same Linux Docker host with a persistent local volume. Bind the API to loopback port 8002 and terminate TLS at your controlled reverse proxy. Do not put the SQLite database or worker lock on a network filesystem or use the profile on an ephemeral host. This setup has no provider integration or autoscaling.

## Before opening intake

1. Confirm a qualifying host and hard INR 0 control across all billing meters. Confirm private persistent storage and its deletion behavior. The application gate cannot enforce provider billing. See [feasibility](../docs/FEASIBILITY.md).
2. Configure a production HTTPS origin; use [the customer OAuth setup](../docs/CUSTOMER_PILOT.md) for both callback URLs. Keep OAuth in Testing until the invited-account pilot is verified. Publish your homepage and privacy policy under your controlled domain and complete applicable Google verification before broad onboarding.
3. Point your HTTPS proxy to `127.0.0.1:8002`. Set an upload body limit that matches `CP_MAX_BYTES` (512,000,000 by default), preserve the original Host, and exclude OAuth callback query strings and cookies from request logs. On the host, stage the model directories from the pinned model download script. Supply credentials through an ignored env file or injected environment variables.
4. Set `CP_LAUNCH_EVIDENCE_DIR` to an operator-owned host directory readable by container UID 10001. The application can start with an empty evidence directory. New video jobs remain paused until current evidence is mounted.

```powershell
docker compose --env-file .env.customer -p creatorpilot-hosted -f compose.yaml -f compose.media.yaml -f compose.customers.yaml -f compose.hosted.yaml up --build -d --wait
```

## Admission and recovery

After actually checking provider spending protection, account-wide headroom, and YouTube project quota, record the result in `launch.json`. The format uses Unix UTC seconds for `checked_at` and `expires_at`, plus the booleans `provider_zero_charge_verified`, `processing_headroom_verified`, and `youtube_quota_verified`. Missing, malformed or stale evidence closes intake **only when `CP_REQUIRE_LAUNCH_EVIDENCE=1`**; it defaults to 0 so the site keeps taking uploads, and `CP_LAUNCH_EVIDENCE_TTL` (default 30 days) sets how old a check may be. Replace the file atomically from the host.

The default envelope allows one active job per customer, four active staging slots, five admissions per customer in a rolling 24 hours and sixty in a rolling 30 days (`CP_MAX_ACTIVE`, `CP_MAX_DAY`, `CP_MAX_MONTH`). The app requires a fresh worker heartbeat for new admissions. The worker holds a lock on the shared local volume and supervises each attempt for up to 30 minutes. Restarted jobs that may have touched YouTube require Studio review before any further action. Cleanup remains eligible even when intake is paused.

Monitor host uptime, staging usage, worker logs, and failed cleanup. The worker must be running to honor staging expiry. A host outage can delay deletion. Use SQLite's online backup mechanism for the database alone and protect copies containing encrypted credentials and job metadata. Exclude all video and preview folders. Before restoring, stop both services, retain the same token key, and reconcile any started YouTube attempts in Studio before opening intake again.

## Release checks

Use two invited Google accounts that control different test channels. Confirm the account boundaries and expected preview access, then approve one exact video for each private test within the upload limits. Verify each private video, channel, both captions, thumbnail and staging cleanup. Record the evidence before allowing additional customers. The hosted profile preserves the private-review flow. Public publication and scheduling remain separate work.

- [Google OAuth verification](https://support.google.com/cloud/answer/13463073)
- [YouTube quotas and audits](https://developers.google.com/youtube/data/guides/quota_and_compliance_audits)
