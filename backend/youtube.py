"""Owner-authorized private YouTube testing through the official HTTPS APIs."""

import base64
import hashlib
import json
import os
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx

from . import state as s

SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
API = "https://www.googleapis.com/youtube/v3/"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/"
OAUTH_TOKEN = "https://oauth2.googleapis.com/token"
CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
RETRY_STATUS = {408, 429, 500, 502, 503, 504}


class YouTubeError(Exception):
    pass


class TransientYouTubeError(YouTubeError):
    """A failure that a later retry can plausibly clear."""


def configured_channel():
    return os.getenv("CP_YOUTUBE_CHANNEL", "")


def enabled():
    return s.MODE == "local-media" and (s.CUSTOMERS or os.getenv("CP_YOUTUBE_PRIVATE_TEST") == "1")


def cipher():
    from cryptography.fernet import Fernet

    return Fernet(os.environ["CP_YOUTUBE_TOKEN_KEY"].encode())


def config():
    client_id = os.getenv("CP_YOUTUBE_CLIENT_ID")
    client_secret = os.getenv("CP_YOUTUBE_CLIENT_SECRET")
    if (not enabled() or not client_id or not client_secret
            or (not s.CUSTOMERS and not CHANNEL_ID.fullmatch(configured_channel()))):
        raise YouTubeError("Configure the YouTube client and exact channel before connecting.")
    try:
        cipher()
    except (KeyError, ValueError, ImportError) as exc:
        raise YouTubeError("Configure a valid YouTube token encryption key.") from exc
    return {"client_id": client_id, "client_secret": client_secret}


def configured():
    """True when a real Google client is present, so live uploads can be offered."""
    if not enabled():
        return False
    try:
        config()
    except YouTubeError:
        return False
    return True


def authorized_digest():
    return os.getenv("CP_YOUTUBE_TEST_SHA256", "").strip().lower()


def accepts_source(digest):
    if not enabled() or not digest:
        return False
    if s.CUSTOMERS:
        # Customers may publish to the channel they connected. The simulation is
        # an explicit choice in the dashboard, not the default. Setting
        # CP_CUSTOMER_PRIVATE_UPLOADS=0 is an operator opt-out.
        return configured() and os.getenv("CP_CUSTOMER_PRIVATE_UPLOADS") != "0"
    return digest == authorized_digest()


