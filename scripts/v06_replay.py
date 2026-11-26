"""v0.6 replay driver: the dev/test split agreed before any v0.6 replay ran.

  dev   GAIA weeks 1-4 (replayed for 28 days) + OpenRCA Market cloudbed-1
  test  GAIA weeks 5-9 (full 62-day replay, queries from day 28 on), OpenRCA Bank,
        OpenRCA Market cloudbed-2

Every setting is chosen on dev (results/v06/dev_choice.json is written before any test
replay is scored); test is scored once.

    python scripts/v06_replay.py dev  --baseline v05   --jobs 12
    python scripts/v06_replay.py dev  --baseline shift --jobs 12
    python scripts/v06_replay.py test --baseline shift --jobs 12 --variants results/v06/dev_choice.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from darius.bench.replay import VARIANTS_V06, main  # noqa: E402

DATA = ROOT.parent / "darius-data"
DEV_DAYS = 28
SPLITS = {
    "dev": {"specs": {"gaia": DATA / "gaia", "openrca-market-1": DATA / "openrca"},
            "max_days": {"gaia": DEV_DAYS}, "spans": {"gaia": (0, DEV_DAYS)}},
    "test": {"specs": {"gaia": DATA / "gaia", "openrca-bank": DATA / "openrca", "openrca-market-2": DATA / "openrca"},
             "max_days": None, "spans": {"gaia": (DEV_DAYS, None)}},
}


def run():
    ap = argparse.ArgumentParser()
    ap.add_argument("split", choices=list(SPLITS))
    ap.add_argument("--baseline", default="v05")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--variants", help="JSON file with {'variants': {name: overrides}} (default: all v0.6 variants)")
    ap.add_argument("--out", help="default results/v06/<split>-<baseline>")
    ap.add_argument("--score-only", action="store_true")
    a = ap.parse_args()
    sp = SPLITS[a.split]
    variants = json.loads(Path(a.variants).read_text())["variants"] if a.variants else VARIANTS_V06
    out = Path(a.out) if a.out else ROOT / "results" / "v06" / f"{a.split}-{a.baseline}"
    main(sp["specs"], DATA / "cache", out, jobs=a.jobs, max_days=sp["max_days"], baseline=a.baseline,
         variants=variants, spans=sp["spans"], run=not a.score_only,
         title=f"darius replay benchmark v0.6: {a.split} split, baseline {a.baseline}")


if __name__ == "__main__":
    run()
