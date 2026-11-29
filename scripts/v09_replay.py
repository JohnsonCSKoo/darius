"""v0.9 replay driver (results/v09/dev_protocol.md).

  dev-base        GAIA (62 days), OpenRCA Bank, Market-1, Market-2, Telecom
  dev-traces      the four OpenRCA recordings, trace roles in every latency/error slot (v0.7 rule)
  dev-deadtraces  ... in slots missing or constant on the component's first day (v0.8 rule)
  dev-aontraces   ... all three latency slots from spans if any is dead, else none (v0.9 rule)
  test            the 2025 CCF AIOps Challenge recording; refuses to run before
                  results/v09/dev_choice.json exists

A trace recording identical to one of an earlier trace split is not replayed again; the
earlier split's results stand for it (select.py resolves this).

    python scripts/v09_replay.py dev-base --jobs 7
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from darius.bench.replay import VARIANTS_V09, main  # noqa: E402

DATA = ROOT.parent / "darius-data"
O = DATA / "openrca"
OPENRCA = ("openrca-bank", "openrca-market-1", "openrca-market-2", "openrca-telecom")
RULES = {"dev-traces": "+traces", "dev-deadtraces": "+deadtraces", "dev-aontraces": "+aontraces"}
SPLITS = {
    "dev-base": {"gaia": DATA / "gaia", **{k: O for k in OPENRCA}},
    **{s: {f"{k}{suf}": O for k in OPENRCA} for s, suf in RULES.items()},
    "test": {"aiops2025": DATA / "aiops2025"},
}


def same_recording(a_kind: str, b_kind: str) -> bool:
    import numpy as np
    from darius.bench.recordings import load_or_build
    a = load_or_build(a_kind, O, DATA / "cache" / a_kind)
    b = load_or_build(b_kind, O, DATA / "cache" / b_kind)
    return a.grid.keys() == b.grid.keys() and all(np.array_equal(a.grid[s], b.grid[s], equal_nan=True) for s in a.grid)


def duplicates(split: str) -> dict:
    """{kind in this split: identical kind of an earlier trace split}"""
    order = list(RULES)
    out = {}
    for k in SPLITS[split]:
        base = k[: -len(RULES[split])]
        for earlier in order[: order.index(split)]:
            cand = base + RULES[earlier]
            if same_recording(k, cand):
                out[k] = cand
                break
    return out


def run():
    ap = argparse.ArgumentParser()
    ap.add_argument("split", choices=list(SPLITS))
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--out", help="default results/v09/<split>")
    ap.add_argument("--max-days", type=float, help="smoke tests only")
    ap.add_argument("--only", nargs="*", help="smoke tests only: a subset of the split's recordings")
    ap.add_argument("--score-only", action="store_true")
    a = ap.parse_args()
    if a.split == "test" and not (ROOT / "results" / "v09" / "dev_choice.json").exists():
        sys.exit("test is scored only after results/v09/dev_choice.json is written")
    specs = {k: v for k, v in SPLITS[a.split].items() if not a.only or k in a.only}
    out = Path(a.out) if a.out else ROOT / "results" / "v09" / a.split
    if a.split in RULES and a.split != "dev-traces":
        dup = duplicates(a.split)
        for k, same in dup.items():
            print(f"{k}: identical to {same}, not replayed")
            specs.pop(k, None)
        out.mkdir(parents=True, exist_ok=True)
        (out / "duplicates.json").write_text(json.dumps(dup, indent=1))
    main(specs, DATA / "cache", out, jobs=a.jobs, max_days=a.max_days, baseline="shift", variants=VARIANTS_V09,
         run=not a.score_only, title=f"darius replay benchmark v0.9: {a.split}")


if __name__ == "__main__":
    run()
