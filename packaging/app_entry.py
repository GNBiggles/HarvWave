"""What the packaged HarvWave.exe runs.

Kept to nothing but the call, so the spec has a stable script to point at and
the app's actual startup stays in harvwave/desktop.py where it can be read and
tested without building anything.
"""
from __future__ import annotations

import multiprocessing


def main() -> int:
    # A frozen app that ever spawns a process needs this before anything else,
    # or the child re-runs the whole program instead of its target.
    multiprocessing.freeze_support()
    from harvwave.desktop import run

    return run()


if __name__ == "__main__":
    raise SystemExit(main())
