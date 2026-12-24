# Video autoposter

You edit one video. This turns it into 5 versions, each with a different hook on
the first few seconds, and posts all 5 to TikTok, Instagram Reels and YouTube
Shorts: 15 posts, each with its own caption and 5 hashtags.

## Set up (once)

1. **Install.** You need Python 3.11+ and ffmpeg (`brew install ffmpeg` on a Mac).

   ```bash
   cd video-autoposter
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   ```

2. **Upload-Post** does the posting. Make an account at upload-post.com, create a
   profile called `german-auto-mods` (or change `posting.profile` in
   `config.toml`), connect TikTok, Instagram and YouTube to it, and put the API
   key in `.env`. TikTok needs one of their paid plans.

3. **Claude** writes the hooks and captions.

   ```bash
   ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
   ```

   To go without, write the copy yourself (or have Claude Code write it) and pass
   it with `--copy copy.json`. It goes through the same checks.

4. **Test it.** `python -m autoposter check` lists anything still missing.

## Each video

```bash
python -m autoposter make ~/Desktop/reel.mp4 --brief "BMW M3 wheel, full alcantara, carbon fibre, original buttons kept"
```

The brief is the only source of facts for the captions, so put in what you want said.
Look at `preview.jpg` and `review.md` in the new `jobs/` folder. To change words,
edit `copy.json` there and run `make` again; only changed hooks are re-rendered.

```bash
python -m autoposter post reel --test      # v1, private, TikTok + YouTube only
python -m autoposter post reel             # shows the plan, asks, schedules all 15
python -m autoposter status reel           # live links, waiting, failed
```

`run` does `make` and `post` in one go, and `run --yes` doesn't ask first.
`cancel reel` pulls everything still scheduled.

By default one version goes out per day at 18:30, on all three platforms. Change
`slots` in `config.toml`, or use `post --now`. Scheduled posts are held by
Upload-Post, so your computer can be off.

## What stops things going wrong

- **Copy:** nothing renders unless there are 5 different hooks, 15 different
  captions, 5 valid hashtags on every post, and everything is within platform limits.
- **Video:** each render is opened again to check its size, format and length, that
  the hook is really on screen, and that it goes away.
- **Double posts:** each post is recorded before it is sent. If a run stops halfway,
  run the same command again and it sends only what is missing. The same video is
  recognised even if you rename the file.
- **Unclear posts:** if an upload never gets an answer and can't safely be repeated, it
  shows as `unclear`. Look at the account, then run
  `python -m autoposter mark reel v3:tiktok live` (or `not-live`).

`jobs/` holds the record of what has been posted. Don't delete it.

## Tests

`pip install pytest && python -m pytest`
