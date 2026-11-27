"""v0.7 experiment (c), step 1: how long do OpenRCA Bank faults really last?

record.csv gives only the start; the replays assume 10 minutes. For each fault this
measures, on the faulted component's grid with the v0.5 (uncorrected) seasonal baseline:
  peak      max |z| over the 5 minutes after the start (both baselines)
  lasts     time from the start until no role that reached |z| >= 3 in the first
            5 minutes is at |z| >= 3 for 30 minutes straight
  pre       whether those roles were already at |z| >= 3 in the hour before the start
and lists the faults that reach |z| >= 3 with baseline v05 but not with shift.

    python scripts/v07_fault_length.py openrca-bank [openrca-market-1 ...]
"""

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from darius.bench.recordings import GridRecording  # noqa: E402
from darius.config import STEP_S  # noqa: E402
from darius.featurize import robust_z_batch  # noqa: E402

CACHE = ROOT.parent / "darius-data" / "cache"
QUIET = 30 * 60 // STEP_S
EARLY = 5 * 60 // STEP_S


def lasts(z: np.ndarray, k0: int, roles: np.ndarray) -> int:
    """Steps from k0 until the given roles are below 3 for QUIET steps in a row."""
    hot = (np.abs(z[k0:, roles]) >= 3).any(1)
    quiet = 0
    for i, h in enumerate(hot):
        quiet = 0 if h else quiet + 1
        if quiet >= QUIET:
            return i - QUIET + 1
    return len(hot)


def main(kind: str) -> dict:
    rec = GridRecording.load(CACHE / kind)
    Z = {m: {} for m in ("v05", "shift")}
    for s in {f.service for f in rec.faults}:
        for m in Z:
            Z[m][s] = robust_z_batch(rec.t0, rec.grid[s], m)
    rows = []
    for f in rec.faults:
        k0 = (f.start - rec.t0) // STEP_S
        zv, zs = Z["v05"][f.service], Z["shift"][f.service]
        pv = np.abs(zv[k0:k0 + EARLY]).max(0)
        ps = np.abs(zs[k0:k0 + EARLY]).max(0)
        roles = np.flatnonzero(pv >= 3)
        r = {"id": f.id, "kind": f.kind, "service": f.service, "peak_v05": float(pv.max()), "peak_shift": float(ps.max())}
        if len(roles):
            r["lasts_min"] = lasts(zv, k0, roles) * STEP_S / 60
            r["pre_hour_hot"] = bool((np.abs(zv[max(0, k0 - 360):k0, roles]) >= 3).mean() > 0.5)
        rows.append(r)
    reach = [r for r in rows if r["peak_v05"] >= 3]
    lost = [r for r in reach if r["peak_shift"] < 3]
    dur = np.array([r["lasts_min"] for r in reach])
    out = {"kind": kind, "faults": len(rows), "reach_z3_v05": len(reach),
           "reach_z3_shift": sum(r["peak_shift"] >= 3 for r in rows),
           "lasts_min_quantiles": {q: float(np.quantile(dur, q / 100)) for q in (10, 25, 50, 75, 90)} if len(dur) else {},
           "lasts_over_60_min": int((dur > 60).sum()), "lasts_over_180_min": int((dur > 180).sum()),
           "pre_hour_hot": sum(r.get("pre_hour_hot", False) for r in reach),
           "lost_with_shift": lost,
           "lost_with_shift_lasts_min": sorted(r["lasts_min"] for r in lost),
           "per_kind_median_lasts_min": {k: float(np.median([r["lasts_min"] for r in reach if r["kind"] == k]))
                                         for k in sorted({r["kind"] for r in reach})}}
    return out


if __name__ == "__main__":
    res = {k: main(k) for k in sys.argv[1:]}
    (ROOT / "results" / "v07" / "fault_length.json").write_text(json.dumps(res, indent=1))
    for k, o in res.items():
        print(k, {x: o[x] for x in o if x != "lost_with_shift"})
