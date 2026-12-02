"""v0.8: structural facts used to fix constants before any v0.8 replay (no queries, no scores).

    python scripts/v08_structure.py <cache root> <kind> [<kind> ...]

Per recording:
  live roles  in each alert window (fault start + 240 s on the fault's service): roles with
              any |z| > LIVE_EPS over the window's 30 steps. Dead roles z-score to exactly 0
              (missing steps are zero-filled; a constant equals its own median).
  dead slots  per component, the latency/error slots that are missing or constant on its
              first recorded day (bench.traces.dead_slots), for experiment (b).
Writes results/v08/structure-<kind>.json.
"""
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from darius.bench.recordings import load_or_build
from darius.bench.scratch import scratch_engine
from darius.config import EngineConfig, ROLES
from darius.rerank import live_roles

ROOT = Path(__file__).resolve().parents[1]


def main(cache_root: str, kinds):
    from darius.bench.traces import SOURCES, applies_to, dead_slots
    for kind in kinds:
        rec = load_or_build(kind, None, Path(cache_root) / kind)
        with scratch_engine("darius-v08s-", EngineConfig()) as eng:
            eng._recalibrate_async = lambda: None
            alerts = sorted((f.start + 240, f.service, f.kind) for f in rec.faults if not f.lookalike)
            live, per_kind = [], {}
            i = 0
            for ts, svc, samples, lines in rec.stream():
                while i < len(alerts) and alerts[i][0] <= ts:
                    t, s, k = alerts[i]
                    z = eng.store.z_window(s, t - t % 10)
                    if z is not None:
                        n = live_roles(z)
                        live.append(n)
                        per_kind.setdefault(k, []).append(n)
                    i += 1
                eng.ingest_batch(svc, samples, lines)
        out = {"kind": kind, "alerts": len(live), "live_roles_hist": dict(sorted(Counter(live).items())),
               "live_roles_by_fault_type": {k: dict(sorted(Counter(v).items())) for k, v in per_kind.items()}}
        if kind in SOURCES:
            ds = {c: dead_slots(rec, c) for c in rec.services if applies_to(kind, c)}
            out["dead_slots"] = {c: v for c, v in ds.items() if v}
            out["dead_slot_counts"] = dict(Counter(s for v in ds.values() for s in v))
            out["components_checked"] = len(ds)
        (ROOT / "results" / "v08").mkdir(parents=True, exist_ok=True)
        (ROOT / "results" / "v08" / f"structure-{kind}.json").write_text(json.dumps(out, indent=1))
        print(json.dumps({k: v for k, v in out.items() if k != "dead_slots"}), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
