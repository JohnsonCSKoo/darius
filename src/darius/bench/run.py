"""Run the full benchmark and write results/report.md + results/results.json."""

from __future__ import annotations

import json
import platform
import shutil
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from ..config import DAY_S, STEP_S, STRIDE_S, EngineConfig
from ..query import QueryWindow, rank_incidents, score_library, search_windows
from ..segments import ExactSegment
from ..sim import FAULT_TYPES, simulate
from ..store import Incident, Store
from .baselines import DtwBaseline, JaccardBaseline, MassBaseline, MinHashBaseline
from .data import Prepared, prepare

PAD = EngineConfig().incident_pad_s


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------------------- queries

def build_queries(P: Prepared) -> list[dict]:
    qs = []
    for inc in P.ds.incidents:
        qs.append({"kind": "incident", "service": inc["service"], "ts": inc["alert_ts"], "type": inc["type"],
                   "id": inc["id"], "variant": inc["variant"],
                   "exclude": (inc["service"], inc["start"] - PAD, inc["alert_ts"])})
    for c in P.ds.confounders:
        qs.append({"kind": c["kind"], "service": c["service"], "ts": c["ts"], "type": None, "id": None,
                   "variant": None, "exclude": (c["service"], c["ts"] - 3600, c["ts"])})
    for q in qs:
        q["row"] = P.row_of(q["ts"])
        q["wts"] = int(P.ts[q["service"]][q["row"]])
    return qs


def query_windows(P: Prepared, q: dict, n: int) -> list[QueryWindow]:
    svc, row = q["service"], q["row"]
    return [QueryWindow(int(P.ts[svc][row - i]), P.M[svc][row - i], P.L[svc][row - i]) for i in range(n)]


# ---------------------------------------------------------------------------- methods

def darius_library(library, cfg: EngineConfig, n_windows: int):
    """Product path for labelled incidents: exact scan of the incident library."""
    def run(P, q):
        res = score_library(library, query_windows(P, q, n_windows), cfg, q["wts"], q["exclude"])
        return {k: v[0] for k, v in res.items()}
    return run


def darius_history(containers, cfg: EngineConfig, n_windows: int, rerank: bool = True):
    """History-only path: top windows from the store, mapped to incidents by time."""
    all_inc = None

    def run(P, q):
        nonlocal all_inc
        if all_inc is None:
            all_inc = _incidents(P)
        hits = search_windows(containers, query_windows(P, q, n_windows), cfg, q["wts"], q["exclude"], rerank)
        return {k: sc for k, sc, _, _ in rank_incidents(hits, all_inc, PAD)}
    return run


def soft_floor_variant(P: Prepared, m_floor: float = 25.0, l_floor: float = 3.0) -> Prepared:
    """Same data with soft normalisation v / max(|v|, floor) instead of plain L2 (ablation)."""
    import dataclasses

    def soft(unit, norm, floor):
        return (unit * np.minimum(1.0, norm / floor)[:, None]).astype(np.float32)
    return dataclasses.replace(P, M={s: soft(P.M[s], P.M_norm[s], m_floor) for s in P.M},
                               L={s: soft(P.L[s], P.L_norm[s], l_floor) for s in P.L})


def on(P2: Prepared, fn):
    return lambda P, q: fn(P2, q)


def baseline_scores(b):
    def run(P, q):
        return b.incident_scores(q["service"], q["wts"], q["wts"], q["exclude"])
    return run


def build_library(P: Prepared) -> ExactSegment:
    ts, M, L, pk, svc, ids = [], [], [], [], [], []
    for inc in P.ds.incidents:
        s = inc["service"]
        rows = np.flatnonzero((P.ts[s] >= inc["start"]) & (P.ts[s] <= inc["end"] + PAD))
        ts.append(P.ts[s][rows]); M.append(P.M[s][rows]); L.append(P.L[s][rows]); pk.append(P.peak[s][rows])
        svc.append(np.full(len(rows), s, dtype=object)); ids.append(np.full(len(rows), inc["id"], dtype=object))
    return ExactSegment(np.concatenate(ts), np.concatenate(M), np.concatenate(L), np.concatenate(pk),
                        services=np.concatenate(svc), incident=np.concatenate(ids))


# ---------------------------------------------------------------------------- scoring

def _incidents(P: Prepared, types=None) -> list[Incident]:
    return [Incident(i["id"], i["service"], i["start"], i["end"], tags={"type": i["type"]})
            for i in P.ds.incidents if types is None or i["type"] in types]


