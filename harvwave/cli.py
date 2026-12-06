"""Command line entry point.

`harvwave` on its own starts the local app and opens it in your browser.
The subcommands exist so the same engine is usable from a script.
"""
from __future__ import annotations

import argparse
import logging
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import __version__, config
from .quality import PROFILES, human_duration, tool_available


def _log(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s" if verbose else "%(message)s",
        datefmt="%H:%M:%S",
    )


def _free_port(host: str, preferred: int) -> int:
    for port in [preferred, *range(preferred + 1, preferred + 25)]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    raise SystemExit(f"No free port near {preferred} on {host}.")


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    if not _require_ffmpeg():
        return 1
    port = args.port if args.port else _free_port(args.host, 8733)
    url = f"http://{args.host}:{port}/"
    print(f"HarvWave {__version__}")
    print(f"  open        {url}")
    print(f"  saving to   {Path(config.load().output_dir).expanduser()}")
    print("  stop        Ctrl+C\n")
    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(0.9), webbrowser.open(url)), daemon=True).start()
    uvicorn.run("harvwave.server:app", host=args.host, port=port, log_level="warning", access_log=False)
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    from .sources import PROVIDERS, SearchError

    for name in args.providers:
        if name not in PROVIDERS:
            print(f"Unknown source {name!r}. Available: {', '.join(PROVIDERS)}", file=sys.stderr)
            return 2
    query = " ".join(args.query)
    for name in args.providers:
        print(f"\n== {PROVIDERS[name]['label']}")
        try:
            tracks = PROVIDERS[name]["search"](query, args.limit)
        except SearchError as exc:
            print(f"   {exc}", file=sys.stderr)
            continue
        if not tracks:
            print("   no results")
        for index, track in enumerate(tracks, start=1):
            line = f"  {index:2d}. {human_duration(track.duration):>7}  {track.title}"
            if track.display_artist:
                line += f"  -  {track.display_artist}"
            print(line)
            if track.url:
                print(f"       {track.url}")
    return 0


def cmd_get(args: argparse.Namespace) -> int:
    from .convert import ConvertError, convert_track
    from .sources import PROVIDERS, SearchError, apple, ytdlp_search

    if not _require_ffmpeg():
        return 1
    settings = config.load()
    if args.profile:
        settings = settings.merged({"profile": args.profile})
    if args.output:
        settings = settings.merged({"output_dir": args.output})

    target = " ".join(args.target)
    tracks = []
    try:
        if target.startswith(("http://", "https://")):
            tracks = apple.expand_apple_url(target) if "music.apple.com" in target else ytdlp_search.expand_url(target)
        else:
            tracks = PROVIDERS["youtube"]["search"](target, 1)
    except SearchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not tracks:
        print("Nothing found for that.", file=sys.stderr)
        return 1
    if args.limit:
        tracks = tracks[: args.limit]

    failures = 0
    for track in tracks:
        label = f"{track.display_artist} - {track.title}".strip(" -")
        print(f"\n-> {label}")

        last = [""]

        def progress(stage: str, fraction: float, detail: str) -> None:
            text = f"   {stage:<12} {fraction * 100:5.1f}%  {detail}"
            if text != last[0]:
                print(text, end="\r" if stage != "done" else "\n", flush=True)
                last[0] = text

        try:
            result = convert_track(track, settings, progress_cb=progress)
        except ConvertError as exc:
            failures += 1
            print(f"   failed: {exc}", file=sys.stderr)
            continue
        if result.skipped:
            print(f"   skipped: {result.skip_reason} -> {result.output_path}")
        else:
            print(f"   saved:   {result.output_path}")
            print(f"   quality: {result.quality_note}")
        for warning in result.warnings:
            print(f"   note:    {warning}")
    return 1 if failures else 0


def cmd_usb(args: argparse.Namespace) -> int:
    from . import usb

    files = sorted(Path(args.source or config.load().output_dir).expanduser().glob("**/*"))
    audio = [p for p in files if p.is_file() and p.suffix.lower() in {".mp3", ".m4a", ".opus", ".flac", ".ogg", ".wav"}]
    if not audio:
        print("No audio files to copy.", file=sys.stderr)
        return 1
    print(f"Copying {len(audio)} file(s) to {args.target} ...")
    try:
        result = usb.export(
            audio, Path(args.target),
            layout=args.layout, number_prefix=not args.no_numbers,
            write_playlist=not args.no_playlist, subfolder=args.subfolder,
        )
    except (FileNotFoundError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"  copied  {len(result.copied)}")
    print(f"  skipped {len(result.skipped)}")
    for failure in result.failed:
        print(f"  failed  {failure['file']}: {failure['error']}", file=sys.stderr)
    for warning in result.warnings:
        print(f"  note    {warning}")
    if result.playlist:
        print(f"  playlist {result.playlist}")
    return 0


