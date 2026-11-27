"""v0.7 replay driver (results/v07/dev_protocol.md).

  dev-base    GAIA (62 days, all 9 weeks), OpenRCA Bank, Market cloudbed-1 and -2
  dev-traces  Bank, Market-1 and Market-2 with trace-derived latency and error roles
  test        OpenRCA Telecom, with and without trace roles; refuses to run before
              results/v07/dev_choice.json exists

    python scripts/v07_replay.py dev-base --jobs 8
    python scripts/v07_replay.py dev-traces --jobs 5
    python scripts/v07_replay.py test --jobs 8
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from darius.bench.replay import VARIANTS_V07, main  # noqa: E402

DATA = ROOT.parent / "darius-data"
O = DATA / "openrca"
SPLITS = {
    "dev-base": {"gaia": DATA / "gaia", "openrca-bank": O, "openrca-market-1": O, "openrca-market-2": O},
    "dev-traces": {"openrca-bank+traces": O, "openrca-market-1+traces": O, "openrca-market-2+traces": O},
    "test": {"openrca-telecom": O, "openrca-telecom+traces": O},
}


def run():
    ap = argparse.ArgumentParser()
    ap.add_argument("split", choices=list(SPLITS))
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--out", help="default results/v07/<split>")
    ap.add_argument("--max-days", type=float, help="smoke tests only")
    ap.add_argument("--only", nargs="*", help="smoke tests only: a subset of the split's recordings")
    ap.add_argument("--score-only", action="store_true")
    a = ap.parse_args()
    if a.split == "test" and not (ROOT / "results" / "v07" / "dev_choice.json").exists():
        sys.exit("test is scored only after results/v07/dev_choice.json is written")
    specs = {k: v for k, v in SPLITS[a.split].items() if not a.only or k in a.only}
    out = Path(a.out) if a.out else ROOT / "results" / "v07" / a.split
    main(specs, DATA / "cache", out, jobs=a.jobs, max_days=a.max_days, baseline="shift", variants=VARIANTS_V07,
         run=not a.score_only, title=f"darius replay benchmark v0.7: {a.split}")


if __name__ == "__main__":
    run()
