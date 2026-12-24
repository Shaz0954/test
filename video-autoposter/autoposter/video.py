"""Burn a hook onto the opening seconds of a video, then prove it is there.

The look is the one approved on the IMG_7127 reel: white Arial Black, gold edge,
black outline, quick pop-in, a click as it lands, and no zoom on the footage.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import shutil
import struct
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

from .common import Config, UserError

W, H, FPS = 1080, 1920, 30
MAX_SECONDS = 180  # the longest a YouTube Short can be
TEXT_WIDTH = 940
GOLD, WHITE, BLACK = (201, 162, 75, 255), (248, 248, 248, 255), (0, 0, 0, 255)
BT709 = "out_color_matrix=bt709:out_range=tv"  # keeps the gold the right gold
PRESET = "medium"  # x264 speed against quality
POP = 0.25  # seconds the pop-in takes
FONTS = (
    "/System/Library/Fonts/Supplemental/Arial Black.ttf",
    "/Library/Fonts/Arial Black.ttf",
    "C:/Windows/Fonts/ariblk.ttf",
    "/usr/share/fonts/truetype/msttcorefonts/Arial_Black.ttf",
    "/usr/share/fonts/opentype/inter/Inter-Black.otf",
)


@dataclass(frozen=True)
class Info:
    width: int  # as displayed, after rotation
    height: int
    duration: float
    has_audio: bool
    hdr: bool
    codec: str
    audio_codec: str
    pix_fmt: str


def _run(cmd: list, **kw) -> subprocess.CompletedProcess:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, **kw)
    if r.returncode:
        raise UserError(f"{cmd[0]} failed:\n{r.stderr.decode(errors='replace').strip()[-1500:]}")
    return r


@lru_cache
def _filters() -> str:
    return _run(["ffmpeg", "-hide_banner", "-filters"]).stdout.decode()


def check_tools() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise UserError(f"{tool} is not installed. On a Mac: brew install ffmpeg")


def find_font(cfg: Config) -> str:
    if cfg.hook.get("font"):
        path = Path(cfg.hook["font"]).expanduser()
        if not path.exists():
            raise UserError(f"config.toml: the hook font {path} does not exist.")
        return str(path)
    for f in FONTS:
        if Path(f).exists():
            return f
    raise UserError("Arial Black was not found. Set hook.font in config.toml to a bold .ttf file.")


def file_hash(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def probe(path: Path) -> Info:
    check_tools()
    if not path.is_file():
        raise UserError(f"No video at {path}")
    data = json.loads(_run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]).stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    if not video:
        raise UserError(f"{path.name} has no video in it.")
    w, h = video["width"], video["height"]
    sar = video.get("sample_aspect_ratio", "1:1").replace(":", "/")
    if not sar.startswith("0") and not sar.endswith("/0") and sar != "N/A":
        w = round(w * Fraction(sar))
    rotation = next((d["rotation"] for d in video.get("side_data_list", []) if "rotation" in d), 0)
    if round(float(rotation)) % 180:
        w, h = h, w
    return Info(
        w, h, float(video.get("duration") or data["format"].get("duration") or 0), bool(audio),
        video.get("color_transfer") in ("arib-std-b67", "smpte2084"),
        video["codec_name"], audio["codec_name"] if audio else "", video.get("pix_fmt", ""),
    )


def check_source(info: Info, cfg: Config) -> list[str]:
    """Raise on what can't be posted; return warnings for what merely looks worse."""
    need = cfg.hook["start"] + cfg.hook["duration"] + 1
    if info.duration < need:
        raise UserError(f"The video is {info.duration:.1f}s. It must be over {need:.1f}s so the hook isn't the whole video.")
    if info.duration > MAX_SECONDS:
        raise UserError(f"The video is {info.duration:.0f}s. YouTube Shorts must be {MAX_SECONDS}s or less.")
    if info.hdr and " zscale " not in _filters():
        raise UserError("This is an HDR video and your ffmpeg can't convert it. Export it as SDR and try again.")
    warnings = []
    if abs(info.width / info.height - W / H) > 0.01:
        warnings.append(f"The video is {info.width}x{info.height}, not 9:16. Blurred bars will fill the gap.")
    if min(info.width, info.height) < 720:
        warnings.append("The video is low resolution and will look soft.")
    if not info.has_audio:
        warnings.append("The video has no sound.")
    return warnings


