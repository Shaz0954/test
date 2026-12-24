"""Command line: check, make, post, run, status, cancel, mark."""
from __future__ import annotations

import argparse
import contextlib
import re
import sys
from datetime import datetime
from pathlib import Path

from . import copywriter, publisher, video
from .common import PLATFORMS, ROOT, VERSIONS, Config, UserError, load_config, load_env, read_json, write_json

JOBS = ROOT / "jobs"


@contextlib.contextmanager
def lock():
    """One run at a time, so two terminals can't post the same thing."""
    JOBS.mkdir(exist_ok=True)
    with (JOBS / ".lock").open("w") as f:
        try:
            import fcntl
        except ImportError:  # Windows
            yield
            return
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise UserError("Another autoposter command is still running. Wait for it to finish.")
        yield


def find_job(name: str) -> Path:
    matches = [d for d in JOBS.glob("*/") if d.name == name or d.name.startswith(name)]
    exact = [d for d in matches if d.name == name]
    if len(exact or matches) != 1:
        have = "\n  ".join(sorted(d.name for d in JOBS.glob("*/"))) or "none yet"
        raise UserError(f'"{name}" doesn\'t match exactly one job. Jobs:\n  {have}')
    return (exact or matches)[0]


def when(entry: dict) -> str:
    return datetime.fromisoformat(entry["at"]).astimezone().strftime("%a %d %b %H:%M") if entry.get("at") else "now"


def read_copy(path: Path) -> dict:
    copy = read_json(path)
    if fault := copywriter.malformed(copy):
        raise UserError(f"{path}: {fault}")
    return copywriter.tidy(copy)


# make -----------------------------------------------------------------------

def make(cfg: Config, source: Path, brief: str, copy_file: Path | None, rewrite: bool) -> Path:
    info = video.probe(source)
    for w in video.check_source(info, cfg):
        print(f"Note: {w}")
    video.find_font(cfg)

    # Named after the content, so renaming a file can't get it posted twice.
    digest = video.file_hash(source)[:10]
    job = next(iter(JOBS.glob(f"*-{digest}/")), None)
    if job is None:
        slug = re.sub(r"[^a-z0-9]+", "-", source.stem.lower()).strip("-")[:40] or "video"
        job = JOBS / f"{slug}-{digest}"
        job.mkdir(parents=True)
    posts = read_json(job / "posts.json", {})
    if any(not k.endswith(":test") and e["state"] not in publisher.NOT_LIVE for k, e in posts.items()):
        raise UserError(f"This video has already been posted or scheduled (job {job.name}). See: status {job.name}")

    copy_path, prefix = job / "copy.json", cfg.brand.get("caption_prefix", "")
    used = [v["hook"] for other in JOBS.glob("*/copy.json") if other.parent != job
            for v in read_json(other)["versions"]][-60:]
    if copy_file:
        copy = read_copy(copy_file)
    elif copy_path.exists() and not rewrite:
        copy = read_copy(copy_path)
        print("Using the copy already in this job (add --rewrite for new copy).")
    else:
        if not brief:
            raise UserError('Say what the video shows, e.g. --brief "BMW M3 wheel, full alcantara, carbon fibre"')
        print("Claude is writing 5 hooks and 15 captions...")
        copy = copywriter.write_copy(cfg, brief, video.sample_frames(source, info), used)
    if issues := copywriter.problems(copy, prefix, used):
        raise UserError("The copy needs fixing:\n  " + "\n  ".join(issues))
    write_json(copy_path, copy)

    rendered = read_json(job / "rendered.json", {})
    look = [cfg.hook[k] for k in sorted(cfg.hook)]
    for n, v in enumerate(copy["versions"], 1):
        out = job / f"v{n}.mp4"
        done = rendered.get(str(n))
        if done and done["hook"] == v["hook"] and done["look"] == look and out.exists() \
                and video.file_hash(out) == done["sha256"]:
            continue
        print(f'Rendering v{n}: "{v["hook"]}"')
        video.render(source, info, v["hook"], out, cfg)
        rendered[str(n)] = {"hook": v["hook"], "look": look, "sha256": video.file_hash(out)}
        write_json(job / "rendered.json", rendered)
    video.contact_sheet([job / f"v{n}.mp4" for n in range(1, VERSIONS + 1)],
                        cfg.hook["start"] + cfg.hook["duration"] / 2, job / "preview.jpg")
    write_review(job, copy, prefix)
    print(f"\nReady: {job}\n  preview.jpg  the 5 hooks side by side\n  review.md    every caption and hashtag")
    return job


def write_review(job: Path, copy: dict, prefix: str) -> None:
    lines = [f"# {job.name}", "", "To change anything, edit copy.json and run `make` again.", ""]
    for n, v in enumerate(copy["versions"], 1):
        lines += [f"## v{n}: {v['hook']}", ""]
        for p in PLATFORMS:
            lines += [f"**{p}**" + (f" (title: {v[p]['title']})" if p == "youtube" else ""), "",
                      copywriter.full_caption(copy, n, p, prefix), ""]
    (job / "review.md").write_text("\n".join(lines), encoding="utf-8")


