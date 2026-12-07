"""HarvWave in a window of its own.

The same server and the same interface, but as a desktop app: no address to
remember, no tab to lose, and nothing left running once the window is closed.
The window is the system's own web view, so the interface here is the one the
browser shows - this file only starts the server, waits for it, and wraps it.
"""
from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import time
from pathlib import Path

from . import __version__
from .config import APP_DIR

WINDOW_TITLE = "HarvWave"
HOST = "127.0.0.1"
START_TIMEOUT = 20.0

log = logging.getLogger(__name__)


def bundle_dir() -> Path | None:
    """Where PyInstaller unpacked this build, or None when running from source."""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) if base else None


def use_bundled_tools() -> None:
    """Put the ffmpeg shipped with the app ahead of anything else on PATH.

    convert.py and quality.py look both tools up by bare name, so putting this
    folder first is all it takes for the whole app to find the pair that came
    with it. An ffmpeg already installed still works; this one just wins.
    """
    base = bundle_dir()
    if base is None:
        return
    tools = base / "tools"
    if tools.is_dir():
        os.environ["PATH"] = str(tools) + os.pathsep + os.environ.get("PATH", "")


def _start_logging() -> None:
    """A windowed build has no console, so the log goes to a file instead.

    Without this, anything that writes to a stdout which is not there takes the
    whole app down with it.
    """
    if bundle_dir() is None and sys.stdout is not None:
        return
    APP_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=str(APP_DIR / "harvwave.log"),
        filemode="a",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def free_port(preferred: int = 8733, tries: int = 40) -> int:
    for candidate in range(preferred, preferred + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((HOST, candidate))
                return candidate
            except OSError:
                continue
    # Nothing in the usual range was free, so let the OS choose any port.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((HOST, 0))
        return int(sock.getsockname()[1])


def _wait_until_listening(port: int, timeout: float = START_TIMEOUT) -> bool:
    """Hold the window back until the server answers, so it never loads early."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.4)
            if sock.connect_ex((HOST, port)) == 0:
                return True
        time.sleep(0.1)
    return False


def run(port: int = 0) -> int:
    import uvicorn
    import webview

    _start_logging()
    use_bundled_tools()

    # Imported after the PATH is set, so the first ffmpeg check sees ours.
    from .server import app, set_folder_picker

    port = port or free_port()
    server = uvicorn.Server(uvicorn.Config(
        app, host=HOST, port=port, log_level="warning", access_log=False,
    ))
    thread = threading.Thread(target=server.run, name="harvwave-server", daemon=True)
    thread.start()

    if not _wait_until_listening(port):
        log.error("the server did not come up within %.0fs", START_TIMEOUT)
        return 1

    log.info("HarvWave %s serving on port %s", __version__, port)
    window = webview.create_window(
        WINDOW_TITLE,
        f"http://{HOST}:{port}/",
        width=1180,
        height=820,
        min_size=(880, 600),
        text_select=True,
    )

    def choose_folder(title: str, start: str) -> str:
        """Browse, through the window's own native folder dialog.

        The server's usual chooser spawns a Python to put a dialog up, and in a
        packaged build sys.executable is this app - spawning it would open a
        second HarvWave rather than a dialog. The window already has the real
        thing, so hand the server that instead.
        """
        picked = window.create_file_dialog(webview.FOLDER_DIALOG, directory=start)
        # It gives back a tuple of selections, or nothing if the dialog was
        # dismissed; Browse only ever wants one folder.
        if not picked:
            return ""
        return picked[0] if isinstance(picked, (list, tuple)) else str(picked)

    set_folder_picker(choose_folder)

    # Blocks here for as long as the window is open.
    webview.start()

    # Closing the window closes the app: stop the server rather than leaving it
    # listening with nothing to show for it.
    server.should_exit = True
    thread.join(timeout=5)
    return 0


def main() -> int:
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
