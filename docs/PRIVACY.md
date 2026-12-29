# Privacy and retention

CreatorPilot stores source and preview files on the machine running the worker. In the hosted profile, this is the operator's host and its private staging volume. Video and captions are prepared with offline models. With explicit private approval, the app sends the video, selected metadata, thumbnail, and caption tracks to the connected YouTube channel. The simulation keeps all media on the worker.

Source files, extracted audio, captions and thumbnails are temporary. The worker attempts removal on completion, cancellation, permanent failure and expiry. Pending jobs expire after 24 hours. Cleanup depends on a running worker and access to storage. Closed job records are swept after 30 days. Filesystem deletion does not establish physical media erasure.

Personal access uses the local owner key. Customer access uses the Google account's stable identifier and a browser session. CreatorPilot stores the linked channel name and ID, encrypted refresh credential, job status and resulting video IDs. Sign out to revoke the browser session. Disconnect YouTube to remove the saved refresh credential. An upload attempt record is retained by channel and file hash to prevent duplicate uploads. The operator must provide an account deletion contact and publish a site-specific privacy policy before admitting customers.

YouTube use is subject to the [YouTube Terms of Service](https://www.youtube.com/t/terms) and [Google Privacy Policy](https://policies.google.com/privacy). You can revoke provider access in [Google Account connections](https://myaccount.google.com/connections) and manage uploaded videos in [YouTube Studio](https://studio.youtube.com).
