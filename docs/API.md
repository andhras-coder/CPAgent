# Local HTTP API

The app serves the dashboard at / and health at GET /health, which also reports the database state and the age of the worker heartbeat. POST /api/auth/login accepts a JSON key and returns an HttpOnly session cookie. Protected mutations require a configured Origin header. POST /api/auth/logout invalidates the session. GET /api/me identifies the local and YouTube modes. GET /api/limits reports the configured intake caps and session length. GET /api/admin/summary lists customers and recent jobs and requires an owner-key session.

1. POST /api/jobs/upload-intent with size, a UUID request_key, and an optional speech_language of auto, en, or te. Repeating the key with the same size and language returns the existing intent.
2. PUT /api/jobs/{id}/source with exact Content-Length and binary source bytes.
3. POST /api/jobs/{id}/complete-upload verifies received size, hashes the source, and records QUEUED.
4. GET /api/jobs and GET /api/jobs/{id} show current state. Details include the transition timeline.
5. GET /api/jobs/{id}/preview returns metadata during review. Append /en.srt, /te.srt or /thumbnail.jpg for the corresponding preview.
   Local media also exposes /original.mp4 and the /en.vtt and /te.vtt playback tracks during review. PUT /api/jobs/{id}/captions saves both SRT texts after timing and script validation.
6. POST /api/jobs/{id}/approve with title, description, made_for_kids, altered_content, license, notify_subscribers and private visibility.
7. POST /api/jobs/{id}/cancel requests staging cleanup before processing or while review is pending.
8. POST /api/jobs/{id}/reset-attempt clears the one-attempt record for a failed live upload after the customer confirms in YouTube Studio that nothing was uploaded. The body is {"confirmed_not_uploaded": true}.

The optional private-test profile enables POST /api/youtube/connect, GET /api/youtube/callback and POST /api/youtube/disconnect. Use the owner's authenticated browser to initiate the connection. In the customer profile a connected channel makes the real private upload the primary action; **Simulate only** stays available. The single-owner profile still needs the exact preauthorized source hash.
