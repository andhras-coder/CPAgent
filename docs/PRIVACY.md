# Privacy and retention

CreatorPilot currently stores your source and preview files in a local working directory. Local media mode processes them with offline models. The mock workflow has no YouTube account connection or uploads. Source, extracted audio, captions and thumbnail are temporary. The worker attempts removal on completed simulations, cancellation, permanent failure, and expiry. Pending jobs expire after 24 hours. Cleanup depends on a running worker and file access. Closed job records are swept after 30 days. Local filesystem deletion does not establish physical media erasure.

Access is limited by a browser session initialized with the locally configured owner key. Sign out to revoke that session. A local administrator can stop the processes and remove the application's data directory after retaining any recordings they need. No analytics or notification service is connected.

A future YouTube connection is subject to the [YouTube Terms of Service](https://www.youtube.com/t/terms) and [Google Privacy Policy](https://policies.google.com/privacy). Existing third-party access can be reviewed in [Google Account connections](https://myaccount.google.com/connections).