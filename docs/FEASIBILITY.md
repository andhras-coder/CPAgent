# Deployment feasibility

Documentation review dated 2026-12-28. Application-side blockers were addressed on 2026-12-29 ([hardening pass](HARDENING.md)). Account settings, host choice and cloud measurements are still pending, so deployment is now a hosting decision rather than a code one.

| Provider | Published constraints | Decision |
| --- | --- | --- |
| Modal Starter | Pricing advertises $30 in monthly credits. Workspace usage and net spend limits are separate. Asynchronous functions support independent execution. | Verify an enforceable $0 net cap, coverage across all meters, and a gross cap at or below $24 with account headroom. Confirm cancellation, cleanup scheduling, retention and usage freshness. |
| Supabase Free | 50 MB per object, 1 GB storage, 500 MB database, 5 GB uncached plus 5 GB cached egress. Pause after one inactive week. | Candidate for private staging and durable state. Verify actual project limits, pause recovery, expiry during outages, and account-wide usage. |
| YouTube Data API | Default 100 inserts/day and 100/minute in a dedicated bucket. The shared pool is 10,000 units/day, with the reset at Pacific midnight. Caption insertion is 400 units per track. | Verify project and channel restrictions before any real writes. Reserve polling and cleanup before admission. |

Ten 45 MB source downloads would consume 450 MB of storage egress before retries, previews, or other workloads. Ten 30-minute attempts would reserve five execution hours before cold starts, builds, idle time and cleanup. Two inserts of caption tracks cost 800 units per video before other requests. These figures are planning inputs. Actual worst-case monthly costs, egress, disk, memory, and deadlines require measurement.

Render Free documents production limitations. Hugging Face Spaces is unevaluated as a durable private worker with enforceable spending and cleanup. GitHub Actions is configured only for bounded software checks. Confirm CI allowances before running the workflow on a hosted repository.

Account-level OAuth verification, visibility restrictions, channel eligibility and project quotas remain separate from the published default API quota.

Sources
- [Modal pricing](https://modal.com/pricing)
- [Modal budgets](https://modal.com/docs/guide/budgets)
- [Modal job processing](https://modal.com/docs/guide/job-queue)
- [Modal function deadlines](https://modal.com/docs/guide/timeouts)
- [Modal request deadlines](https://modal.com/docs/guide/webhook-timeouts)
- [Supabase Free pricing](https://supabase.com/pricing)
- [Supabase object limits](https://supabase.com/docs/guides/storage/uploads/file-limits)
- [Supabase egress](https://supabase.com/docs/guides/platform/manage-your-usage/egress)
- [Render Free limitations](https://render.com/docs/free)
- [Hugging Face Spaces](https://huggingface.co/docs/hub/spaces-overview)
- [YouTube quota calculator](https://developers.google.com/youtube/data/determine_quota_cost)
- [YouTube upload](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert)
- [YouTube captions](https://developers.google.com/youtube/data/reference/rest/v3/captions/insert)
- [YouTube minimum functionality](https://developers.google.com/youtube/terms/required-minimum-functionality)
