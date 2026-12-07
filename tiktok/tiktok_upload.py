#!/usr/bin/env python3
"""
Upload a video to TikTok with a caption and exactly 5 hashtags,
using TikTok's official Content Posting API.

Two subcommands:

    # One-time: get a refresh token via OAuth (opens an auth URL, you paste the code back)
    python tiktok_upload.py auth

    # Post a video
    python tiktok_upload.py post \
        --video clip.mp4 \
        --caption "G80 M3 getting the CSL yellow DRL treatment in the workshop" \
        --hashtags "#bmw #m3 #csl #carmods #londoncars"

Credentials come from environment variables (or a .env file you source), and
tokens are cached in a local JSON file so you only log in once.

Required env vars:
    TIKTOK_CLIENT_KEY       your app's client key
    TIKTOK_CLIENT_SECRET    your app's client secret
Optional:
    TIKTOK_REDIRECT_URI     OAuth redirect URI registered on your app (for `auth`)
    TIKTOK_TOKEN_CACHE      path to the token cache file (default: ./.tiktok_tokens.json)

This script talks only to TikTok's documented API. It does NOT automate the
tiktok.com website, which would breach TikTok's terms. See README.md for the
one-time developer-portal setup and the important limits (e.g. unaudited apps
can only post privately / to drafts).

API field shapes follow TikTok's Content Posting API docs; if TikTok changes a
field, check https://developers.tiktok.com/doc/content-posting-api-reference .
"""

from __future__ import annotations

import argparse
import json
import math
import mimetypes
import os
import sys
import time
import webbrowser
from pathlib import Path

try:
    import requests
except ImportError:
    sys.exit("This script needs the 'requests' package. Install it with: pip install requests")


# --- Constants ---------------------------------------------------------------

API = "https://open.tiktokapis.com/v2"
AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = f"{API}/oauth/token/"
CREATOR_INFO_URL = f"{API}/post/publish/creator_info/query/"
DIRECT_POST_INIT_URL = f"{API}/post/publish/video/init/"
DRAFT_INIT_URL = f"{API}/post/publish/inbox/video/init/"
STATUS_URL = f"{API}/post/publish/status/fetch/"

# Scopes: video.publish = post directly; video.upload = send to drafts (inbox).
SCOPES = "user.info.basic,video.publish,video.upload"

# TikTok chunk rules: each chunk 5MB-64MB; the final chunk may absorb the
# remainder (up to 128MB). Files <= one chunk are uploaded in a single PUT.
MB = 1024 * 1024
CHUNK_SIZE = 64 * MB
MAX_TITLE_LEN = 2200
REQUIRED_HASHTAGS = 5
DEFAULT_CACHE = ".tiktok_tokens.json"


# --- Credentials & token handling -------------------------------------------

def _cache_path() -> Path:
    return Path(os.environ.get("TIKTOK_TOKEN_CACHE", DEFAULT_CACHE))


def _read_cache() -> dict:
    p = _cache_path()
    if p.exists():
        try:
            return json.loads(p.read_text())
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _write_cache(data: dict) -> None:
    p = _cache_path()
    p.write_text(json.dumps(data, indent=2))
    try:
        os.chmod(p, 0o600)  # tokens are secrets; keep them owner-only
    except OSError:
        pass


def _require_env(name: str) -> str:
    val = os.environ.get(name)
    if not val:
        sys.exit(f"Missing required environment variable: {name}")
    return val


def _tiktok_error(resp: requests.Response) -> str:
    """Pull TikTok's structured error (code / message / log_id) out of a response."""
    try:
        err = resp.json().get("error", {})
    except ValueError:
        return f"HTTP {resp.status_code}: {resp.text[:400]}"
    return (
        f"code={err.get('code')} message={err.get('message')!r} "
        f"log_id={err.get('log_id')} (HTTP {resp.status_code})"
    )


