"""The no-double-post rules, against the real Upload-Post SDK and a fake server."""
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from upload_post import UploadPostClient

from autoposter import publisher as pub
from autoposter.common import UserError

from .helpers import config

FUTURE = datetime(2090, 6, 1, 17, 30, tzinfo=timezone.utc)


class Server:
    """Answers from a script: (status, json), or "drop" to accept then hang up."""

    def __init__(self):
        self.script, self.seen = [], []
        outer = self

        class H(BaseHTTPRequestHandler):
            def reply(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.seen.append((self.command, self.path, self.headers.get("Idempotency-Key"), body))
                step = outer.script.pop(0)
                if step == "drop":
                    self.connection.close()
                    return
                data = json.dumps(step[1]).encode()
                self.send_response(step[0])
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_DELETE = reply

            def log_message(self, *a):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.client = UploadPostClient("k", timeout=5, upload_timeout=5)
        self.client.BASE_URL = f"http://127.0.0.1:{self.http.server_port}/api"
        self.client.session.trust_env = False


@pytest.fixture
def server():
    s = Server()
    yield s
    s.http.shutdown()


@pytest.fixture
def go(server, tmp_path):
    clip = tmp_path / "v1.mp4"
    clip.write_bytes(b"VIDEO")
    saved = []

    def go(script, entry=None, platform="tiktok", at=FUTURE):
        server.script[:] = script
        saved.clear()
        fields = pub.options(platform, "My title", "My caption #a", ["#a", "#b"], config(), False)
        return pub.send(server.client, entry, lambda e: saved.append(dict(e)), name="job-v1-tiktok", video=clip,
                        profile="gam", platform=platform, at=at, fields=fields, sleep=lambda s: None)
    go.saved = saved
    return go


def test_scheduled_post_sends_the_right_fields(server, go):
    entry = go([(202, {"success": True, "job_id": "J1"})])
    assert (entry["state"], entry["job_id"]) == ("scheduled", "J1")
    assert go.saved[0]["state"] == "sending"  # written down before anything was sent
    method, path, key, body = server.seen[0]
    assert (method, path, key) == ("POST", "/api/upload", "job-v1-tiktok-1")
    for part in (b"My caption #a", b"PUBLIC_TO_EVERYONE", b"2090-06-01T17:30:00Z", b"VIDEO", b'"brand_organic_toggle"\r\n\r\ntrue'):
        assert part in body


def test_youtube_and_instagram_fields(server, go):
    go([(200, {"request_id": "R"})], platform="youtube", at=None)
    go([(200, {"request_id": "R"})], platform="instagram", at=None)
    yt, ig = server.seen[0][3], server.seen[1][3]
    assert b"My title" in yt and b"My caption #a" in yt and b"public" in yt and b"scheduled_date" not in yt
    assert b"REELS" in ig and b"My caption #a" in ig


def test_dropped_connection_retries_with_the_same_key(server, go):
    assert go(["drop", (503, {}), (202, {"job_id": "J"})])["state"] == "scheduled"
    assert {s[2] for s in server.seen} == {"job-v1-tiktok-1"} and len(server.seen) == 3


def test_no_answer_is_never_called_failed(server, go):
    entry = go(["drop"] * 3)
    assert entry["state"] == "sending"
    # The first upload may have landed, so a later refusal doesn't make it safe to resend.
    entry = go([(400, {"message": "date is in the past"})], entry)
    assert entry["state"] == "sending"
    assert {s[2] for s in server.seen} == {"job-v1-tiktok-1"}


def test_refusal_right_after_a_dropped_try_stays_unclear(go):
    assert go(["drop", (400, {"message": "no"})])["state"] == "sending"


def test_clean_refusal_fails_and_the_next_run_uses_a_new_key(server, go):
    entry = go([(403, {"message": "TikTok needs a paid plan"})])
    assert entry["state"] == "failed" and "paid plan" in entry["error"]
    assert go([(202, {"job_id": "J2"})], entry)["state"] == "scheduled"
    assert server.seen[1][2] == "job-v1-tiktok-2"


def test_bad_key_stops_everything(go):
    with pytest.raises(pub.StopPosting):
        go([(401, {"message": "bad key"})])
    assert go.saved[-1]["state"] == "failed"


def test_unknown_answer_is_unclear(go):
    assert go([(200, {"hello": 1})])["state"] == "sending"


def test_what_may_be_sent():
    fresh = {"state": "sending", "key_made": pub.now().isoformat(), "at": None}
    assert pub.may_send(None)[0] and pub.may_send({"state": "failed"})[0] and pub.may_send(fresh)[0]
    assert not pub.may_send({**fresh, "key_made": (pub.now() - timedelta(hours=30)).isoformat()})[0]
    assert not pub.may_send({**fresh, "at": pub.now().isoformat()})[0]
    for state in ("scheduled", "submitted", "published"):
        assert not pub.may_send({"state": state})[0]


@pytest.mark.parametrize("reply, state", [
    ({"status": "completed", "results": [{"platform": "tiktok", "success": True, "post_url": "u"}]}, "published"),
    ({"status": {"completed": 1, "results": [{"platform": "tiktok", "success": True}]}}, "published"),
    ({"results": {"tiktok": {"success": False, "error": "too long"}}}, "failed"),
    ({"status": "completed", "results": [{"platform": "youtube", "success": True}]}, "submitted"),
    ({"status": "completed"}, "submitted"),
])
def test_only_an_explicit_success_is_published(server, reply, state):
    server.script[:] = [(200, reply)]
    assert pub.refresh(server.client, {"state": "submitted", "request_id": "R", "at": None}, "tiktok")["state"] == state


def test_connected_accounts(server):
    reply = {"profiles": [{"username": "gam", "social_accounts": {"tiktok": {"name": "x"}, "youtube": "", "instagram": None}}]}
    server.script[:] = [(200, reply), (200, reply), (200, {"odd": 1}), (401, {})]
    assert pub.connected_platforms(server.client, "gam") == {"tiktok"}
    with pytest.raises(UserError, match="no profile"):
        pub.connected_platforms(server.client, "other")
    assert pub.connected_platforms(server.client, "gam") is None
    with pytest.raises(UserError, match="API key"):
        pub.connected_platforms(server.client, "gam")


def test_slots_skip_taken_and_past_times():
    start = datetime(2027, 3, 1, 12, 0, tzinfo=timezone.utc)
    first = pub.next_slots(["18:30", "09:00"], set(), 5, start)
    assert len(set(first)) == 5 and first == sorted(first) and first[0] > start
    assert not set(pub.next_slots(["18:30", "09:00"], set(first), 5, start)) & set(first)
