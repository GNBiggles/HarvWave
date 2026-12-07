"""Starting other programs without a console window flashing up.

The desktop build has no console of its own, so on Windows every console
program it starts - ffmpeg, ffprobe, powershell - is given a brand new one.
It appears for a fraction of a second and vanishes, there is nothing in it to
read, and it looks like something going wrong. So nothing in HarvWave calls
subprocess directly; it all comes through here.

Everywhere other than Windows there is no console to suppress, and these are
plain subprocess calls with nothing added.
"""
from __future__ import annotations

import subprocess
import sys

__all__ = ["hidden_kwargs", "run", "popen"]


def hidden_kwargs() -> dict:
    """The arguments that stop a child process opening a console of its own.

    CREATE_NO_WINDOW is the flag for exactly this and applies only to console
    programs, so a program with a real interface of its own is unaffected and
    still shows up as usual.
    """
    if sys.platform != "win32":
        return {}
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


def run(cmd, **kwargs):
    """subprocess.run, minus the console window.

    An explicit creationflags from the caller wins, so this can never take a
    flag away that something else deliberately set.
    """
    return subprocess.run(cmd, **{**hidden_kwargs(), **kwargs})


def popen(cmd, **kwargs):
    """subprocess.Popen, minus the console window."""
    return subprocess.Popen(cmd, **{**hidden_kwargs(), **kwargs})