def cmd_drives(_args: argparse.Namespace) -> int:
    from . import usb

    drives = usb.list_removable_drives()
    if not drives:
        print("No removable drives found.")
        return 0
    for drive in drives:
        free = f"{drive['free_bytes'] / 1073741824:.1f} GB free" if drive["free_bytes"] else ""
        print(f"  {drive['path']:<28} {drive['label']:<20} {drive['filesystem']:<8} {free}")
    return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    import yt_dlp

    settings = config.load()
    out = Path(settings.output_dir).expanduser()
    import shutil

    def tool_note(name: str) -> tuple[bool, str]:
        path = shutil.which(name)
        return (bool(path), path or "not found - see the README for how to install it")

    ffmpeg_ok, ffmpeg_note = tool_note("ffmpeg")
    ffprobe_ok, ffprobe_note = tool_note("ffprobe")
    writable = _writable(out)
    checks = [
        ("ffmpeg", ffmpeg_ok, ffmpeg_note),
        ("ffprobe", ffprobe_ok, ffprobe_note),
        ("yt-dlp", True, yt_dlp.version.__version__),
        ("output folder", writable, str(out) + ("" if writable else "  (cannot write here)")),
    ]
    ok = True
    for name, passed, note in checks:
        print(f"  [{'ok' if passed else '--'}] {name:<16} {note}")
        ok = ok and passed
    print(f"\n  profile: {settings.profile} - {PROFILES[settings.profile].description}")
    return 0 if ok else 1


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".harvwave-write-test"
        probe.write_text("ok")
        probe.unlink()
        return True
    except OSError:
        return False


def _require_ffmpeg() -> bool:
    if tool_available("ffmpeg") and tool_available("ffprobe"):
        return True
    print(
        "ffmpeg was not found on your PATH, and HarvWave cannot convert audio without it.\n"
        "  macOS:          brew install ffmpeg\n"
        "  Windows:        winget install Gyan.FFmpeg\n"
        "  Debian/Ubuntu:  sudo apt install ffmpeg\n"
        "  Fedora:         sudo dnf install ffmpeg\n",
        file=sys.stderr,
    )
    return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="harvwave", description="Search music and bulk-convert it to car-ready MP3.")
    parser.add_argument("--version", action="version", version=f"HarvWave {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="noisy logging")
    subs = parser.add_subparsers(dest="command")

    serve = subs.add_parser("serve", help="start the local app (default)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=0, help="0 picks the first free port from 8733")
    serve.add_argument("--no-browser", action="store_true")
    serve.set_defaults(func=cmd_serve)

    search = subs.add_parser("search", help="search from the terminal")
    search.add_argument("query", nargs="+")
    search.add_argument("--providers", nargs="+", default=["youtube", "applemusic", "soundcloud"])
    search.add_argument("--limit", type=int, default=10)
    search.set_defaults(func=cmd_search)

    get = subs.add_parser("get", help="convert a link, playlist or search phrase straight away")
    get.add_argument("target", nargs="+", help="a URL or a search phrase")
    get.add_argument("--profile", choices=list(PROFILES), help="output quality")
    get.add_argument("--output", help="folder to save into")
    get.add_argument("--limit", type=int, default=0, help="cap how many tracks of a playlist to take")
    get.set_defaults(func=cmd_get)

    usb_cmd = subs.add_parser("usb", help="copy converted files to a USB stick")
    usb_cmd.add_argument("target", help="the mounted drive, e.g. /media/you/MUSIC or E:\\")
    usb_cmd.add_argument("--source", help="folder to copy from (defaults to your output folder)")
    usb_cmd.add_argument("--layout", default="flat", choices=["flat", "artist", "artist-album"])
    usb_cmd.add_argument("--subfolder", default="Music")
    usb_cmd.add_argument("--no-numbers", action="store_true")
    usb_cmd.add_argument("--no-playlist", action="store_true")
    usb_cmd.set_defaults(func=cmd_usb)

    subs.add_parser("drives", help="list removable drives").set_defaults(func=cmd_drives)
    subs.add_parser("doctor", help="check that everything HarvWave needs is present").set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _log(getattr(args, "verbose", False))
    if not getattr(args, "command", None):
        args = parser.parse_args([*(argv or []), "serve"])
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
