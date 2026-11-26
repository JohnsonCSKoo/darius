"""v0.6 offline probe for the baseline options (featurize.BASELINE_MODES).

For each cached replay recording, z-scores every service's grid with each baseline mode
and measures, over one split:
  normal   steps / windows with no fault or look-alike on that service within an hour
           (first 6 h of the recording skipped): share with |z| >= 3 on any role, share at
           the clip, and the share per role
  faults   the alert window (30 steps ending start + 240 s, what the replay queries): share
           whose peak |z| >= 3, and the share whose fault period reaches |z| >= 3 at all
  AUROC    alert windows vs normal windows, scored by window norm and by peak |z|

    python scripts/zscale_probe.py --cache ../darius-data/cache --split dev --out results/v06/zscale_dev.json

Splits (v0.6): dev = GAIA days 0-28 + OpenRCA Market cloudbed-1; test = GAIA days 28-62,
OpenRCA Bank and Market cloudbed-2.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from darius.bench.run import auroc                                  # noqa: E402
from darius.config import DAY_S, ROLES, STEP_S, WINDOW_STEPS, Z_CLIP  # noqa: E402
from darius.featurize import BASELINE_MODES, robust_z_batch          # noqa: E402

DEV_CUT_DAYS = 28
SPLITS = {
    "dev": [("gaia", 0, DEV_CUT_DAYS), ("openrca-market-1", 0, None)],
    "test": [("gaia", DEV_CUT_DAYS, None), ("openrca-bank", 0, None), ("openrca-market-2", 0, None)],
}
WARMUP_STEPS = 6 * 3600 // STEP_S
ALERT_DELAY_S = 240
NORMAL_WINDOW_SAMPLE = 50_000


def load(cache: Path, kind: str):
    meta = json.loads((cache / kind / "meta.json").read_text())
    z = np.load(cache / kind / "grid.npz")
    return meta, {s: z[s] for s in z.files}


def probe(meta, grid, lo_days, hi_days, mode, rng):
    t0, steps = meta["t0"], meta["steps"]
    lo = int(lo_days * DAY_S // STEP_S)
    hi = steps if hi_days is None else min(steps, int(hi_days * DAY_S // STEP_S))
    faults = meta["faults"]
    n_norm = n_ge3 = n_clip = 0
    role_n = np.zeros(len(ROLES))
    role_ge3 = np.zeros(len(ROLES))
    norm_w_peak, norm_w_size = [], []
    f_peak, f_size, f_reach = [], [], []
    for svc, g in grid.items():
        z = robust_z_batch(t0, g, mode)
        has = np.isfinite(g)
        az = np.abs(z)
        idx = np.arange(steps)
        normal = (idx >= max(lo, WARMUP_STEPS)) & (idx < hi) & has.any(axis=1)
        for f in faults:
            if f["service"] != svc:
                continue
            a = max(0, (f["start"] - 3600 - t0) // STEP_S)
            b = min(steps, (f["end"] + 3600 - t0) // STEP_S + 1)
            normal[a:b] = False
        peak_step = az.max(axis=1)
        n_norm += int(normal.sum())
        n_ge3 += int((peak_step[normal] >= 3).sum())
        n_clip += int((peak_step[normal] >= Z_CLIP - 1e-3).sum())
        hn = has & normal[:, None]
        role_n += hn.sum(axis=0)
        role_ge3 += ((az >= 3) & hn).sum(axis=0)
        # windows ending at stride boundaries, all 30 steps normal
        ends = np.arange(WINDOW_STEPS - 1, steps, 3)
        cs = np.r_[0, np.cumsum(~normal)]
        ok = (cs[ends + 1] - cs[ends + 1 - WINDOW_STEPS]) == 0
        ends = ends[ok]
        if len(ends) > NORMAL_WINDOW_SAMPLE // len(grid):
            ends = rng.choice(ends, NORMAL_WINDOW_SAMPLE // len(grid), replace=False)
        for e in ends:
            w = z[e - WINDOW_STEPS + 1:e + 1]
            norm_w_peak.append(float(np.abs(w).max()))
            norm_w_size.append(float(np.linalg.norm(w)))
        for f in faults:
            if f["service"] != svc or f.get("lookalike"):
                continue
            e = (f["start"] + ALERT_DELAY_S - t0) // STEP_S
            if not (lo <= e < hi) or e < WINDOW_STEPS - 1:
                continue
            w = z[e - WINDOW_STEPS + 1:e + 1]
            if not has[e - WINDOW_STEPS + 1:e + 1].any():
                continue
            f_peak.append(float(np.abs(w).max()))
            f_size.append(float(np.linalg.norm(w)))
            a, b = (f["start"] - t0) // STEP_S, min(steps, (f["end"] - t0) // STEP_S + 1)
            f_reach.append(bool(az[a:b].max() >= 3) if b > a else False)
    return {
        "normal_steps": n_norm,
        "normal_step_ge3": n_ge3 / max(n_norm, 1),
        "normal_step_at_clip": n_clip / max(n_norm, 1),
        "normal_step_ge3_by_role": {r: (float(role_ge3[i] / role_n[i]) if role_n[i] else None)
                                    for i, r in enumerate(ROLES)},
        "normal_windows": len(norm_w_peak),
        "normal_window_ge3": float(np.mean(np.array(norm_w_peak) >= 3)) if norm_w_peak else None,
        "faults": len(f_peak),
        "fault_alert_window_ge3": float(np.mean(np.array(f_peak) >= 3)) if f_peak else None,
        "fault_reaches_3": float(np.mean(f_reach)) if f_reach else None,
        "fault_alert_peak_median": float(np.median(f_peak)) if f_peak else None,
        "auroc_size": float(auroc(f_size, norm_w_size)) if f_peak and norm_w_size else None,
        "auroc_peak": float(auroc(f_peak, norm_w_peak)) if f_peak and norm_w_peak else None,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", required=True)
    ap.add_argument("--split", choices=list(SPLITS), required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--modes", default=",".join(BASELINE_MODES))
    a = ap.parse_args()
    out = {}
    for kind, lo, hi in SPLITS[a.split]:
        meta, grid = load(Path(a.cache), kind)
        name = kind if (lo, hi) == (0, None) else f"{kind} days {lo}-{hi if hi is not None else meta['steps'] * STEP_S // DAY_S}"
        out[name] = {}
        for mode in a.modes.split(","):
            r = probe(meta, grid, lo, hi, mode, np.random.default_rng(0))
            out[name][mode] = r
            print(f"{name:28s} {mode:14s} normal step>=3 {r['normal_step_ge3']:.3f} clip {r['normal_step_at_clip']:.3f} "
                  f"window>=3 {r['normal_window_ge3']:.3f} | faults {r['faults']} alert>=3 {r['fault_alert_window_ge3']:.2f} "
                  f"reach3 {r['fault_reaches_3']:.2f} | AUROC size {r['auroc_size']:.3f} peak {r['auroc_peak']:.3f}",
                  flush=True)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
