# Architecture and recovery

```mermaid
flowchart LR
    Owner -->|Loopback session| Dashboard
    Dashboard -->|Upload and approval| FastAPI
    FastAPI -->|Source bytes| Staging
    FastAPI -->|Transactional state| SQLite
    Worker -->|Claim and update| SQLite
    Worker -->|Validate and generate preview| Staging
    Worker -->|Private simulation| MockYouTube
```

Start the worker again after a process failure. It marks previously interrupted work for cleanup. Queued and manually approved jobs remain eligible. A local job in an active processing step has no automatic whole-job retry. If staging deletion fails, inspect access and file handles under CP_DATA, resolve the failure, and leave the worker running to retry cleanup. Close preview tabs if Windows is holding a file open. The worker owns a local exclusive socket. If startup reports an address in use, check for an already running worker or another application on TCP port 48762.

To roll back a local software update, stop both processes, restore the prior files from your versioned copy, and check database compatibility before restart. Preserve the original recording separately. The SQLite database has minimal job and consent data, while staged video and generated assets reside in per-job folders. Avoid copying staging into backups.

Cloud sequencing requires a dedicated PostgreSQL role, private object storage, a transactional queue/outbox, a bounded worker and scheduled deletion. Close intake when quota evidence is stale or retention guarantees are compromised. Keep production disabled until the account, workload and private test gates pass.