# Acceptance status

| Gate | Status | Evidence or blocker |
| --- | --- | --- |
| Owner-only access | PASS locally | Loopback owner-key, HttpOnly session and same-origin writes tested. Production immutable identity and channel binding remain unimplemented. |
| Durable receipt | PASS locally | Finalize records a persistent queue entry and a separate process picks it up after browser disconnect. |
| Laptop-independent processing | BLOCKED | Cloud queue, staging, worker deployment and account verification are pending. |
| Two usable speech captions | NOT TESTED | Synthetic review tracks pass format tests. Offline speech and translation quality require models and native-speaker evaluation. |
| Accurate metadata and chapters | NOT TESTED | Extractive title draft and manual editing exist. Automatic meaningful chapters are pending. |
| Valid thumbnail | PASS for mock | Synthetic JPEG generated and retrieved. Frame selection on real media awaits verification. |
| Private-first upload and real verification | NOT TESTED LIVE | Opt-in private test adapter and Docker images are built. A configured Google OAuth client, exact channel, and asset-specific approval are required. |
| Authorized publishing and scheduling | BLOCKED | Private simulation consent is tested. Actual publication and scheduling remain unimplemented. |
| Duplicate prevention | PASS locally | Idempotent finalization and source digest checks cover the simulated workflow. External reconciliation remains unimplemented. |
| Temporary media deletion | PASS locally | Chrome and Python test confirmed removal after mock completion. Expiry requires a running worker. |
| Quota fail-closed | BLOCKED for cloud | Local size and active-job limits are tested. Provider usage and per-job reservations are pending. |
| Zero additional charges | PASS locally, BLOCKED for cloud | Local tests started no cloud workload. Account-level protections across all cloud meters are unverified. |
| Secrets handling | PASS for tested mock flow | Browser test used a generated local key and no provider credentials. Production storage, security and licensing review are pending. |

**Current limit**: one active job per customer, source transfer up to 512,000,000 bytes by default (`CP_MAX_BYTES`), and 24-hour expiry for pending work. Offline media validation is configured for 900 seconds, 1920×1080 and 60 fps by default (`CP_MAX_DURATION`, `CP_MAX_WIDTH`, `CP_MAX_HEIGHT`). Treat these as configuration ceilings. There is no measured production capacity.

**Deployment**: the application side is ready for a single-host pilot. Before a real private test, finish the Google OAuth client, confirm the account's zero-charge safeguards, and obtain approval for the exact channel and asset. Studio remains the operational path for actual uploads and publication, and for unsupported settings such as cards, end screens and monetization.