def get_access_token() -> str:
    """
    Return a valid access token, refreshing it with the stored refresh token
    when needed. Run the `auth` subcommand once to create the refresh token.
    """
    cache = _read_cache()
    now = time.time()

    if cache.get("access_token") and cache.get("access_expires_at", 0) > now + 60:
        return cache["access_token"]

    refresh_token = cache.get("refresh_token") or os.environ.get("TIKTOK_REFRESH_TOKEN")
    if not refresh_token:
        sys.exit(
            "No valid access token and no refresh token found.\n"
            "Run:  python tiktok_upload.py auth   (one time) to create one."
        )

    client_key = _require_env("TIKTOK_CLIENT_KEY")
    client_secret = _require_env("TIKTOK_CLIENT_SECRET")

    resp = requests.post(
        TOKEN_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "client_key": client_key,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        timeout=30,
    )
    if resp.status_code != 200 or "access_token" not in resp.json():
        sys.exit(f"Token refresh failed: {_tiktok_error(resp)}")

    tok = resp.json()
    cache.update(
        access_token=tok["access_token"],
        access_expires_at=now + int(tok.get("expires_in", 86400)),
        refresh_token=tok.get("refresh_token", refresh_token),  # refresh tokens can rotate
        open_id=tok.get("open_id", cache.get("open_id")),
    )
    _write_cache(cache)
    return cache["access_token"]


def _auth_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
    }


# --- OAuth login (subcommand: auth) -----------------------------------------

def cmd_auth(args: argparse.Namespace) -> None:
    client_key = _require_env("TIKTOK_CLIENT_KEY")
    client_secret = _require_env("TIKTOK_CLIENT_SECRET")
    redirect_uri = args.redirect_uri or os.environ.get("TIKTOK_REDIRECT_URI")
    if not redirect_uri:
        sys.exit("Set --redirect-uri or TIKTOK_REDIRECT_URI (must match your app config).")

    params = {
        "client_key": client_key,
        "scope": SCOPES,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "state": "german_auto_mods",
    }
    url = AUTH_URL + "?" + "&".join(f"{k}={requests.utils.quote(str(v), safe='')}" for k, v in params.items())

    print("\n1) Open this URL, approve the app, and you'll be redirected to your redirect URI:\n")
    print(url + "\n")
    try:
        webbrowser.open(url)
    except Exception:
        pass
    print("2) Copy the value of the `code` query parameter from the URL you land on.")
    code = input("\nPaste the code here: ").strip()
    if not code:
        sys.exit("No code entered.")

    resp = requests.post(
        TOKEN_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "client_key": client_key,
            "client_secret": client_secret,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
        },
        timeout=30,
    )
    if resp.status_code != 200 or "access_token" not in resp.json():
        sys.exit(f"Authorization failed: {_tiktok_error(resp)}")

    tok = resp.json()
    _write_cache({
        "access_token": tok["access_token"],
        "access_expires_at": time.time() + int(tok.get("expires_in", 86400)),
        "refresh_token": tok["refresh_token"],
        "open_id": tok.get("open_id"),
    })
    print(f"\nSuccess. Tokens saved to {_cache_path()} (keep this file private).")
    print("You can now run the `post` command.")


# --- Caption + hashtags ------------------------------------------------------