# post -----------------------------------------------------------------------

def load_ready(cfg: Config, job: Path) -> dict:
    """Refuse to post unless the files on disk are exactly what was checked."""
    if not (job / "copy.json").exists():
        raise UserError("This job isn't finished. Run `make` on the video again.")
    copy, rendered = read_copy(job / "copy.json"), read_json(job / "rendered.json", {})
    if issues := copywriter.problems(copy, cfg.brand.get("caption_prefix", "")):
        raise UserError("copy.json needs fixing:\n  " + "\n  ".join(issues))
    for n, v in enumerate(copy["versions"], 1):
        done, out = rendered.get(str(n)), job / f"v{n}.mp4"
        if not done or done["hook"] != v["hook"] or not out.exists() or video.file_hash(out) != done["sha256"]:
            raise UserError(f"v{n}.mp4 is missing or doesn't match copy.json. Run `make` on the video again.")
    return copy


def post(cfg: Config, job: Path, *, immediately: bool, test: bool, dry_run: bool, yes: bool, client=None) -> bool:
    copy = load_ready(cfg, job)
    posts = read_json(job / "posts.json", {})
    platforms = [p for p in cfg.platforms if not (test and p == "instagram")]
    todo, blocked = [], 0
    for n in ([1] if test else range(1, VERSIONS + 1)):
        for p in platforms:
            key = f"v{n}:{p}" + (":test" if test else "")
            ok, why = publisher.may_send(posts.get(key))
            if ok:
                todo.append((n, p, key))
            else:
                print(f"  skip v{n} {p}: {why}")
                blocked += why.startswith("unclear")
    if not todo:
        print("Nothing left to post.")
        return not blocked

    # One slot per version, clear of everything any other job has scheduled.
    times: dict[int, datetime | None] = {}
    if not (immediately or test):
        taken = {datetime.fromisoformat(e["at"]) for f in JOBS.glob("*/posts.json")
                 for e in read_json(f, {}).values() if e.get("at") and e["state"] in ("scheduled", "sending", "published")}
        versions = sorted({n for n, _, _ in todo})
        times = dict(zip(versions, publisher.next_slots(cfg.posting["slots"], taken, len(versions), publisher.now())))

    print(f"\n{'PRIVATE TEST' if test else 'PUBLIC'}: {len(todo)} posts from {job.name}, profile {cfg.posting['profile']}")
    for n, p, key in todo:
        old = posts.get(key)
        at = when(old) if old and old["state"] == "sending" else when({"at": times[n].isoformat()} if times.get(n) else {})
        print(f'  v{n}  {p:<10} {at:<17} "{copy["versions"][n - 1]["hook"]}"')
    if dry_run:
        print("Dry run: nothing was sent.")
        return True

    client = client or publisher.connect()
    linked = publisher.connected_platforms(client, cfg.posting["profile"])
    if linked is None:
        print("Note: couldn't confirm which accounts are connected; carrying on.")
    elif missing := {p for _, p, _ in todo} - linked:
        raise UserError(f"Not connected in Upload-Post: {', '.join(sorted(missing))}. Nothing was sent.")
    if not yes and input("\nSend these? Type yes: ").strip().lower() != "yes":
        print("Nothing was sent.")
        return False

    clean = True
    for n, p, key in todo:
        def save(entry, key=key):
            posts[key] = entry
            write_json(job / "posts.json", posts)
        words = copy["versions"][n - 1][p]
        fields = publisher.options(p, words.get("title", ""),
                                   copywriter.full_caption(copy, n, p, cfg.brand.get("caption_prefix", "")),
                                   words["hashtags"], cfg, test)
        entry = publisher.send(client, posts.get(key), save, name=f"{job.name}-{key.replace(':', '-')}",
                               video=job / f"v{n}.mp4", profile=cfg.posting["profile"], platform=p,
                               at=times.get(n), fields=fields)
        good = entry["state"] in ("scheduled", "submitted")
        clean &= good
        print(f"  {'ok  ' if good else 'FAIL'} v{n} {p}: {entry['state']} {'' if good else entry.get('error', '')}")
    if not clean:
        print("\nSome posts didn't go through. Run the same command again: it only sends what's missing.")
    return clean and not blocked


def status(job: Path, client=None) -> bool:
    posts = read_json(job / "posts.json", {})
    print(f"\n{job.name}")
    if not posts:
        print("  nothing posted yet")
        return True
    for key, entry in sorted(posts.items()):
        if entry["state"] in ("scheduled", "submitted"):
            client = client or publisher.connect()
            entry = posts[key] = publisher.refresh(client, entry, key.split(":")[1])
            write_json(job / "posts.json", posts)
        shown = "unclear" if entry["state"] == "sending" else entry["state"]
        print(f"  {key:<20} {shown:<10} {when(entry):<17} {entry.get('url') or entry.get('error', '')}")
    return not any(e["state"] in ("failed", "sending") for e in posts.values())


