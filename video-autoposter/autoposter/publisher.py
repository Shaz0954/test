"""Send posts through Upload-Post without ever publishing one twice.

Every post has one entry in the job's posts.json, written *before* the upload:

  sending    the upload started and we never heard back. It may be live.
  scheduled  Upload-Post holds it and will publish it at `at`
  submitted  accepted for publishing now, result not known yet
  published  live, confirmed by Upload-Post
  failed     definitely not live. `post` tries it again.
  cancelled  taken out of the schedule. `post` schedules it afresh.

An upload that is retried reuses its idempotency key, which Upload-Post honours
for 24 hours. After that, or once its slot has passed, a `sending` entry is never
resent by the script; a person has to look and settle it with `mark`.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone

from upload_post import UploadPostClient, UploadPostError

from .common import Config, UserError

KEY_LIFETIME = timedelta(hours=23)
TRIES = 3
NOT_LIVE = ("failed", "cancelled")
COVER_MS = 2000  # use a frame with the hook on it as the cover


class StopPosting(UserError):
    """The account itself was refused, so every other post would fail too."""


def connect() -> UploadPostClient:
    key = os.environ.get("UPLOAD_POST_API_KEY")
    if not key:
        raise UserError("UPLOAD_POST_API_KEY is not set. Put it in .env (see README, step 2).")
    return UploadPostClient(key, upload_timeout=1800)


def now() -> datetime:
    return datetime.now(timezone.utc)


def connected_platforms(client, profile: str) -> set[str] | None:
    """Platforms linked to the profile, or None if the answer can't be read."""
    try:
        reply = client.list_users()
    except UploadPostError as e:
        if e.status_code in (401, 403):
            raise UserError("Upload-Post rejected the API key. Check UPLOAD_POST_API_KEY in .env.")
        raise UserError(f"Couldn't reach Upload-Post: {e}")
    profiles = reply.get("profiles") if isinstance(reply, dict) else None
    if not isinstance(profiles, list) or not all(isinstance(p, dict) and "username" in p for p in profiles):
        return None
    match = next((p for p in profiles if p["username"] == profile), None)
    if match is None:
        names = ", ".join(p["username"] for p in profiles) or "none yet"
        raise UserError(f'Upload-Post has no profile "{profile}" (it has: {names}). Fix posting.profile in config.toml.')
    accounts = match.get("social_accounts")
    return {k for k, v in accounts.items() if v} if isinstance(accounts, dict) else None


def next_slots(slots: list[str], taken: set[datetime], count: int, after: datetime) -> list[datetime]:
    """The next free slots in this computer's local time, returned as UTC."""
    out: list[datetime] = []
    day = after.astimezone().date()
    while len(out) < count:
        for slot in sorted(slots):
            local = datetime.combine(day, datetime.strptime(slot, "%H:%M").time())
            at = local.astimezone().astimezone(timezone.utc)
            if at > after + timedelta(minutes=10) and at not in taken and len(out) < count:
                out.append(at)
        day += timedelta(days=1)
    return out


def options(platform: str, title: str, caption: str, tags: list[str], cfg: Config, private: bool) -> dict:
    """The Upload-Post fields for one post on one platform."""
    if platform == "tiktok":
        return {
            "title": caption,
            "privacy_level": "SELF_ONLY" if private else "PUBLIC_TO_EVERYONE",
            "cover_timestamp": COVER_MS,
            "brand_organic_toggle": bool(cfg.posting.get("tiktok_promotes_own_brand")) and not private,
        }
    if platform == "instagram":
        if private:
            raise UserError("Instagram has no private posts, so it can't be tested privately.")
        return {"title": caption, "media_type": "REELS", "share_to_feed": True, "thumb_offset": str(COVER_MS)}
    return {
        "title": title,
        "youtube_description": caption,
        "tags": [t.lstrip("#") for t in tags],
        "privacyStatus": "private" if private else "public",
        "categoryId": str(cfg.posting.get("youtube_category", "2")),
        "selfDeclaredMadeForKids": False,
    }