def authorization_url(redirect, state, verifier, sign_in=False):
    client = config()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = {"client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
              "scope": "openid" if sign_in else SCOPE,
              "access_type": "online" if sign_in else "offline",
              "prompt": "select_account" if sign_in else "consent select_account",
              "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)


def token_request(data):
    last = None
    for attempt in range(3):
        try:
            response = httpx.post(OAUTH_TOKEN, data={**config(), **data}, timeout=20, trust_env=False)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            last = exc
            if exc.response.status_code not in RETRY_STATUS or attempt == 2:
                break
        except (httpx.RequestError, ValueError) as exc:
            last = exc
            if attempt == 2:
                break
        time.sleep(2 + attempt * 2)
    raise YouTubeError("Google authorization failed. Check the client settings or reconnect the channel.") from last


def request(client, method, url, operation, retries=None, **kwargs):
    """Call a YouTube endpoint, retrying transient failures on safe requests."""
    attempts = (2 if retries is None and method in {"GET", "HEAD"} else (retries or 0)) + 1
    for attempt in range(attempts):
        try:
            response = client.request(method, url, **kwargs)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if operation == "channel check" and status == 403:
                try:
                    error = exc.response.json()["error"]
                    reasons = {item.get("reason") for key in ("errors", "details")
                               for item in error.get(key, []) if isinstance(item, dict)
                               and isinstance(item.get("reason"), str)}
                except (ValueError, KeyError, TypeError, AttributeError):
                    reasons = set()
                if reasons & {"accessNotConfigured", "SERVICE_DISABLED"}:
                    raise YouTubeError("Enable YouTube Data API v3 in the Google Cloud project that owns the OAuth client, then reconnect.") from exc
                if reasons & {"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}:
                    raise YouTubeError("Google did not authorize the channel check. Reconnect and grant the requested YouTube permission.") from exc
                if reasons & {"channelForbidden", "youtubeSignupRequired"}:
                    raise YouTubeError("Select the Google account or Brand Account that manages the intended YouTube channel, then reconnect.") from exc
                if reasons & {"quotaExceeded", "dailyLimitExceeded", "QUOTA_EXCEEDED"}:
                    raise YouTubeError("The OAuth project's YouTube Data API quota was exceeded. Check project quota before reconnecting.") from exc
            if status in RETRY_STATUS and attempt + 1 < attempts:
                time.sleep(min(2 + attempt * 3, 8))
                continue
            if status in RETRY_STATUS:
                raise TransientYouTubeError(f"YouTube {operation} returned HTTP {status}.") from exc
            raise YouTubeError(f"YouTube {operation} returned HTTP {status}.") from exc
        except httpx.RequestError as exc:
            if attempt + 1 < attempts:
                time.sleep(min(2 + attempt * 3, 8))
                continue
            raise TransientYouTubeError(f"YouTube {operation} could not be verified.") from exc
        except ValueError as exc:
            raise YouTubeError(f"YouTube {operation} returned an unreadable response.") from exc
    raise YouTubeError(f"YouTube {operation} could not be verified.")


def google_client(token):
    if not isinstance(token, str) or not token:
        raise YouTubeError("Google returned no access token.")
    return httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=30, trust_env=False)


def verify_channel(client, expected=None):
    data = request(client, "GET", API + "channels", "channel check",
                   params={"mine": "true", "part": "id,snippet", "maxResults": 50})
    channels = data.get("items", [])
    if (len(channels) != 1 or data.get("nextPageToken")
            or not CHANNEL_ID.fullmatch(channels[0].get("id", ""))
            or (expected is not None and channels[0]["id"] != expected)):
        raise YouTubeError("Google authorized a different or ambiguous YouTube channel.")
    return channels[0]


def exchange(code, redirect, verifier):
    return token_request({"grant_type": "authorization_code", "code": code,
                          "redirect_uri": redirect, "code_verifier": verifier})


def google_identity(code, redirect, verifier):
    tokens = exchange(code, redirect, verifier)
    with google_client(tokens.get("access_token")) as client:
        profile = request(client, "GET", "https://openidconnect.googleapis.com/v1/userinfo", "identity check")
    subject = profile.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 255:
        raise YouTubeError("Google did not return a usable account identity.")
    return {"subject": "google:" + subject, "email": profile.get("email"),
            "name": profile.get("name"), "verified": profile.get("email_verified") is True}


def connect(code, redirect, verifier, customer=s.LOCAL_OWNER):
    tokens = exchange(code, redirect, verifier)
    if not tokens.get("refresh_token") or SCOPE not in tokens.get("scope", "").split():
        raise YouTubeError("Google did not grant the offline YouTube permission required.")
    with google_client(tokens.get("access_token")) as client:
        channel = verify_channel(client, None if s.CUSTOMERS else configured_channel())
    with s.database() as db:
        values = (channel["id"], channel["snippet"]["title"][:200],
                  cipher().encrypt(tokens["refresh_token"].encode()))
        if s.CUSTOMERS:
            db.execute("INSERT OR REPLACE INTO customer_youtube VALUES (?, ?, ?, ?)", (customer, *values))
        else:
            db.execute("INSERT OR REPLACE INTO youtube_connection VALUES (1, ?, ?, ?)", values)


def get_connection(db, customer=s.LOCAL_OWNER):
    if not enabled():
        return None
    if s.CUSTOMERS:
        return db.execute("SELECT channel_id, title, secret FROM customer_youtube WHERE customer_id = ?",
                          (customer,)).fetchone()
    return db.execute("SELECT channel_id, title, secret FROM youtube_connection WHERE singleton = 1 "
                      "AND channel_id = ?", (configured_channel(),)).fetchone()


def access_token(customer=s.LOCAL_OWNER, channel_id=None):
    from cryptography.fernet import InvalidToken

    with s.database(readonly=True) as db:
        row = get_connection(db, customer)
    if not row or (channel_id and row["channel_id"] != channel_id):
        raise YouTubeError("Connect the configured YouTube channel first.")
    try:
        refresh = cipher().decrypt(row["secret"]).decode()
    except InvalidToken as exc:
        raise YouTubeError("The saved channel credential could not be read. Reconnect YouTube.") from exc
    return token_request({"grant_type": "refresh_token", "refresh_token": refresh}).get("access_token")


def video_session(client, size, consent):
    body = {
        "snippet": {"title": consent["title"], "description": consent["description"], "categoryId": "27"},
        "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": consent["made_for_kids"],
                   "containsSyntheticMedia": consent["altered_content"], "license": consent["license"]},
    }
    try:
        response = client.post(UPLOAD + "videos",
            params={"uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "false"},
            headers={"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"}, json=body)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise YouTubeError("YouTube could not open an upload session. Check Studio before retrying.") from exc
    url = response.headers.get("location", "")
    target = urlsplit(url)
    if target.scheme != "https" or target.netloc not in {"www.googleapis.com", "youtube.googleapis.com"}:
        raise YouTubeError("YouTube returned an unexpected resumable upload URL.")
    return url


def upload_video(client, url, source, size):
    offset = 0
    probe = False
    with source.open("rb") as video:
        for _ in range(12):
            if probe:
                payload, content_range = b"", f"bytes */{size}"
            else:
                video.seek(offset)
                payload = video.read(8 * 1024 * 1024)
                content_range = f"bytes {offset}-{offset + len(payload) - 1}/{size}"
            try:
                response = client.put(url, headers={"Content-Range": content_range,
                                      "Content-Type": "video/mp4"}, content=payload)
            except httpx.RequestError:
                probe = True
                time.sleep(2)
                continue
            if response.status_code in {200, 201}:
                try:
                    video_id = response.json()["id"]
                except (ValueError, KeyError):
                    break
                if isinstance(video_id, str) and VIDEO_ID.fullmatch(video_id):
                    return video_id
                break
            if response.status_code == 308:
                confirmed = response.headers.get("range")
                match = re.fullmatch(r"bytes=0-(\d+)", confirmed) if confirmed else None
                offset = int(match[1]) + 1 if match else 0
                if offset >= size or (confirmed and not match):
                    break
                probe = False
                continue
            if response.status_code in RETRY_STATUS:
                probe = True
                delay = response.headers.get("retry-after", "")
                if delay and (not delay.isdecimal() or int(delay) > 15):
                    break
                time.sleep(max(2, int(delay)) if delay else 2)
                continue
            break
    raise YouTubeError("Upload outcome is uncertain. Check YouTube Studio before another attempt.")


def multipart(client, operation, metadata, content_type, payload):
    boundary = secrets.token_hex(24)
    head = f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode()
    media = f"\r\n--{boundary}\r\nContent-Type: {content_type}\r\n\r\n".encode()
    body = head + json.dumps(metadata).encode() + media + payload + f"\r\n--{boundary}--\r\n".encode()
    return request(client, "POST", UPLOAD + operation, "caption insertion",
                   params={"uploadType": "multipart", "part": "snippet"},
                   headers={"Content-Type": f"multipart/related; boundary={boundary}"}, content=body)


def verify_video(client, video_id, channel_id):
    for _ in range(18):
        try:
            results = request(client, "GET", API + "videos", "video verification",
                              params={"id": video_id, "part": "snippet,status,processingDetails"})
        except TransientYouTubeError:
            time.sleep(5)
            continue
        for video in results.get("items", []):
            if video["snippet"]["channelId"] != channel_id or video["status"]["privacyStatus"] != "private":
                raise YouTubeError("YouTube returned an unexpected channel or visibility. Check Studio.")
            processing = video.get("processingDetails", {}).get("processingStatus")
            if processing == "succeeded" or video["status"].get("uploadStatus") == "processed":
                return
            if processing in {"failed", "terminated"} or video["status"].get("uploadStatus") in {"failed", "rejected"}:
                raise YouTubeError("YouTube rejected or failed processing the private video. Check Studio.")
        time.sleep(5)
    raise YouTubeError("Private YouTube processing is still pending. Check Studio.")


def upload_assets(client, video_id, folder):
    result = request(client, "POST", UPLOAD + "thumbnails/set", "thumbnail upload",
                     params={"videoId": video_id, "uploadType": "media"},
                     headers={"Content-Type": "image/jpeg"}, content=(folder / "thumbnail.jpg").read_bytes())
    if not result.get("items"):
        raise YouTubeError("YouTube did not confirm the thumbnail.")
    caption_ids = set()
    for language in ("en", "te"):
        response = multipart(client, "captions",
                             {"snippet": {"videoId": video_id, "language": language,
                                          "name": "CreatorPilot " + language, "isDraft": False}},
                             "application/octet-stream", (folder / f"{language}.srt").read_bytes())
        if not response.get("id"):
            raise YouTubeError("YouTube did not return a caption ID.")
        caption_ids.add(response["id"])
    for _ in range(12):
        try:
            result = request(client, "GET", API + "captions", "caption verification",
                             params={"videoId": video_id, "part": "snippet"})
        except TransientYouTubeError:
            time.sleep(5)
            continue
        targets = {caption["id"]: caption["snippet"]["status"] for caption in result.get("items", [])
                   if caption["id"] in caption_ids}
        if "failed" in targets.values():
            raise YouTubeError("YouTube rejected a caption track. Check Studio.")
        if targets.keys() == caption_ids and all(status == "serving" for status in targets.values()):
            return
        time.sleep(5)
    raise YouTubeError("YouTube caption processing is still pending. Check Studio.")
