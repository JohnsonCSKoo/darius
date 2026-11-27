"""v0.7 (e): where GAIA query time goes, and whether more scan threads help (exact change).

    python scripts/v07_latency.py C:/projects/darius-data/cache/gaia C:/projects/darius-data/latency-gaia

The first run ingests the whole recording (baseline shift, v0.7 defaults), labels every
fault, measures the library's LOO R@1 (novelty_mode "auto"), and saves the store plus each
service's query windows in <store dir>, so later runs skip the ~20 min ingest. Then it
times find_matches on every service (20 rounds) at each scan-thread count, checks that the
full results are identical to <store dir>/ref.json (written by the first run, so a code
change can be checked against the code before it), and profiles three rounds.

    python scripts/v07_latency.py <cache> <store dir> [threads, e.g. 4 or 1,2,4,8]
Measure on an idle machine.
"""
import cProfile
import io
import json
import pickle
import pstats
import sys
import time
from pathlib import Path

import numpy as np

from darius import rabitq
from darius.bench.recordings import GridRecording
from darius.config import EngineConfig
from darius.engine import Engine, library_recall
from darius.query import find_matches
from darius.store import Incident, Store

THREADS = (1, 2, 4, 6, 8, 12, 16)
ROUNDS = 20


def build(cache: Path, root: Path, cfg: EngineConfig):
    rec = GridRecording.load(cache)
    eng = Engine(root, cfg)
    eng._recalibrate_async = lambda: None
    t = time.time()
    for ts, svc, samples, lines in rec.stream():
        eng.ingest_batch(svc, samples, lines)
    ingest_s = time.time() - t
    for f in rec.faults:
        if not f.lookalike and f.end + 600 < rec.t1:
            eng.label(Incident(f.id, f.service, f.start, f.end, title=f.kind), calibrate=False)
    r1, n = library_recall(eng.store, cfg)
    q = {}
    for s in rec.services:
        st = eng.state.get(s)
        if st is None or not st.recent:
            continue
        wins = list(st.recent)[: cfg.temporal_windows]
        now = wins[0].ts
        q[s] = (wins, now - cfg.extra.get("recent_exclude_s", 900), (s, now - cfg.extra.get("self_exclude_s", 6 * 3600), now))
    eng.store.checkpoint(hot=True)
    (root / "probe.pkl").write_bytes(pickle.dumps({"queries": q, "library_r1": r1, "library_r1_incidents": n,
                                                   "ingest_s": ingest_s, "recording": rec.name}))


def set_threads(n: int):
    import numba
    rabitq._SCAN_THREADS = n
    numba.set_num_threads(n)


def run_round(store, q, cfg):
    lat, res = [], {}
    for s, (wins, ts_max, excl) in q.items():
        t0 = time.perf_counter()
        r = find_matches(store, s, wins, cfg, ts_max=ts_max, exclude=excl)
        lat.append((time.perf_counter() - t0) * 1000)
        res[s] = json.loads(json.dumps(r, default=float))
    return lat, res


def main(cache: str, root: str, threads=THREADS):
    cfg = EngineConfig()
    root = Path(root)
    if not (root / "probe.pkl").exists():
        root.mkdir(parents=True, exist_ok=True)
        build(Path(cache), root, cfg)
    p = pickle.loads((root / "probe.pkl").read_bytes())
    store = Store(root, cfg)
    store.library_r1 = p["library_r1"]
    q = p["queries"]
    set_threads(4)
    for _ in range(2):
        _, first = run_round(store, q, cfg)                # warm-up (JIT, view build, caches)
    rf = root / "ref.json"
    if not rf.exists():
        rf.write_text(json.dumps(first))
    ref = json.loads(rf.read_text())
    out = {"recording": p["recording"], "ingest_s": p["ingest_s"], "library_r1": p["library_r1"],
           "novelty_mode": cfg.novelty_mode, "services": len(q), "rounds": ROUNDS, **store.stats(), "threads": {}}
    for n in threads:
        set_threads(n)
        run_round(store, q, cfg)
        lat, same = [], True
        for _ in range(ROUNDS):
            l, r = run_round(store, q, cfg)
            lat += l
            same &= r == ref
        out["threads"][n] = {"p50_ms": float(np.percentile(lat, 50)), "p99_ms": float(np.percentile(lat, 99)),
                             "identical_to_ref": bool(same)}
        print(n, out["threads"][n], flush=True)
    set_threads(4)
    pr = cProfile.Profile()
    pr.enable()
    for _ in range(3):
        run_round(store, q, cfg)
    pr.disable()
    buf = io.StringIO()
    pstats.Stats(pr, stream=buf).sort_stats("cumulative").print_stats(30)
    (root / "profile.txt").write_text(buf.getvalue())
    print(buf.getvalue()[:6000])
    print(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], tuple(int(x) for x in sys.argv[3].split(",")) if len(sys.argv) > 3 else THREADS)
