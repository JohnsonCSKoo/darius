"""Round 10 replays (results/v10/protocol.md): the shipped defaults and the last-hour second view,
on one store, for GAIA and the four OpenRCA recordings.

    python scripts/v10_replay.py --jobs 6
    python results/v10/evaluate.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from darius.bench.replay import VARIANTS_V10, main  # noqa: E402

DATA = ROOT.parent / "darius-data"
SPECS = {"gaia": DATA / "gaia",
         **{k: DATA / "openrca" for k in ("openrca-bank", "openrca-market-1", "openrca-market-2", "openrca-telecom")}}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--out", default=str(ROOT / "results" / "v10" / "replay"))
    ap.add_argument("--only", nargs="*", help="a subset of the recordings")
    ap.add_argument("--max-days", type=float, help="smoke tests only")
    ap.add_argument("--no-holdouts", action="store_true", help="smoke tests only")
    ap.add_argument("--score-only", action="store_true")
    a = ap.parse_args()
    main({k: v for k, v in SPECS.items() if not a.only or k in a.only}, DATA / "cache", Path(a.out), jobs=a.jobs,
         holdouts=not a.no_holdouts, max_days=a.max_days, baseline="shift", variants=VARIANTS_V10,
         overrides={"second_view": "last_hour"}, run=not a.score_only, title="darius replay benchmark, round 10")
