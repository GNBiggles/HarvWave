"""The console window that must never appear.

A windowed build has no console of its own, so Windows gives every console
program it starts a brand new one: it flashes up, holds nothing worth reading,
and looks like a fault. harvwave.processes is the one place that is handled.
"""
from __future__ import annotations

import subprocess
import sys

from harvwave import processes

# 0x08000000. Spelled out rather than read off subprocess, because the real
# attribute only exists on Windows and these tests also run on Linux and macOS.
CREATE_NO_WINDOW = 0x08000000


def test_windows_children_are_given_no_console(monkeypatch):
    monkeypatch.setattr(processes.sys, "platform", "win32")
    assert processes.hidden_kwargs() == {"creationflags": CREATE_NO_WINDOW}


def test_nothing_is_added_anywhere_else(monkeypatch):
    """There is no console to suppress on macOS or Linux, and creationflags is
    rejected outright there, so the helper has to add nothing at all."""
    for platform in ("linux", "darwin"):
        monkeypatch.setattr(processes.sys, "platform", platform)
        assert processes.hidden_kwargs() == {}


def test_a_caller_can_still_set_its_own_flags(monkeypatch):
    """So this can never quietly take away a flag something else wanted."""
    monkeypatch.setattr(processes.sys, "platform", "win32")
    seen: dict = {}
    monkeypatch.setattr(processes.subprocess, "run", lambda cmd, **kw: seen.update(kw))
    processes.run(["anything"], creationflags=0)
    assert seen["creationflags"] == 0


def test_run_and_popen_still_just_run_things():
    """The point is a wrapper, not a change in behaviour."""
    done = processes.run(
        [sys.executable, "-c", "print('ran')"], capture_output=True, text=True,
    )
    assert done.stdout.strip() == "ran"

    child = processes.popen(
        [sys.executable, "-c", "print('also ran')"], stdout=subprocess.PIPE, text=True,
    )
    out, _ = child.communicate(timeout=60)
    assert out.strip() == "also ran"
    assert child.returncode == 0
