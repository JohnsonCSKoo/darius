"""Replay the shipped defaults on the 2025 CCF AIOps Challenge recording, which no default setting was chosen on.

    python scripts/aiops2025_replay.py --jobs 6

Needs data/<day>/... and groundtruth.jsonl from https://doi.org/10.6084/m9.figshare.34723572 in
../darius-data/aiops2025. Finished runs are skipped, so the command can be stopped and started again.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from darius.bench.replay import main  # noqa: E402

DATA = ROOT.parent / "darius-data"

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--out", default=str(ROOT / "results" / "aiops2025"))
    ap.add_argument("--score-only", action="store_true", help="score the runs that are there")
    a = ap.parse_args()
    main({"aiops2025": DATA / "aiops2025"}, DATA / "cache", Path(a.out), jobs=a.jobs, baseline="shift",
         variants={"default": {}}, run=not a.score_only, title="darius replay of the 2025 CCF AIOps Challenge recording")
