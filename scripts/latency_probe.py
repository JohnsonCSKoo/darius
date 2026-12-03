"""Query latency on a full replayed store, measured alone (the replay benchmark runs many
replays in parallel, so its own latency numbers are inflated by CPU contention).

    python scripts/latency_probe.py C:/projects/darius-data/cache/gaia [days] [off|last_hour]

Ingests the recording (no queries, no calibration), labels every fault, then times
engine.query on every service at the end of the recording. With last_hour the store also
keeps the raw step values, and the default and the last-hour view are timed interleaved,
so both see the same caches.
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

from dataclasses import replace

from darius.bench.recordings import GridRecording
from darius.bench.scratch import scratch_engine
from darius.config import EngineConfig
from darius.store import Incident


def main(cache: str, days: float | None = None, second_view: str = "off"):
    rec = GridRecording.load(Path(cache))
    cfg = EngineConfig(second_view=second_view)
    with scratch_engine("darius-latency-", cfg) as eng:
        eng._recalibrate_async = lambda: None
        t_end = rec.t1 if days is None else rec.t0 + int(days * 86400)
        t = time.time()
        for ts, svc, samples, lines in rec.stream():
            if ts >= t_end:
                break
            eng.ingest_batch(svc, samples, lines)
        ingest_s = time.time() - t
        for f in rec.faults:
            if not f.lookalike and f.end + 600 < t_end:
                eng.label(Incident(f.id, f.service, f.start, f.end, title=f.kind), calibrate=False)
        settings = {"default": replace(cfg, second_view="off", extra=dict(cfg.extra))}
        if second_view != "off":
            # a quiet window would fall back and skip the work: time the view itself, the worst case
            settings["last-hour view"] = replace(cfg, extra={**cfg.extra, "second_view_fallback": False})
        for s in rec.services:                       # warm-up: JIT, caches
            for c in settings.values():
                eng.query(s, cfg=c)
        lat, used = {n: [] for n in settings}, {n: 0 for n in settings}
        for _ in range(20):
            for s in rec.services:
                for n, c in settings.items():
                    t0 = time.perf_counter()
                    res = eng.query(s, cfg=c)
                    lat[n].append((time.perf_counter() - t0) * 1000)
                    used[n] += res["second_view"] == "used"
        st = eng.store.stats()
        out = {"recording": rec.name, "days": (t_end - rec.t0) / 86400, "ingest_s": ingest_s, "store_second_view": second_view,
               "queries": len(lat["default"]), "queries_using_the_view": used.get("last-hour view", 0),
               **{f"{n} p50_ms": float(np.percentile(v, 50)) for n, v in lat.items()},
               **{f"{n} p99_ms": float(np.percentile(v, 99)) for n, v in lat.items()},
               "segment_windows": st["segment_windows"], "segments": st["segments"],
               "library_windows": st["library_windows"], "incidents": st["incidents"],
               "segment_ram_bytes_per_window": st["segment_ram_bytes_per_window"],
               "library_ram_bytes_per_window": st["library_ram_bytes_per_window"],
               "ring_ram_bytes_per_service": max((s.raw.v.nbytes for s in eng.state.values() if s.raw is not None), default=0),
               "raw_disk_bytes": st["raw_disk_bytes"], "segment_disk_bytes": st["segment_disk_bytes"],
               "zseries_disk_bytes": st["zseries_disk_bytes"]}
    print(json.dumps(out))
    return out


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] != "-" else None,
         sys.argv[3] if len(sys.argv) > 3 else "off")
