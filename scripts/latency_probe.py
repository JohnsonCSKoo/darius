"""Query latency on a full replayed store, measured alone (the replay benchmark runs many
replays in parallel, so its own latency numbers are inflated by CPU contention).

    python scripts/latency_probe.py C:/projects/darius-data/cache/gaia [days]

Ingests the recording (no queries, no calibration), labels every fault, then times
engine.query on every service at the end of the recording.
"""
import json
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from darius.bench.recordings import GridRecording
from darius.engine import Engine
from darius.store import Incident


def main(cache: str, days: float | None = None):
    rec = GridRecording.load(Path(cache))
    eng = Engine(Path(tempfile.mkdtemp(prefix="darius-latency-")))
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
    for s in rec.services:                       # warm-up: JIT, caches
        eng.query(s)
    lat = []
    for _ in range(20):
        for s in rec.services:
            t0 = time.perf_counter()
            eng.query(s)
            lat.append((time.perf_counter() - t0) * 1000)
    st = eng.store.stats()
    out = {"recording": rec.name, "days": (t_end - rec.t0) / 86400, "ingest_s": ingest_s,
           "queries": len(lat), "p50_ms": float(np.percentile(lat, 50)), "p99_ms": float(np.percentile(lat, 99)),
           "segment_windows": st["segment_windows"], "segments": st["segments"],
           "library_windows": st["library_windows"], "incidents": st["incidents"]}
    print(json.dumps(out))
    return out


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else None)
