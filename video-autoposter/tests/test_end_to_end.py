"""A real video through real ffmpeg and the command line, with a stand-in for Upload-Post."""
import json
import subprocess

import pytest
from upload_post import UploadPostError

from autoposter import cli, publisher, video

from .helpers import config, good_copy


class FakeUploadPost:
    def __init__(self):
        self.live, self.fail_on = [], set()

    def list_users(self):
        return {"profiles": [{"username": config().posting["profile"],
                              "social_accounts": {p: {"id": 1} for p in ("tiktok", "instagram", "youtube")}}]}

    def upload_video(self, path, platforms, idempotency_key, **kw):
        if idempotency_key in self.fail_on:
            raise UploadPostError("no", status_code=400)
        self.live.append((path.name, platforms[0], idempotency_key, kw))
        return {"success": True, "job_id": idempotency_key}

    def cancel_scheduled(self, job_id):
        self.live = [x for x in self.live if x[2] != job_id]


def test_whole_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "JOBS", tmp_path / "jobs")
    monkeypatch.setattr(video, "PRESET", "ultrafast")
    fake = FakeUploadPost()
    monkeypatch.setattr(publisher, "connect", lambda: fake)
    clip = tmp_path / "My Reel.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=5.5", "-f", "lavfi",
                    "-i", "sine=d=5.5", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", clip], check=True)
    copy = tmp_path / "copy.json"
    copy.write_text(json.dumps(good_copy()))

    assert cli.main(["make", str(clip), "--copy", str(copy)]) == 0
    job = next((tmp_path / "jobs").glob("my-reel-*"))
    assert len({video.file_hash(job / f"v{n}.mp4") for n in range(1, 6)}) == 5
    assert (job / "preview.jpg").exists() and "#CarMods" in (job / "review.md").read_text()

    # Dry run sends nothing; saying no sends nothing.
    assert cli.main(["post", job.name, "--dry-run"]) == 0
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert cli.main(["post", job.name]) == 1
    assert fake.live == []

    # One refusal doesn't stop the other 14, and running again sends only that one.
    fake.fail_on = {f"{job.name}-v3-tiktok-1"}
    assert cli.main(["post", job.name, "--yes"]) == 1
    assert len(fake.live) == 14
    assert cli.main(["post", job.name, "--yes"]) == 0
    assert cli.main(["post", job.name, "--yes"]) == 0
    assert len(fake.live) == 15 and len({x[:2] for x in fake.live}) == 15
    texts = [kw.get("youtube_description") or kw["title"] for *_, kw in fake.live]
    assert len(set(texts)) == 15 and all(t.count("#") == 5 for t in texts)
    days = {name: kw["scheduled_date"] for name, platform, _, kw in fake.live if platform == "youtube"}
    assert len(set(days.values())) == 5

    # The same video under a new name is recognised.
    renamed = tmp_path / "other.mp4"
    clip.rename(renamed)
    assert cli.main(["make", str(renamed), "--copy", str(copy)]) == 1
    assert "already been posted" in capsys.readouterr().err

    assert cli.main(["cancel", job.name]) == 0 and fake.live == []

    # Files that no longer match what was checked are refused.
    (job / "v2.mp4").write_bytes(b"broken")
    assert cli.main(["post", job.name, "--yes"]) == 1 and fake.live == []


@pytest.mark.parametrize("seconds, word", [(3, "so the hook"), (181, "Shorts")])
def test_wrong_length_is_refused(seconds, word):
    info = video.Info(1080, 1920, seconds, True, False, "h264", "aac", "yuv420p")
    with pytest.raises(video.UserError, match=word):
        video.check_source(info, config())


def test_a_render_without_its_hook_is_caught(tmp_path):
    clip = tmp_path / "plain.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30:d=5.5", "-f", "lavfi", "-i",
                    "sine=d=5.5", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", clip], check=True)
    height, settled = video._overlay(video.hook_image("Hello there", video.find_font(config())), 0.1, tmp_path / "o.mov")
    with pytest.raises(video.UserError, match="not showing"):
        video.verify(clip, video.probe(clip), settled, 300, 0.25, 4)
