# Private YouTube test

CreatorPilot has an optional private-only YouTube test mode. It uses the official OAuth and YouTube HTTPS APIs. The default Compose media mode simulates YouTube. Live behavior still requires manual verification with an authorized account and file.

## Setup

1. In the Google Cloud project you control, enable YouTube Data API v3. Verify the project's quota and the target channel's upload eligibility. Use a web OAuth client and set its exact redirect URI to `http://127.0.0.1:8001/api/youtube/callback`. Add your account as an allowed OAuth test user if applicable.
2. Run `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/setup-local-env.ps1`. Open the local `.env` and fill in `CP_YOUTUBE_CHANNEL`, `CP_YOUTUBE_CLIENT_ID`, and `CP_YOUTUBE_CLIENT_SECRET`. The setup script generates the owner and encryption keys. Keep them in the local file and preserve the encryption key for later restarts. Use the OAuth web client credentials from Google Cloud.
3. Authorize only the exact private test file by setting CP_YOUTUBE_TEST_SHA256 from your local copy. This records permission for one live attempt with that file on that channel. Confirm the exact file and channel again in the dashboard before starting an upload.

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath 'C:\path\to\approved-test.mp4').Hash
```

Copy that hash into `CP_YOUTUBE_TEST_SHA256` in `.env`, then start the profile.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start-local.ps1 -PrivateYouTube
```

Sign in to the dashboard, click **Connect YouTube**, and choose the intended channel at Google. Confirm the channel name and ID displayed after redirect. Upload the authorized file, verify both captions and the thumbnail, choose the audience and disclosure settings, choose **No** for subscriber notifications, and click **Upload privately to YouTube**. The separate simulation action remains available for initial checks.

On completion, use the Studio link and check the channel, private visibility, thumbnail and both captions. If any YouTube step fails after upload begins, inspect Studio. The application records one attempt per channel and source hash and will not start a second insertion for that source. An incomplete private video may remain in Studio. Public visibility and scheduling are outside this test mode.

Disconnect removes the local refresh credential. Revoke Google-side authorization in [Google Account connections](https://myaccount.google.com/connections). Review project-specific upload restrictions and testing-user token expiry before relying on persistent access.

- [Google OAuth for web server applications](https://developers.google.com/identity/protocols/oauth2/web-server)
- [YouTube resumable uploads](https://developers.google.com/youtube/data/guides/using_resumable_upload_protocol)
- [YouTube caption insertion](https://developers.google.com/youtube/data/reference/rest/v3/captions/insert)
