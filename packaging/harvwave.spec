# PyInstaller spec for the HarvWave desktop app.
#
#   .venv\Scripts\pyinstaller packaging\harvwave.spec --noconfirm
#
# One folder rather than one file: a single .exe would unpack 400 MB of ffmpeg
# into a temp folder on every launch, which is slow and leaves litter. The
# installer hides the folder anyway, so there is nothing to gain from it.
import os
from pathlib import Path

ROOT = Path(SPECPATH).parent
PACKAGING = ROOT / "packaging"

# ffmpeg and ffprobe are picked up from wherever the build machine has them,
# and land in tools/ next to the app, which desktop.py puts first on PATH.
FFMPEG_BIN = Path(os.environ.get(
    "HARVWAVE_FFMPEG_BIN",
    Path.home() / "AppData/Local/Microsoft/WinGet/Packages"
               / "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
               / "ffmpeg-9.1-full_build/bin",
))

tools = []
for name in ("ffmpeg.exe", "ffprobe.exe"):
    found = FFMPEG_BIN / name
    if not found.is_file():
        raise SystemExit(
            f"{name} not found in {FFMPEG_BIN}.\n"
            "Point HARVWAVE_FFMPEG_BIN at a folder holding ffmpeg.exe and "
            "ffprobe.exe, or install it with: winget install Gyan.FFmpeg"
        )
    tools.append((str(found), "tools"))

analysis = Analysis(
    [str(PACKAGING / "app_entry.py")],
    pathex=[str(ROOT)],
    binaries=tools,
    # server.py finds the interface through harvwave/web, so it has to keep
    # that shape inside the bundle.
    datas=[(str(ROOT / "harvwave" / "web"), "harvwave/web")],
    # uvicorn loads these by name at runtime, so nothing imports them where
    # PyInstaller can see it. pywebview and yt-dlp ship their own hooks.
    hiddenimports=[
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Nothing here draws a chart or a window of its own; leaving them in adds
    # tens of megabytes for code that never runs.
    excludes=["tkinter", "matplotlib", "numpy", "pytest", "setuptools", "pip"],
    noarchive=False,
)

pyz = PYZ(analysis.pure)

exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="HarvWave",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # No console: this is a window, and a black box behind it looks broken.
    console=False,
    disable_windowed_traceback=False,
    icon=str(PACKAGING / "harvwave.ico"),
)

COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="HarvWave",
)