def cancel(job: Path, client=None) -> bool:
    posts = read_json(job / "posts.json", {})
    waiting = [k for k, e in posts.items() if e["state"] == "scheduled"
               and e["at"] and datetime.fromisoformat(e["at"]) > publisher.now()]
    for key in waiting:
        client = client or publisher.connect()
        posts[key] = publisher.cancel(client, posts[key])
        write_json(job / "posts.json", posts)
        print(f"  {key}: {posts[key]['state']} {posts[key].get('error', '')}")
    if not waiting:
        print("No scheduled posts to cancel.")
    return all(posts[k]["state"] == "cancelled" for k in waiting)


def mark(job: Path, key: str, outcome: str) -> bool:
    posts = read_json(job / "posts.json", {})
    if key not in posts:
        raise UserError(f"No such post. This job has: {', '.join(sorted(posts)) or 'none'}")
    if posts[key]["state"] in ("published", *publisher.NOT_LIVE):
        raise UserError(f"{key} is already settled: {posts[key]['state']}.")
    posts[key]["state"] = {"live": "published", "not-live": "failed"}[outcome]
    write_json(job / "posts.json", posts)
    print(f"{key} is now {posts[key]['state']}.")
    return True


def check(cfg: Config) -> bool:
    """Test every part of the set-up and report all the problems at once."""
    import os

    def claude():
        import anthropic
        try:
            anthropic.Anthropic().models.retrieve(copywriter.MODEL)
        except (anthropic.AnthropicError, TypeError) as e:
            raise UserError(f"{e} (only needed if Claude writes the copy; --copy works without it)")

    def accounts():
        linked = publisher.connected_platforms(publisher.connect(), cfg.posting["profile"])
        if linked is None:
            raise UserError("Connected, but couldn't read which accounts are linked.")
        if missing := set(cfg.platforms) - linked:
            raise UserError(f"Not connected in Upload-Post: {', '.join(sorted(missing))}")

    good = True
    for name, test in (("ffmpeg", video.check_tools), ("hook font", lambda: video.find_font(cfg)),
                       ("Claude", claude), ("Upload-Post accounts", accounts)):
        try:
            test()
            print(f"  ok    {name}")
        except UserError as e:
            good = False
            print(f"  FIX   {name}: {e}")
    return good


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="autoposter", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="test your set-up")
    for name, text in (("make", "write the copy and render 5 versions"), ("run", "make, then post")):
        p = sub.add_parser(name, help=text)
        p.add_argument("video", type=Path)
        p.add_argument("--brief", default="", help="what the video shows; only facts you want used")
        p.add_argument("--copy", type=Path, help="use this copy.json instead of asking Claude")
        p.add_argument("--rewrite", action="store_true", help="throw away the job's copy and write new")
        if name == "run":
            p.add_argument("--yes", action="store_true", help="don't ask before posting publicly")
    p = sub.add_parser("post", help="schedule a job's 15 posts")
    p.add_argument("job")
    p.add_argument("--now", action="store_true", help="publish straight away instead of using slots")
    p.add_argument("--test", action="store_true", help="v1 only, private, TikTok and YouTube")
    p.add_argument("--dry-run", action="store_true", help="show the plan, send nothing")
    p.add_argument("--yes", action="store_true", help="don't ask first")
    p = sub.add_parser("status", help="what is live, waiting or failed")
    p.add_argument("job", nargs="?")
    p = sub.add_parser("cancel", help="cancel a job's scheduled posts")
    p.add_argument("job")
    p = sub.add_parser("mark", help="settle an unclear post after looking at the account")
    p.add_argument("job")
    p.add_argument("post", help="for example v3:tiktok")
    p.add_argument("outcome", choices=["live", "not-live"])
    a = ap.parse_args(argv)

    try:
        load_env()
        cfg = load_config()
        with lock():
            if a.cmd == "check":
                good = check(cfg)
            elif a.cmd in ("make", "run"):
                job = make(cfg, a.video.expanduser(), a.brief.strip(), a.copy, a.rewrite)
                good = True
                if a.cmd == "run":
                    good = post(cfg, job, immediately=False, test=False, dry_run=False, yes=a.yes)
                else:
                    print(f"\nNext: python -m autoposter post {job.name}")
            elif a.cmd == "post":
                good = post(cfg, find_job(a.job), immediately=a.now, test=a.test, dry_run=a.dry_run, yes=a.yes)
            elif a.cmd == "status":
                jobs = [find_job(a.job)] if a.job else sorted(JOBS.glob("*/"))
                good = all([status(j) for j in jobs])
            elif a.cmd == "cancel":
                good = cancel(find_job(a.job))
            else:
                good = mark(find_job(a.job), a.post, a.outcome)
        return 0 if good else 1
    except UserError as e:
        print(f"\nStopped: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to carry on.", file=sys.stderr)
        return 130