def may_send(entry: dict | None) -> tuple[bool, str]:
    """Whether a post may be uploaded, and if not, why."""
    if entry is None or entry["state"] in NOT_LIVE:
        return True, ""
    if entry["state"] != "sending":
        return False, entry["state"]
    slot_open = not entry["at"] or datetime.fromisoformat(entry["at"]) > now() + timedelta(minutes=2)
    if slot_open and now() - datetime.fromisoformat(entry["key_made"]) < KEY_LIFETIME:
        return True, ""
    return False, "unclear: check the account, then use `mark`"


def send(client, entry: dict | None, save, *, name: str, video, profile: str, platform: str,
         at: datetime | None, fields: dict, sleep=time.sleep) -> dict:
    """Upload one post. `save` stores the entry; it is called before anything is sent."""
    # Once a try goes unanswered the post may be live, and a later refusal of the
    # same post doesn't prove otherwise. Only a clean refusal counts as failed.
    maybe_live = bool(entry) and entry["state"] == "sending"
    if not maybe_live:
        attempt = entry["attempt"] + 1 if entry else 1
        entry = {
            "state": "sending", "attempt": attempt, "key": f"{name}-{attempt}",
            "key_made": now().isoformat(), "at": at.isoformat() if at else None,
        }
    save(entry)
    extra = {"scheduled_date": datetime.fromisoformat(entry["at"]).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "timezone": "UTC"} if entry["at"] else {}
    for n in range(1, TRIES + 1):
        try:
            reply = client.upload_video(video, user=profile, platforms=[platform], async_upload=True,
                                        idempotency_key=entry["key"], **extra, **fields)
        except UploadPostError as e:
            entry["error"] = str(e)
            unanswered = e.status_code is None or e.status_code >= 500 or e.status_code in (408, 409)
            maybe_live |= unanswered
            if n < TRIES and (unanswered or e.status_code == 429):
                sleep(min(e.retry_after or 5 * 3 ** (n - 1), 120))
                continue
            if not maybe_live:
                entry["state"] = "failed"
            save(entry)
            if e.status_code == 401:
                raise StopPosting("Upload-Post rejected the API key, so posting stopped.")
            return entry
        entry.pop("error", None)
        reply = reply if isinstance(reply, dict) else {}
        if reply.get("success") is False:
            entry.update(state="sending" if maybe_live else "failed", error=str(reply.get("message") or reply.get("error") or reply))
        elif reply.get("job_id"):
            entry.update(state="scheduled", job_id=reply["job_id"])
        elif reply.get("request_id"):
            entry.update(state="submitted", request_id=reply["request_id"])
        else:
            entry["error"] = f"Upload-Post gave an answer this script doesn't know: {str(reply)[:300]}"
        save(entry)
        return entry
    raise AssertionError("unreachable")


def _result(reply: dict, platform: str) -> dict | None:
    """The platform's own result, from any of the shapes the API uses."""
    nested = reply.get("status")
    for box in (reply, nested if isinstance(nested, dict) else {}):
        results = box.get("results")
        if isinstance(results, dict) and isinstance(results.get(platform), dict):
            return results[platform]
        if isinstance(results, list):
            for r in results:
                if isinstance(r, dict) and r.get("platform") == platform:
                    return r
    return None


def refresh(client, entry: dict, platform: str) -> dict:
    """Update an entry from Upload-Post. Only an explicit success counts as published."""
    if entry["state"] not in ("scheduled", "submitted"):
        return entry
    if entry["state"] == "scheduled" and entry["at"] and now() < datetime.fromisoformat(entry["at"]):
        return entry
    try:
        reply = client.get_job_status(entry["job_id"]) if entry.get("job_id") else client.get_status(entry["request_id"])
    except UploadPostError as e:
        return {**entry, "error": f"status not available: {e}"}
    result = _result(reply, platform) if isinstance(reply, dict) else None
    entry = {k: v for k, v in entry.items() if k != "error"}
    if result and result.get("success") is True:
        return {**entry, "state": "published", "url": result.get("post_url") or result.get("url") or ""}
    if result and result.get("success") is False:
        why = result.get("error_message") or result.get("error") or result.get("message") or "no reason given"
        return {**entry, "state": "failed", "error": str(why)}
    return entry


def cancel(client, entry: dict) -> dict:
    try:
        client.cancel_scheduled(entry["job_id"])
    except UploadPostError as e:
        return {**entry, "error": f"could not cancel: {e}"}
    return {**entry, "state": "cancelled"}
