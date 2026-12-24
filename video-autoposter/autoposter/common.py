"""Config, paths and small helpers shared by the other modules."""
from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLATFORMS = ("tiktok", "instagram", "youtube")
VERSIONS = 5


class UserError(Exception):
    """A problem the person running the script can fix. Shown without a traceback."""


@dataclass(frozen=True)
class Config:
    brand: dict
    hook: dict
    posting: dict

    @property
    def platforms(self) -> list[str]:
        return self.posting["platforms"]


def load_config(path: Path = ROOT / "config.toml") -> Config:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        cfg = Config(raw["brand"], raw["hook"], raw["posting"])
        duration, start = float(cfg.hook["duration"]), float(cfg.hook["start"])
        slots, platforms = cfg.posting["slots"], cfg.posting["platforms"]
        cfg.posting["profile"], cfg.brand["name"], cfg.hook["center_y"]
    except FileNotFoundError:
        raise UserError(f"{path} is missing.")
    except (tomllib.TOMLDecodeError, KeyError, TypeError, ValueError) as e:
        raise UserError(f"{path.name} has a problem: {e!r}")
    if not 3 <= duration <= 5:
        raise UserError("config.toml: hook duration must be between 3 and 5 seconds.")
    if not 0 <= start <= 1:
        raise UserError("config.toml: hook start must be between 0 and 1 second.")
    if not platforms or len(set(platforms)) != len(platforms) or set(platforms) - set(PLATFORMS):
        raise UserError(f"config.toml: platforms must be chosen from {', '.join(PLATFORMS)}, once each.")
    if not slots or len(set(slots)) != len(slots) or not all(
        isinstance(s, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", s) for s in slots
    ):
        raise UserError('config.toml: slots must be 24-hour times like "18:30", once each.')
    return cfg


def load_env(path: Path = ROOT / ".env") -> None:
    """Read KEY=value lines. Real environment variables win; blanks are ignored."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, eq, value = line.strip().partition("=")
        value = value.strip().strip("'\"")
        if eq and value and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value)


def write_json(path: Path, data) -> None:
    """Atomic: a crash leaves either the old file or the new one, never half of one."""
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise UserError(f"{path} is not valid JSON (line {e.lineno}: {e.msg}).")