def grab_frame(path: Path, t: float, width: int = W) -> Image.Image:
    r = _run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", 1,
              "-vf", f"scale={width}:-2", "-f", "image2pipe", "-c:v", "png", "-"])
    return Image.open(io.BytesIO(r.stdout)).convert("RGB")


def sample_frames(path: Path, info: Info, count: int = 6) -> list[bytes]:
    """JPEG stills across the video, so the copy matches what is on screen."""
    out = []
    for i in range(count):
        buf = io.BytesIO()
        grab_frame(path, info.duration * (i + 0.5) / count, 540).save(buf, "JPEG", quality=80)
        out.append(buf.getvalue())
    return out


def _wrap(words: list[str], font, limit: int) -> list[str] | None:
    lines = [""]
    for w in words:
        if font.getlength(w) > limit:
            return None
        trial = f"{lines[-1]} {w}".strip()
        if font.getlength(trial) <= limit:
            lines[-1] = trial
        else:
            lines.append(w)
    return lines


def hook_image(text: str, font_path: str) -> Image.Image:
    text = text.upper()
    for size in range(78, 43, -2):
        font = ImageFont.truetype(font_path, size)
        lines = _wrap(text.split(), font, TEXT_WIDTH)
        if lines and len(lines) <= (2 if size > 60 else 3):
            break
    else:
        raise UserError(f"The hook is too long to fit on screen: {text}")
    # Even out the lines, so the last one isn't a single stray word.
    limit = TEXT_WIDTH
    while limit > 100 and (tighter := _wrap(text.split(), font, limit - 10)) and len(tighter) == len(lines):
        limit, lines = limit - 10, tighter
    # Each line is placed by hand: Pillow's multi-line spacing changes with the
    # stroke width, which would pull the gold edge away from the letters.
    step = round(size * 1.3)
    width = math.ceil(max(font.getlength(line) for line in lines))
    im = Image.new("RGBA", (width + 60, step * len(lines) + 60), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    def layer(dx, dy, fill, stroke, edge):
        for i, line in enumerate(lines):
            d.text((im.width / 2 + dx, 30 + step * (i + 0.5) + dy), line, font=font, anchor="mm",
                   fill=fill, stroke_width=stroke, stroke_fill=edge)

    layer(3, 5, (0, 0, 0, 170), 8, (0, 0, 0, 170))
    layer(0, 0, WHITE, 8, BLACK)
    layer(0, 0, WHITE, 3, GOLD)
    return im


def _overlay(hook: Image.Image, seconds: float, out: Path) -> tuple[int, Image.Image]:
    """A transparent clip of the hook popping in. Returns its height and settled frame."""
    height = hook.height + hook.height % 2
    settled = Image.new("RGBA", (W, height), (0, 0, 0, 0))
    settled.alpha_composite(hook, ((W - hook.width) // 2, 0))
    still = settled.tobytes()
    chunks = []
    for i in range(round(seconds * FPS)):
        p = i / FPS / POP
        if p >= 1:
            chunks.append(still)
            continue
        scale = 0.82 + 0.18 * (1 - (1 - p) ** 3)
        jitter = int(10 * (1 - p)) * (1 if i % 2 else -1)
        small = hook.resize((int(hook.width * scale), int(hook.height * scale)), Image.LANCZOS)
        frame = Image.new("RGBA", (W, height), (0, 0, 0, 0))
        frame.alpha_composite(small, ((W - small.width) // 2 + jitter, (height - small.height) // 2))
        chunks.append(frame.tobytes())
    _run(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{height}",
          "-r", FPS, "-i", "-", "-c:v", "qtrle", "-pix_fmt", "argb", out], input=b"".join(chunks))
    return height, settled


def _click(out: Path) -> None:
    """A short mouse-style click: a bright tick with a small body under it."""
    rate = 48000
    samples = [
        0.55 * math.exp(-i / rate * 420) * math.sin(2 * math.pi * 2600 * i / rate)
        + 0.30 * math.exp(-i / rate * 160) * math.sin(2 * math.pi * 750 * i / rate)
        for i in range(rate * 60 // 1000)
    ]
    with wave.open(str(out), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(b"".join(struct.pack("<h", int(s * 32767)) for s in samples))


def _base_filter(info: Info) -> str:
    chain = "[0:v:0]"
    if info.hdr:
        chain += ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
                  "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,")
    chain += f"fps={FPS},"
    if abs(info.width / info.height - W / H) <= 0.01:
        return chain + f"scale={W}:{H}:flags=lanczos:{BT709},setsar=1,format=yuv420p[base];"
    return (chain + "split=2[bg][fg];"
            f"[bg]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=28:2,eq=brightness=-0.18[bgb];"
            f"[fg]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos[fgs];"
            "[bgb][fgs]overlay=(W-w)/2:(H-h)/2,"
            f"scale={BT709},setsar=1,format=yuv420p[base];")


def render(source: Path, info: Info, hook: str, out: Path, cfg: Config) -> None:
    """Write `out`, and only leave it there if every check on it passes."""
    start, seconds = float(cfg.hook["start"]), float(cfg.hook["duration"])
    with tempfile.TemporaryDirectory() as tmp:
        overlay, click = Path(tmp) / "hook.mov", Path(tmp) / "click.wav"
        height, settled = _overlay(hook_image(hook, find_font(cfg)), seconds, overlay)
        top = max(0, int(cfg.hook["center_y"]) - height // 2)
        _click(click)
        inputs = ["-i", source, "-itsoffset", start, "-i", overlay, "-i", click]
        voice = "[0:a:0]" if info.has_audio else "[3:a]"
        if not info.has_audio:
            inputs += ["-f", "lavfi", "-t", info.duration, "-i", "anullsrc=r=48000:cl=stereo"]
        volume = 0.8 if cfg.hook.get("click", True) else 0
        graph = (
            _base_filter(info)
            + f"[1:v]scale={BT709},format=yuva420p[hook];"
            f"[base][hook]overlay=0:{top}:eof_action=pass[v];"
            f"{voice}aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,apad[a0];"
            f"[2:a]aformat=channel_layouts=stereo,volume={volume},adelay={int(start * 1000)}:all=1[a1];"
            "[a0][a1]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.89:level=false[a]"
        )
        part = out.with_name(out.stem + ".part.mp4")
        _run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
              "-t", f"{info.duration:.3f}", "-c:v", "libx264", "-preset", PRESET, "-crf", 18, "-maxrate", "16M",
              "-bufsize", "32M", "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709",
              "-color_trc", "bt709", "-c:a", "aac", "-b:a", "192k", "-ar", 48000, "-map_metadata", -1,
              "-movflags", "+faststart", part])
        verify(part, info, settled, top, start, seconds)
        part.replace(out)


def _hook_error(path: Path, t: float, settled: Image.Image, top: int) -> float:
    """Average colour error (0-255) between a frame and the hook's solid pixels."""
    crop = grab_frame(path, t).crop((0, top, W, top + settled.height))
    solid = settled.getchannel("A").point(lambda a: 255 if a == 255 else 0)
    diff = ImageChops.difference(crop, settled.convert("RGB"))
    return sum(ImageStat.Stat(diff, solid).mean) / 3


def verify(path: Path, source: Info, settled: Image.Image, top: int, start: float, seconds: float) -> None:
    got = probe(path)
    faults = []
    if (got.width, got.height) != (W, H):
        faults.append(f"size is {got.width}x{got.height}")
    if (got.codec, got.audio_codec, got.pix_fmt) != ("h264", "aac", "yuv420p"):
        faults.append(f"format is {got.codec}/{got.audio_codec}/{got.pix_fmt}")
    if abs(got.duration - source.duration) > 0.25:
        faults.append(f"length is {got.duration:.2f}s, the original is {source.duration:.2f}s")
    on = _hook_error(path, start + seconds / 2, settled, top)
    off = _hook_error(path, start + seconds + 0.2, settled, top)
    if on > 25:
        faults.append(f"the hook is not showing (error {on:.0f})")
    if off < 2 * on or off < 25:
        faults.append(f"the hook does not go away (error {off:.0f})")
    if faults:
        path.unlink(missing_ok=True)
        raise UserError("The rendered video failed its check: " + "; ".join(faults))


def contact_sheet(videos: list[Path], t: float, out: Path) -> None:
    thumbs = [grab_frame(v, t, 360) for v in videos]
    sheet = Image.new("RGB", (len(thumbs) * 370 - 10, thumbs[0].height), "white")
    for i, im in enumerate(thumbs):
        sheet.paste(im, (i * 370, 0))
    sheet.save(out, quality=88)