def build_title(caption: str, hashtags: list[str]) -> str:
    """Combine caption + exactly 5 cleaned, de-duplicated hashtags."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in hashtags:
        tag = raw.strip().lstrip("#")
        tag = "".join(tag.split())  # TikTok hashtags cannot contain spaces
        if not tag:
            continue
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append("#" + tag)

    if len(cleaned) != REQUIRED_HASHTAGS:
        sys.exit(
            f"Need exactly {REQUIRED_HASHTAGS} unique hashtags, got {len(cleaned)}: {cleaned}"
        )

    title = f"{caption.strip()} {' '.join(cleaned)}".strip()
    if len(title) > MAX_TITLE_LEN:
        sys.exit(f"Caption + hashtags is {len(title)} chars; TikTok's limit is {MAX_TITLE_LEN}.")
    return title


def parse_hashtags(value: str) -> list[str]:
    """Accept '#a #b, #c' or 'a,b,c' etc."""
    return [t for t in value.replace(",", " ").split() if t.strip()]


# --- Chunk planning ----------------------------------------------------------

def plan_chunks(video_size: int) -> tuple[int, int, list[tuple[int, int]]]:
    """
    Return (chunk_size, total_chunk_count, ranges) following TikTok's rule:
    all chunks are chunk_size except the last, which absorbs the remainder.
    ranges are (start, end_inclusive).
    """
    if video_size <= CHUNK_SIZE:
        return video_size, 1, [(0, video_size - 1)]

    chunk_size = CHUNK_SIZE
    total = math.floor(video_size / chunk_size)
    ranges: list[tuple[int, int]] = []
    for i in range(total):
        start = i * chunk_size
        end = (start + chunk_size - 1) if i < total - 1 else (video_size - 1)
        ranges.append((start, end))
    return chunk_size, total, ranges


# --- Posting (subcommand: post) ---------------------------------------------

def query_creator_info(token: str) -> dict:
    resp = requests.post(CREATOR_INFO_URL, headers=_auth_headers(token), json={}, timeout=30)
    if resp.status_code != 200 or resp.json().get("error", {}).get("code") != "ok":
        sys.exit(f"creator_info query failed: {_tiktok_error(resp)}")
    return resp.json()["data"]


def init_upload(token: str, title: str, video_size: int, args: argparse.Namespace) -> dict:
    chunk_size, total_chunks, _ = plan_chunks(video_size)
    source_info = {
        "source": "FILE_UPLOAD",
        "video_size": video_size,
        "chunk_size": chunk_size,
        "total_chunk_count": total_chunks,
    }

    if args.draft:
        # Draft: lands in the creator's TikTok inbox to finish & post in-app.
        url = DRAFT_INIT_URL
        body = {"source_info": source_info}
    else:
        url = DIRECT_POST_INIT_URL
        body = {
            "post_info": {
                "title": title,
                "privacy_level": args.privacy,
                "disable_comment": args.disable_comment,
                "disable_duet": args.disable_duet,
                "disable_stitch": args.disable_stitch,
                "video_cover_timestamp_ms": args.cover_ms,
            },
            "source_info": source_info,
        }

    resp = requests.post(url, headers=_auth_headers(token), json=body, timeout=60)
    if resp.status_code != 200 or resp.json().get("error", {}).get("code") != "ok":
        sys.exit(f"Publish init failed: {_tiktok_error(resp)}")
    return resp.json()["data"]


def upload_video(upload_url: str, path: Path, video_size: int, content_type: str) -> None:
    _, _, ranges = plan_chunks(video_size)
    with path.open("rb") as fh:
        for idx, (start, end) in enumerate(ranges, 1):
            fh.seek(start)
            chunk = fh.read(end - start + 1)
            headers = {
                "Content-Type": content_type,
                "Content-Range": f"bytes {start}-{end}/{video_size}",
            }
            resp = requests.put(upload_url, headers=headers, data=chunk, timeout=300)
            if resp.status_code not in (200, 201, 206):
                sys.exit(f"Chunk {idx}/{len(ranges)} upload failed: HTTP {resp.status_code} {resp.text[:300]}")
            print(f"  uploaded chunk {idx}/{len(ranges)} ({end - start + 1:,} bytes)")


def poll_status(token: str, publish_id: str, timeout_s: int = 300) -> str:
    deadline = time.time() + timeout_s
    last = ""
    while time.time() < deadline:
        resp = requests.post(
            STATUS_URL, headers=_auth_headers(token), json={"publish_id": publish_id}, timeout=30
        )
        if resp.status_code == 200 and resp.json().get("error", {}).get("code") == "ok":
            status = resp.json()["data"].get("status", "UNKNOWN")
            if status != last:
                print(f"  status: {status}")
                last = status
            if status in ("PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"):
                return status
            if status in ("FAILED", "PUBLISH_FAILED"):
                reason = resp.json()["data"].get("fail_reason", "")
                sys.exit(f"TikTok reported failure: {status} {reason}")
        time.sleep(5)
    return last or "TIMED_OUT"


def cmd_post(args: argparse.Namespace) -> None:
    path = Path(args.video).expanduser()
    if not path.is_file():
        sys.exit(f"Video not found: {path}")

    title = build_title(args.caption, parse_hashtags(args.hashtags))
    video_size = path.stat().st_size
    content_type = mimetypes.guess_type(str(path))[0] or "video/mp4"

    token = get_access_token()

    info = query_creator_info(token)
    username = info.get("creator_username", "?")
    allowed = info.get("privacy_level_options", [])
    print(f"Account: @{username}")
    if not args.draft and allowed and args.privacy not in allowed:
        sys.exit(
            f"privacy_level '{args.privacy}' not allowed for this account.\n"
            f"Allowed: {allowed}\n"
            "Unaudited apps are usually limited to SELF_ONLY. Use --privacy SELF_ONLY "
            "or --draft, or get your app audited by TikTok for public direct posting."
        )

    print(f"Caption: {title}")
    print(f"Video:   {path.name} ({video_size:,} bytes, {content_type})")
    print("Draft to inbox" if args.draft else f"Direct post ({args.privacy})")

    data = init_upload(token, title, video_size, args)
    publish_id = data["publish_id"]
    upload_url = data.get("upload_url")
    print(f"publish_id: {publish_id}")

    if upload_url:  # FILE_UPLOAD returns a URL to PUT the bytes to
        upload_video(upload_url, path, video_size, content_type)

    final = poll_status(token, publish_id)
    if final == "PUBLISH_COMPLETE":
        print("\nDone — the video is posted.")
    elif final == "SEND_TO_USER_INBOX":
        print("\nDone — saved to your TikTok inbox/drafts. Open the TikTok app to finish and post it.")
    else:
        print(f"\nFinished with status: {final}. Check the TikTok app or run a status fetch.")


# --- CLI ---------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Upload a video to TikTok with a caption and 5 hashtags.")
    sub = p.add_subparsers(dest="command", required=True)

    a = sub.add_parser("auth", help="One-time OAuth login to create a refresh token.")
    a.add_argument("--redirect-uri", help="Redirect URI registered on your TikTok app.")
    a.set_defaults(func=cmd_auth)

    po = sub.add_parser("post", help="Upload and post a video.")
    po.add_argument("--video", required=True, help="Path to the video file (e.g. clip.mp4).")
    po.add_argument("--caption", required=True, help="Caption text (without hashtags).")
    po.add_argument("--hashtags", required=True,
                    help="Exactly 5 hashtags, e.g. \"#bmw #m3 #csl #carmods #londoncars\".")
    po.add_argument("--privacy", default="SELF_ONLY",
                    choices=["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY"],
                    help="Direct-post privacy. Default SELF_ONLY (required until your app is audited).")
    po.add_argument("--draft", action="store_true",
                    help="Send to the TikTok inbox as a draft instead of posting directly.")
    po.add_argument("--disable-comment", action="store_true", help="Turn off comments on the post.")
    po.add_argument("--disable-duet", action="store_true", help="Turn off Duet.")
    po.add_argument("--disable-stitch", action="store_true", help="Turn off Stitch.")
    po.add_argument("--cover-ms", type=int, default=1000,
                    help="Timestamp (ms) of the frame to use as the cover. Default 1000.")
    po.set_defaults(func=cmd_post)
    return p


def main() -> None:
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