def auroc(pos, neg) -> float:
    pos, neg = np.asarray(pos, float), np.asarray(neg, float)
    if not len(pos) or not len(neg):
        return float("nan")
    allv = np.concatenate([pos, neg])
    order = allv.argsort(kind="mergesort")
    ranks = np.empty(len(allv)); ranks[order] = np.arange(1, len(allv) + 1)
    for v in np.unique(allv):                         # average ranks for ties
        idx = allv == v
        ranks[idx] = ranks[idx].mean()
    return float((ranks[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def score_method(P: Prepared, queries, hits: list[dict]) -> dict:
    type_of = {i["id"]: i["type"] for i in P.ds.incidents}
    all_inc = _incidents(P)

    def known(q, incs):
        return [i for i in incs if i.end <= q["wts"]]

    def ranked(q, h, incs):
        ok = {i.id for i in known(q, incs)}
        return sorted(((k, v) for k, v in h.items() if k in ok), key=lambda kv: -kv[1])

    rec = {1: [], 3: [], 5: []}; mrr = []; rec_svc5 = []; rec_b5 = []
    known_best, conf_best = [], defaultdict(list)
    for q, h in zip(queries, hits):
        r = ranked(q, h, all_inc)
        best = r[0][1] if r else -1e9
        if q["kind"] != "incident":
            conf_best[q["kind"]].append(best)
            continue
        prior = [i for i in known(q, all_inc) if i.tags["type"] == q["type"]]
        if not prior:
            continue
        known_best.append(best)
        rel = [type_of[x[0]] == q["type"] for x in r]
        first = next((k for k, v in enumerate(rel) if v), None)
        for k in rec:
            rec[k].append(first is not None and first < k)
        mrr.append(0 if first is None else 1 / (first + 1))
        if q["variant"] == "B":
            rec_b5.append(first is not None and first < 5)
        if any(i.service == q["service"] for i in prior):
            relsvc = [type_of[x[0]] == q["type"] and any(i.id == x[0] and i.service == q["service"] for i in all_inc)
                      for x in r]
            f2 = next((k for k, v in enumerate(relsvc) if v), None)
            rec_svc5.append(f2 is not None and f2 < 5)

    # open set: hold out 2 fault types at a time
    known_s, novel_s = [], []
    tau = float(np.percentile(known_best, 10)) if known_best else float("nan")
    for f in range(len(FAULT_TYPES) // 2):
        held = set(FAULT_TYPES[2 * f: 2 * f + 2])
        incs = [i for i in all_inc if i.tags["type"] not in held]
        for q, h in zip(queries, hits):
            if q["kind"] != "incident":
                continue
            r = ranked(q, h, incs)
            best = r[0][1] if r else -1e9
            if q["type"] in held:
                novel_s.append(best)
            elif any(i.tags["type"] == q["type"] for i in known(q, incs)):
                known_s.append(best)
    out = {
        "queries": len(known_best),
        "recall@1": float(np.mean(rec[1])), "recall@3": float(np.mean(rec[3])), "recall@5": float(np.mean(rec[5])),
        "mrr": float(np.mean(mrr)),
        "recall@5_same_service": float(np.mean(rec_svc5)) if rec_svc5 else float("nan"),
        "recall@5_reworded_logs": float(np.mean(rec_b5)) if rec_b5 else float("nan"),
        "open_set_auroc": auroc(known_s, novel_s),
        "tau_p10": tau,
        "novel_match_rate@tau": float(np.mean(np.array(novel_s) >= tau)) if novel_s else float("nan"),
    }
    for kind, v in conf_best.items():
        out[f"false_match_rate_{kind}@tau"] = float(np.mean(np.array(v) >= tau))
    allc = [x for v in conf_best.values() for x in v]
    out["false_match_rate@tau"] = float(np.mean(np.array(allc) >= tau)) if allc else float("nan")
    return out


def run_method(name, fn, P, queries):
    t0 = time.perf_counter()
    hits, lat = [], []
    for q in queries:
        a = time.perf_counter()
        hits.append(fn(P, q))
        lat.append(time.perf_counter() - a)
    res = score_method(P, queries, hits)
    res["query_ms_p50"] = float(np.percentile(lat, 50) * 1000)
    res["query_ms_p99"] = float(np.percentile(lat, 99) * 1000)
    log(f"{name}: R@5={res['recall@5']:.3f} MRR={res['mrr']:.3f} AUROC={res['open_set_auroc']:.3f} "
        f"FMR={res['false_match_rate@tau']:.3f} p50={res['query_ms_p50']:.1f}ms ({time.perf_counter() - t0:.0f}s)")
    return res


# ---------------------------------------------------------------------------- stores

def exact_containers(P: Prepared) -> list:
    return [ExactSegment(P.ts[s], P.M[s], P.L[s], P.peak[s], service=s) for s in P.ds.services]


def build_tiered_store(P: Prepared, root: Path, cfg: EngineConfig) -> tuple[Store, dict]:
    store = Store(root, cfg)
    store.incidents = {i.id: i for i in _incidents(P)}      # labelled before compaction; library not used
    t0 = time.perf_counter()
    for s in P.ds.services:
        for t, m, l, p in zip(P.ts[s], P.M[s], P.L[s], P.peak[s]):
            store.add_window(s, int(t), m, l, float(p))
    end = int(P.ts[P.ds.services[0]][-1]) + STRIDE_S
    store.seal(end)
    t_seal = time.perf_counter() - t0
    before = store.stats()
    t0 = time.perf_counter()
    comp = store.compact(end)
    t_comp = time.perf_counter() - t0
    after = store.stats()
    return store, {"seal_s": t_seal, "compact_s": t_comp, "before_compaction": before,
                   "after_compaction": after, **comp}


# ---------------------------------------------------------------------------- ablations

def index_ablation(P: Prepared, n_queries: int = 300, seed: int = 0) -> list[dict]:
    """Window-level nearest-neighbour fidelity and cost of index choices on metric vectors."""
    import faiss
    from ..rabitq import RaBitQIndex, random_rotation

    faiss.omp_set_num_threads(1)
    X = np.concatenate([P.M[s] for s in P.ds.services]).astype(np.float32)
    X16 = X.astype(np.float16)
    N, D = X.shape
    rng = np.random.default_rng(seed)
    # Queries are windows from inside incidents (what an alert searches with). Random
    # history windows are mostly noise, whose top-10 is close to a tie and says little.
    pk = np.concatenate([P.peak[s] for s in P.ds.services])
    pool = np.flatnonzero(pk >= 4.0)
    Q = X[rng.choice(pool, min(n_queries, len(pool)), replace=False)].copy()
    truth = [set(np.argpartition(-(X @ q), 10)[:10]) for q in Q]
    out = []

    def rerank(cands, q, k=10):
        cands = cands[cands >= 0]
        return cands[np.argsort(-(X16[cands].astype(np.float32) @ q))[:k]]

    def measure(name, build, search, ram_bytes, note=""):
        t0 = time.perf_counter(); obj = build(); tb = time.perf_counter() - t0
        lat, rec = [], []
        for q, tr in zip(Q, truth):
            a = time.perf_counter(); got = search(obj, q); lat.append(time.perf_counter() - a)
            rec.append(len(tr & set(np.asarray(got).tolist())) / 10)
        row = {"index": name, "recall@10": float(np.mean(rec)), "ram_bytes_per_vector": ram_bytes(obj) / N,
               "build_s": tb, "query_ms_p50": float(np.percentile(lat, 50) * 1000),
               "query_ms_p99": float(np.percentile(lat, 99) * 1000), "note": note}
        log(f"  {name}: recall@10={row['recall@10']:.3f} {row['ram_bytes_per_vector']:.0f} B/vec "
            f"p50={row['query_ms_p50']:.2f}ms build={tb:.1f}s")
        out.append(row)

    measure("exact float32 (numpy)", lambda: X, lambda o, q: np.argpartition(-(o @ q), 10)[:10], lambda o: o.nbytes)
    rot = random_rotation(D, 7)
    nlist = 256

    def build_ours():
        idx, order = RaBitQIndex.build(X, rot, nlist=nlist, seed=1)
        return idx, order.astype(np.uint32)
    measure(f"darius IVF{nlist}-RaBitQ nprobe32 + fp16 rerank100", build_ours,
            lambda o, q: rerank(o[1][o[0].search(q, 100, 32)[0]].astype(np.int64), q),
            lambda o: o[0].ram_bytes() + o[1].nbytes, "fp16 rerank vectors on disk (512 B/vec)")
    measure(f"darius IVF{nlist}-RaBitQ nprobe32, no rerank", build_ours,
            lambda o, q: o[1][o[0].search(q, 10, 32)[0]].astype(np.int64),
            lambda o: o[0].ram_bytes() + o[1].nbytes)

    def faiss_rbq():
        i = faiss.IndexRaBitQ(D, faiss.METRIC_L2); i.train(X); i.add(X); return i
    measure("faiss IndexRaBitQ (flat) + fp16 rerank100", faiss_rbq,
            lambda o, q: rerank(o.search(q[None], 100)[1][0], q),
            lambda o: len(faiss.serialize_index(o)), "fp16 rerank vectors on disk")

    def faiss_ivfrbq():
        qz = faiss.IndexFlatL2(D)
        i = faiss.IndexIVFRaBitQ(qz, D, nlist, faiss.METRIC_L2); i.train(X); i.add(X); i.nprobe = 32
        return i
    measure(f"faiss IndexIVFRaBitQ{nlist} nprobe32 + fp16 rerank100", faiss_ivfrbq,
            lambda o, q: rerank(o.search(q[None], 100)[1][0], q),
            lambda o: len(faiss.serialize_index(o)), "fp16 rerank vectors on disk")

    def faiss_hnsw():
        i = faiss.IndexHNSWFlat(D, 16, faiss.METRIC_INNER_PRODUCT)
        i.hnsw.efConstruction = 80; i.add(X); i.hnsw.efSearch = 64; return i
    measure("faiss HNSW M16 float32 (ef64)", faiss_hnsw, lambda o, q: o.search(q[None], 10)[1][0],
            lambda o: len(faiss.serialize_index(o)))

    def faiss_hnsw_sq():
        i = faiss.IndexHNSWSQ(D, faiss.ScalarQuantizer.QT_8bit, 16, faiss.METRIC_INNER_PRODUCT)
        i.hnsw.efConstruction = 80; i.train(X); i.add(X); i.hnsw.efSearch = 64; return i
    measure("faiss HNSW M16 SQ8 (ef64) + fp16 rerank", faiss_hnsw_sq,
            lambda o, q: rerank(o.search(q[None], 50)[1][0], q), lambda o: len(faiss.serialize_index(o)))
    graph = [r for r in out if r["index"].startswith("faiss HNSW M16 float32")][0]
    graph["note"] = f"graph alone ~{graph['ram_bytes_per_vector'] - 4 * D:.0f} B/vec on top of {4 * D} B of vectors"
    return out


def fanout(P: Prepared, store: Store, cfg: EngineConfig, queries, root: Path, sizes=(7, 30, 90, 140)) -> list[dict]:
    """Query latency as the number of searched segments grows (daily segments)."""
    from ..segments import RaBitQSegment
    daily = []
    for s in P.ds.services:
        days = (P.ts[s] - P.ds.ts0) // DAY_S
        for d in np.unique(days):
            sel = days == d
            daily.append(RaBitQSegment.build(root / f"{s}-{d}", s, "day", P.ts[s][sel], P.M[s][sel], P.L[s][sel],
                                             P.peak[s][sel], seed=cfg.seed))
    inc_q = [q for q in queries if q["kind"] == "incident"][:60]
    out = []
    for S in sizes:
        if S > len(daily):
            continue
        segs = daily[:S]
        for nwin in (1, 3):
            lat = []
            for q in inc_q:
                wins = query_windows(P, q, nwin)
                a = time.perf_counter()
                search_windows(segs, wins, cfg, None, None)
                lat.append(time.perf_counter() - a)
            row = {"segments": S, "windows_searched": int(sum(len(x) for x in segs)), "query_windows": nwin,
                   "ms_p50": float(np.percentile(lat, 50) * 1000), "ms_p99": float(np.percentile(lat, 99) * 1000)}
            log(f"  fan-out S={S} q={nwin}: p50={row['ms_p50']:.1f}ms p99={row['ms_p99']:.1f}ms")
            out.append(row)
    for s in daily:
        s.close()
    return out


def streaming_throughput(P: Prepared, minutes: int = 360) -> dict:
    from ..engine import Engine
    from ..config import ROLES
    svc = P.ds.services[0]
    tmp = Path(tempfile.mkdtemp(prefix="darius-stream-"))
    try:
        eng = Engine(tmp, EngineConfig())
        steps = minutes * 6
        start_step = 2 * 8640
        logs_by_step = defaultdict(list)
        for st, line in P.ds.logs[svc]:
            if start_step <= st < start_step + steps:
                logs_by_step[st].append(line)
        m = P.ds.metrics[svc]
        a = time.perf_counter()
        for i in range(start_step, start_step + steps):
            ts = P.ds.step_ts(i)
            eng.ingest_metrics(svc, ts, dict(zip(ROLES, m[i].tolist())))
            if logs_by_step[i]:
                eng.ingest_logs(svc, ts, logs_by_step[i])
        dt_ = time.perf_counter() - a
        n_lines = sum(len(v) for v in logs_by_step.values())
        return {"steps": steps, "seconds": dt_, "steps_per_s": steps / dt_, "log_lines": n_lines,
                "service_equivalents_realtime": (steps / dt_) * STEP_S}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------- main

def main(days=14, services=10, per_type=10, seed=42, out="results", skip_index=False):
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    cfg = EngineConfig()
    results = {"config": {"days": days, "services": services, "per_type": per_type, "seed": seed,
                          "engine": {k: v for k, v in vars(cfg).items() if k != "extra"},
                          "python": platform.python_version(), "machine": platform.processor() or platform.machine()}}
    log(f"simulating {services} services x {days} days, {per_type} occurrences x {len(FAULT_TYPES)} fault types")
    t0 = time.perf_counter()
    ds = simulate(days=days, n_services=services, per_type=per_type, seed=seed)
    results["simulate_s"] = time.perf_counter() - t0
    log("featurizing")
    P = prepare(ds)
    results["featurize"] = {**P.timings, "windows": P.n_windows, "templates": len(P.templates),
                            "windows_per_s_metrics": P.n_windows / P.timings["metric_vectors_s"],
                            "lines_per_s_drain3": P.timings["log_lines"] / P.timings["drain3_s"]}
    log(f"  {P.n_windows} windows, {P.timings['log_lines']} log lines, {len(P.templates)} templates")
    queries = build_queries(P)
    results["queries"] = {"incident": sum(q["kind"] == "incident" for q in queries),
                          "confounder": sum(q["kind"] != "incident" for q in queries)}

    tmp = Path(tempfile.mkdtemp(prefix="darius-bench-"))
    try:
        log("building tiered store")
        store, store_stats = build_tiered_store(P, tmp / "store", cfg)
        results["store"] = store_stats
        tiered = store.searchables()

        exact = exact_containers(P)
        lib = build_library(P)
        methods = {
            "darius (fused, temporal)": darius_library(lib, cfg, 3),
            "darius single window": darius_library(lib, cfg, 1),
            "darius metrics only": darius_library(lib, EngineConfig(w_metrics=1.0), 3),
            "darius logs only": darius_library(lib, EngineConfig(w_metrics=0.0), 3),
        }
        P_soft = soft_floor_variant(P)
        methods["darius, soft norm floor (25 / 3)"] = on(P_soft, darius_library(build_library(P_soft), cfg, 3))
        log("building baselines")
        methods["MASS (matrix profile)"] = baseline_scores(MassBaseline(P, ds.incidents, PAD))
        methods["Template-set Jaccard"] = baseline_scores(JaccardBaseline(P, ds.incidents, PAD))
        methods["MinHash LSH"] = baseline_scores(MinHashBaseline(P, ds.incidents, PAD))
        methods["DTW-kNN"] = baseline_scores(DtwBaseline(P, ds.incidents, PAD))
        results["methods"] = {}
        for name, fn in methods.items():
            results["methods"][name] = run_method(name, fn, P, queries)

        log("history-only retrieval: compression effect")
        history = {
            "exact float32": darius_history(exact, cfg, 3),
            "tiered IVF-RaBitQ + fp16 rerank": darius_history(tiered, cfg, 3),
        }
        results["history_only"] = {n: run_method(f"history: {n}", fn, P, queries) for n, fn in history.items()}

        log("fusion weight sweep")
        results["weight_sweep"] = {}
        for w in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
            r = run_method(f"w_metrics={w}", darius_library(lib, EngineConfig(w_metrics=w), 3), P, queries)
            results["weight_sweep"][str(w)] = r

        log("fan-out latency")
        results["fanout"] = fanout(P, store, cfg, queries, tmp / "fanout")
        for v in store.segments.values():
            for s in v:
                s.close()
        if not skip_index:
            log("index ablation")
            results["index_ablation"] = index_ablation(P)
        log("streaming ingest throughput")
        results["streaming"] = streaming_throughput(P)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    (out / "results.json").write_text(json.dumps(results, indent=1, default=float))
    from .report import write_report
    write_report(results, out / "report.md")
    log(f"wrote {out / 'report.md'}")
    return results


if __name__ == "__main__":
    main()
