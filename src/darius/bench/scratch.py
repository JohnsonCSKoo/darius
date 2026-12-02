"""Scratch folders for benchmarks and the demo.

A store can be several GB, and its segments are memory-mapped. Windows does not delete a
mapped file, so whatever opened the folder has to be closed before the folder goes.
"""

from __future__ import annotations

import contextlib
import shutil
import sys
import tempfile
from pathlib import Path


def remove_scratch(path: Path, *opened) -> bool:
    """Close `opened` (anything with .close(), None is skipped), then delete the folder.
    Never raises, so it can run in a finally block; says so if files are left behind."""
    for thing in opened:
        if thing is not None:
            try:
                thing.close()
            except Exception as e:                       # still try to delete the rest
                print(f"could not close {thing!r}: {e}", file=sys.stderr)
    shutil.rmtree(path, ignore_errors=True)
    if Path(path).exists():
        print(f"could not delete the scratch folder {path}; delete it by hand", file=sys.stderr)
        return False
    return True


@contextlib.contextmanager
def scratch_engine(prefix: str, cfg=None, dir: Path | None = None):
    """An Engine on a temporary data directory that is deleted on exit, also after an error."""
    from ..engine import Engine
    path, eng = Path(tempfile.mkdtemp(prefix=prefix, dir=dir)), None
    try:
        eng = Engine(path, cfg)
        yield eng
    finally:
        remove_scratch(path, eng)
