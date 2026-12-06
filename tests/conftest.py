import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Keep every test out of the real ~/.harvwave."""
    home = tmp_path / "harvwave-home"
    home.mkdir()
    monkeypatch.setenv("HARVWAVE_HOME", str(home))
    import harvwave.config as config
    import harvwave.library as library
    monkeypatch.setattr(config, "APP_DIR", home)
    monkeypatch.setattr(config, "CONFIG_PATH", home / "config.json")
    monkeypatch.setattr(library, "APP_DIR", home)
    monkeypatch.setattr(library, "DB_PATH", home / "library.sqlite3")
    return home


def _sine(path: Path, codec: list[str], *, rate: int = 44100, seconds: int = 4, freq: int = 440) -> Path:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", f"sine=frequency={freq}:duration={seconds}:sample_rate={rate},aformat=channel_layouts=stereo",
         *codec, str(path)],
        check=True, timeout=120,
    )
    return path


@pytest.fixture(scope="session")
def audio_fixtures(tmp_path_factory):
    """Stand-ins for what each source actually hands over."""
    d = tmp_path_factory.mktemp("audio")
    return {
        "opus": _sine(d / "yt.opus", ["-c:a", "libopus", "-b:a", "160k"]),
        "aac": _sine(d / "yt.m4a", ["-c:a", "aac", "-b:a", "128k"]),
        "mp3_128": _sine(d / "sc.mp3", ["-c:a", "libmp3lame", "-b:a", "128k"]),
        "mp3_320": _sine(d / "sc320.mp3", ["-c:a", "libmp3lame", "-b:a", "320k"]),
        "flac": _sine(d / "bc.flac", ["-c:a", "flac"]),
        "flac_hires": _sine(d / "hires.flac", ["-c:a", "flac"], rate=96000),
    }


@pytest.fixture
def cover_png(tmp_path):
    from PIL import Image
    path = tmp_path / "cover.png"
    # 16:9 like a YouTube thumbnail, so the square crop is exercised.
    Image.new("RGB", (1280, 720), (12, 80, 90)).save(path)
    return path.read_bytes()
