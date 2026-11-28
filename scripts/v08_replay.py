"""v0.8 replay driver (results/v08/dev_protocol.md).

Every recording here is dev. There is no test split yet: it is defined only after a new
held-out recording has been picked, and scored only after results/v08/dev_choice.json exists.

  dev-base        GAIA (62 days), OpenRCA Bank, Market cloudbed-1 and -2, Telecom
  dev-traces      Bank, Market-1, Market-2, Telecom; trace roles replace every latency/error
                  slot of the application components (v0.7 rule)
  dev-deadtraces  the same, but only in slots that are missing or constant on the component's
                  first recorded day (v0.8 rule, bench.traces.dead_slots). A recording whose
                  dead-slot version is identical to its "all" version is not replayed again.

    python scripts/v08_replay.py dev-base --jobs 8
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from darius.bench.replay import VARIANTS_V08, main  # noqa: E402

DATA = ROOT.parent / "darius-data"
O = DATA / "openrca"
OPENRCA = ("openrca-bank", "openrca-market-1", "openrca-market-2", "openrca-telecom")
SPLITS = {
    "dev-base": {"gaia": DATA / "gaia", **{k: O for k in OPENRCA}},
    "dev-traces": {f"{k}+traces": O for k in OPENRCA},
    "dev-deadtraces": {f"{k}+deadtraces": O for k in OPENRCA},
}


def same_as_all(kind: str) -> bool:
    """True when <kind>+deadtraces has the same grid as <kind>+traces (nothing to replay)."""
    import numpy as np
    from darius.bench.recordings import load_or_build
    a = load_or_build(f"{kind}+traces", O, DATA / "cache" / f"{kind}+traces")
    b = load_or_build(f"{kind}+deadtraces", O, DATA / "cache" / f"{kind}+deadtraces")
    return a.grid.keys() == b.grid.keys() and all(np.array_equal(a.grid[s], b.grid[s], equal_nan=True) for s in a.grid)


def run():
    ap = argparse.ArgumentParser()
    ap.add_argument("split", choices=list(SPLITS))
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--out", help="default results/v08/<split>")
    ap.add_argument("--max-days", type=float, help="smoke tests only")
    ap.add_argument("--only", nargs="*", help="smoke tests only: a subset of the split's recordings")
    ap.add_argument("--score-only", action="store_true")
    a = ap.parse_args()
    specs = {k: v for k, v in SPLITS[a.split].items() if not a.only or k in a.only}
    if a.split == "dev-deadtraces":
        for k in list(specs):
            base = k[: -len("+deadtraces")]
            if same_as_all(base):
                print(f"{k}: identical to {base}+traces, not replayed (its dev-traces results stand for both)")
                del specs[k]
    out = Path(a.out) if a.out else ROOT / "results" / "v08" / a.split
    main(specs, DATA / "cache", out, jobs=a.jobs, max_days=a.max_days, baseline="shift", variants=VARIANTS_V08,
         run=not a.score_only, title=f"darius replay benchmark v0.8: {a.split}")


if __name__ == "__main__":
    run()
