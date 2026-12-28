# Implementation plan

1. Verify provider and YouTube policy gates.
2. Build a loopback owner UI, durable local queue and separate worker.
3. Validate original media and generate bilingual review artifacts.
4. Exercise approval, mock publishing, cleanup and interrupted-job recovery.
5. Gate real YouTube and cloud deployment on account verification, measured costs, and asset-specific consent.

The local database is SQLite. A single machine runs the development API and worker as separate processes. Cloud admission needs PostgreSQL and shared private staging.