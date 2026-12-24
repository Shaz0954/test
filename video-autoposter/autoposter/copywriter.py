"""Hooks, captions and hashtags: written by Claude, checked by code.

Nothing is rendered or posted until `problems()` returns an empty list, whether
the copy came from Claude or was edited by hand.
"""
from __future__ import annotations

import base64
import json
import re
from difflib import SequenceMatcher
from itertools import combinations

from .common import PLATFORMS, VERSIONS, Config, UserError

MODEL = "claude-opus-5-6"
ATTEMPTS = 3
HASHTAGS = 5
HOOK_MAX_CHARS = 45
HOOK_MAX_WORDS = 9
# What the hook font can draw. Emoji would come out as empty boxes.
HOOK_CHARS = re.compile(r"[A-Za-z0-9 £$%&'\"!?.,:;+\-/()#]+")
CAPTION_MAX = 2200  # TikTok and Instagram; YouTube allows more
YOUTUBE_TITLE_MAX = 100
TOO_SIMILAR = 0.75

_POST = {
    "type": "object",
    "properties": {
        "caption": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["caption", "hashtags"],
    "additionalProperties": False,
}
SCHEMA = {
    "type": "object",
    "properties": {
        "versions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "hook": {"type": "string"},
                    "tiktok": _POST,
                    "instagram": _POST,
                    "youtube": {
                        **_POST,
                        "properties": {"title": {"type": "string"}, **_POST["properties"]},
                        "required": ["title", "caption", "hashtags"],
                    },
                },
                "required": ["hook", *PLATFORMS],
                "additionalProperties": False,
            },
        }
    },
    "required": ["versions"],
    "additionalProperties": False,
}

SYSTEM = f"""You write short-form video copy for {{name}}. {{about}}
Voice: {{voice}}

You get a brief and a few frames from one finished vertical video. Write {VERSIONS} versions of the copy for that same video. Each version is posted separately to TikTok, Instagram Reels and YouTube Shorts.

Hook: the text burned onto the first few seconds.
- At most {HOOK_MAX_WORDS} words and {HOOK_MAX_CHARS} characters. Plain letters, numbers and basic punctuation, no emoji.
- Give each version a genuinely different angle (for example curiosity, a bold claim, a question, calling out the owner of that car, a before/after), not five rewordings of one line.
- It must be something the video actually pays off.

Captions: every caption is different, across versions and across platforms.
- TikTok: one or two punchy conversational lines that invite a comment.
- Instagram: two to four short lines with a little more detail, ending with the call to action "{{call_to_action}}".
- YouTube: a searchable title naming the car and product (at most {YOUTUBE_TITLE_MAX - 10} characters, no hashtags, no < or >), and a one or two sentence description.
- Do not put hashtags in the caption or title; they go in the hashtags list.

Hashtags: exactly {HASHTAGS} per post, each starting with #, mixing broad and specific, relevant to what is shown. No two posts share the same set of {HASHTAGS}.

Only state what the brief says or the frames plainly show. Never claim anything about road legality, warranty, price, discounts, delivery, stock, fitment or where parts come from unless the brief says so."""


def tidy(copy: dict) -> dict:
    """Fix harmless formatting so it is not worth a rejection."""
    swaps = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-"})
    for v in copy.get("versions", []):
        v["hook"] = " ".join(v["hook"].translate(swaps).replace("…", "...").split())
        for p in PLATFORMS:
            v[p]["caption"] = v[p]["caption"].strip()
            v[p]["hashtags"] = ["#" + t.strip().lstrip("#") for t in v[p]["hashtags"]]
        v["youtube"]["title"] = " ".join(v["youtube"]["title"].split())
    return copy


def full_caption(copy: dict, version: int, platform: str, prefix: str = "") -> str:
    """The exact text that is posted (the description, on YouTube)."""
    post = copy["versions"][version - 1][platform]
    return "\n\n".join(x for x in (prefix.strip(), post["caption"], " ".join(post["hashtags"])) if x)


def _similar(a: str, b: str) -> bool:
    return SequenceMatcher(None, a.lower(), b.lower(), autojunk=False).ratio() > TOO_SIMILAR


def malformed(copy) -> str | None:
    """Why the copy can't even be read, or None."""
    try:
        versions = copy["versions"]
        for v in versions:
            texts = [v["hook"], v["youtube"]["title"]]
            for p in PLATFORMS:
                if not isinstance(v[p]["hashtags"], list):
                    raise TypeError
                texts += [v[p]["caption"], *v[p]["hashtags"]]
            if not all(isinstance(t, str) for t in texts):
                raise TypeError
    except (KeyError, TypeError):
        return "The copy is missing a field, or a field has the wrong type."
    if len(versions) != VERSIONS:
        return f"There must be exactly {VERSIONS} versions, not {len(versions)}."
    return None


