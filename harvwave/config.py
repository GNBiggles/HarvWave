"""User settings, persisted to ~/.harvwave/config.json."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

log = logging.getLogger(__name__)

APP_DIR = Path(os.environ.get("HARVWAVE_HOME") or (Path.home() / ".harvwave"))
CONFIG_PATH = APP_DIR / "config.json"


def default_output_dir() -> Path:
    music = Path.home() / "Music"
    base = music if music.is_dir() else Path.home()
    return base / "HarvWave"


@dataclass
class Settings:
    profile: str = "transparent"
    output_dir: str = field(default_factory=lambda: str(default_output_dir()))
    naming_pattern: str = "{artist} - {title}"
    ascii_filenames: bool = False
    folder_per_artist: bool = False
    embed_artwork: bool = True
    write_gain_tags: bool = False
    skip_existing: bool = True
    concurrency: int = 3
    search_limit: int = 20
    providers: list[str] = field(default_factory=lambda: ["youtube", "applemusic", "soundcloud"])
    apple_country: str = "us"
    rate_limit_kbps: int = 0  # 0 == unlimited
    cookies_from_browser: str = ""  # e.g. "firefox" - for sites you are signed into
    usb_target: str = ""
    usb_layout: str = "flat"  # flat | artist | artist-album
    usb_number_prefix: bool = True
    usb_write_playlist: bool = True
    # Off by default: a subfolder is only made when it is actually asked for,
    # so files land on the stick exactly where the drive was pointed.
    usb_use_subfolder: bool = False
    usb_subfolder: str = "Music"  # the name to use when the option is on

    def merged(self, updates: dict) -> "Settings":
        known = {f.name for f in fields(self)}
        data = asdict(self)
        for key, value in (updates or {}).items():
            if key in known and value is not None:
                data[key] = value
        return Settings(**data)

    def to_dict(self) -> dict:
        return asdict(self)


def load() -> Settings:
    try:
        if CONFIG_PATH.is_file():
            raw = json.loads(CONFIG_PATH.read_text("utf-8"))
            return Settings().merged(raw)
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("ignoring unreadable config at %s: %s", CONFIG_PATH, exc)
    return Settings()


def save(settings: Settings) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings.to_dict(), indent=2), "utf-8")
    tmp.replace(CONFIG_PATH)
