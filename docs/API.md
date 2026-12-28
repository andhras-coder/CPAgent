# Local HTTP API

The app serves the dashboard at / and health at GET /health. POST /api/auth/login accepts a JSON key and returns an HttpOnly session cookie. Protected mutations require the configured Origin header. POST /api/auth/logout invalidates the session. GET /api/me identifies the local and YouTube modes. GET /api/limits reports admission caps.

1. POST /api/jobs/upload-intent with size, a UUID request_key, and an optional speech_language of auto, en, or te. Repeating the key with the same size and language returns the existing intent.
2. PUT /api/jobs/{id}/source with exact Content-Length and binary source bytes.
3. POST /api/jobs/{id}/complete-upload verifies received size, hashes the source, and records QUEUED.
4. GET /api/jobs and GET /api/jobs/{id} show current state. Details include the transition timeline.
5. GET /api/jobs/{id}/preview returns metadata during review. Append /en.srt, /te.srt or /thumbnail.jpg for the corresponding preview.
   Local media also exposes /original.mp4 and the /en.vtt and /te.vtt playback tracks during review. PUT /api/jobs/{id}/captions saves both SRT texts after timing and script validation.
6. POST /api/jobs/{id}/approve with title, description, made_for_kids, altered_content, license, notify_subscribers and private visibility.
7. POST /api/jobs/{id}/cancel requests staging cleanup before processing or while review is pending.

The optional private-test profile enables POST /api/youtube/connect, GET /api/youtube/callback and POST /api/youtube/disconnect. Use the owner's authenticated browser to initiate the connection. Approval defaults to simulation. An explicit live_private approval also requires the configured channel and exact preauthorized source hash.
