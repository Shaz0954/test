# TikTok auto-uploader

Uploads a video to TikTok with a caption and exactly 5 hashtags, using TikTok's
**official Content Posting API**. It does not drive the tiktok.com website — that
would break TikTok's terms and get the account flagged.

## 1. Install

```bash
pip install requests
```

## 2. One-time: create a TikTok app

1. Go to https://developers.tiktok.com, register, and **create an app**.
2. Add the **Content Posting API** product to the app.
3. Add the scopes: `user.info.basic`, `video.publish`, `video.upload`.
4. Add a **redirect URI** (e.g. `https://germanautomods.co.uk/tiktok/callback`).
   It only needs to be a URL you control enough to read the `code` from; you can
   paste the code back manually.
5. Copy the **client key** and **client secret** into a `.env` file
   (see `.env.example`).

## 3. One-time: log in

```bash
set -a; source .env; set +a
python tiktok_upload.py auth
```

It prints an authorization URL. Approve the app, then copy the `code` parameter
from the URL you get redirected to and paste it in. Tokens are saved to
`.tiktok_tokens.json` (kept private, chmod 600). The refresh token lasts ~1 year,
so you normally only do this once.

## 4. Post a video

```bash
python tiktok_upload.py post \
  --video workshop_clip.mp4 \
  --caption "G80 M3 getting the CSL yellow DRL treatment" \
  --hashtags "#bmw #m3 #csl #carmods #londoncars"
```

- **Exactly 5 hashtags** are required (duplicates are removed, `#` optional, no spaces inside a tag).
- The caption and hashtags are combined into TikTok's title field (2200-char limit).
- Add `--draft` to send it to your TikTok **inbox/drafts** instead of posting directly —
  you then finish and post it from the TikTok app.

### Useful flags

| Flag | Meaning |
|---|---|
| `--privacy` | `SELF_ONLY` (default), `PUBLIC_TO_EVERYONE`, `FOLLOWER_OF_CREATOR`, `MUTUAL_FOLLOW_FRIENDS` |
| `--draft` | Save to inbox as a draft instead of direct posting |
| `--disable-comment` / `--disable-duet` / `--disable-stitch` | Turn those off |
| `--cover-ms` | Which frame (ms) to use as the cover (default 1000) |

## Important limits (read this)

- **Until TikTok audits your app**, direct posts are forced to `SELF_ONLY`
  (only you can see them). To post **public** automatically you must submit the
  app for audit in the developer portal. Until then, use `--draft` and post from
  the app, or `--privacy SELF_ONLY` and flip to public manually.
- The account you log in with must be the account that posts. For a business
  account, log in as that account during `auth`.
- Video must meet TikTok's spec (MP4/MOV/WEBM, portrait works best). Large files
  are uploaded in chunks automatically.
- `.env` and `.tiktok_tokens.json` hold secrets — **do not commit them.**
  Add them to `.gitignore`.

## What this does not do

- It won't bypass the audit requirement, scrape, or run multiple accounts.
- It posts one video per run; wrap it in your own loop/scheduler (cron) if you
  want a queue.