def problems(copy, prefix: str = "", used_hooks: list[str] = ()) -> list[str]:
    """Everything wrong with the copy, in words Claude or a person can act on."""
    if fault := malformed(copy):
        return [fault]
    versions, out = copy["versions"], []
    for n, v in enumerate(versions, 1):
        hook = v["hook"]
        if not hook.strip():
            out.append(f"Version {n}: the hook is empty.")
        elif not HOOK_CHARS.fullmatch(hook):
            out.append(f"Version {n}: the hook has a character that can't be drawn (emoji or symbol): {hook!r}")
        if len(hook) > HOOK_MAX_CHARS or len(hook.split()) > HOOK_MAX_WORDS:
            out.append(f"Version {n}: the hook is over {HOOK_MAX_WORDS} words or {HOOK_MAX_CHARS} characters: {hook!r}")
        if any(_similar(hook, old) for old in used_hooks):
            out.append(f"Version {n}: the hook is too close to one used on an earlier video: {hook!r}")
        title = v["youtube"]["title"]
        if not title.strip() or len(title) > YOUTUBE_TITLE_MAX or re.search(r"[<>#]", title):
            out.append(f"Version {n}: the YouTube title must be 1-{YOUTUBE_TITLE_MAX} characters without <, > or #.")
        for p in PLATFORMS:
            where, post = f"Version {n} {p}", v[p]
            tags = post["hashtags"]
            if not post["caption"].strip():
                out.append(f"{where}: the caption is empty.")
            if "#" in post["caption"]:
                out.append(f"{where}: hashtags belong in the hashtags list, not the caption.")
            if p == "youtube" and re.search(r"[<>]", post["caption"]):
                out.append(f"{where}: YouTube descriptions can't contain < or >.")
            if len(tags) != HASHTAGS or len({t.lower() for t in tags}) != HASHTAGS:
                out.append(f"{where}: needs exactly {HASHTAGS} different hashtags.")
            for t in tags:
                if not re.fullmatch(r"#(?=\w*[^\W\d_])\w{2,50}", t):
                    out.append(f"{where}: {t!r} is not a valid hashtag.")
            if len(full_caption(copy, n, p, prefix)) > CAPTION_MAX:
                out.append(f"{where}: the caption is over {CAPTION_MAX} characters.")

    for (i, a), (j, b) in combinations(enumerate(versions, 1), 2):
        if _similar(a["hook"], b["hook"]):
            out.append(f"Hooks {i} and {j} are too similar.")
        if _similar(a["youtube"]["title"], b["youtube"]["title"]):
            out.append(f"YouTube titles {i} and {j} are too similar.")
    posts = [(f"version {n} {p}", v[p]) for n, v in enumerate(versions, 1) for p in PLATFORMS]
    for (wa, a), (wb, b) in combinations(posts, 2):
        if _similar(a["caption"], b["caption"]):
            out.append(f"The captions of {wa} and {wb} are too similar.")
        if {t.lower() for t in a["hashtags"]} == {t.lower() for t in b["hashtags"]}:
            out.append(f"{wa} and {wb} use the same {HASHTAGS} hashtags.")
    return out


def write_copy(cfg: Config, brief: str, frames: list[bytes], used_hooks: list[str], client=None) -> dict:
    """Ask Claude for the copy, sending any problems back until it passes."""
    import anthropic

    system = SYSTEM.format(**{k: cfg.brand.get(k, "") for k in ("name", "about", "voice", "call_to_action")})
    ask = f"Brief: {brief}"
    if used_hooks:
        ask += "\n\nHooks already used on earlier videos, so don't repeat them:\n" + "\n".join(f"- {h}" for h in used_hooks)
    images = [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(f).decode()}}
        for f in frames
    ]
    issues: list[str] = []
    draft = ""
    for _ in range(ATTEMPTS):
        text = ask
        if issues:
            text += (f"\n\nYour previous draft:\n{draft}\n\nIt was rejected for these reasons. "
                     "Fix them and return all the versions:\n" + "\n".join(f"- {i}" for i in issues))
        try:
            client = client or anthropic.Anthropic()
            response = client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                system=system,
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                messages=[{"role": "user", "content": [*images, {"type": "text", "text": text}]}],
            )
        except anthropic.AuthenticationError:
            raise UserError("Claude rejected the API key. Check ANTHROPIC_API_KEY in .env.")
        except anthropic.RateLimitError:
            raise UserError("Claude is rate limited right now. Wait a minute and run the same command again.")
        except anthropic.APIStatusError as e:
            raise UserError(f"Claude returned an error ({e.status_code}): {e.message}")
        except anthropic.APIConnectionError:
            raise UserError("Couldn't reach Claude. Check your internet connection and run it again.")
        except (anthropic.AnthropicError, TypeError) as e:
            # What the SDK raises when it finds no credentials at all.
            if "auth" not in str(e).lower() and "api_key" not in str(e).lower():
                raise
            raise UserError("No Claude credentials found. Put ANTHROPIC_API_KEY in .env, or use --copy.")
        if response.stop_reason == "refusal":
            raise UserError("Claude declined to write copy for this brief. Reword it and try again.")
        if response.stop_reason != "end_turn":
            issues, draft = [f"The reply was incomplete ({response.stop_reason})."], ""
            continue
        draft = [b.text for b in response.content if b.type == "text"][-1]
        copy = tidy(json.loads(draft))
        issues = problems(copy, cfg.brand.get("caption_prefix", ""), used_hooks)
        if not issues:
            return copy
    raise UserError(f"Claude's copy still failed the checks after {ATTEMPTS} tries:\n  " + "\n  ".join(issues))
