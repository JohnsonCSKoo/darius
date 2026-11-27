"""v0.7 experiment (b): aggregate the OpenRCA traces once and build the <kind>+traces caches.

    python scripts/v07_traces.py openrca-bank openrca-market-1 openrca-market-2 openrca-telecom

Preparation only: nothing here queries, replays or scores a recording.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from darius.bench.traces import with_traces  # noqa: E402

DATA = ROOT.parent / "darius-data"

if __name__ == "__main__":
    for kind in sys.argv[1:]:
        with_traces(kind, DATA / "openrca", DATA / "cache")
