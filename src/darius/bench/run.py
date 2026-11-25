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

from ..config import DAY_S, STEP_S, STRIDE_S, V02_SCORING, EngineConfig
from ..query import QueryWindow, background_score, contrast, rank_incidents, score_library, search_windows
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
    """Newest first. Window 0 also carries its raw z window and size (v0.3 reranker / magnitude)."""
    svc, row = q["service"], q["row"]
    out = [QueryWindow(int(P.ts[svc][row - i]), P.M[svc][row - i], P.L[svc][row - i]) for i in range(n)]
    out[0].z = zwin_at(P, svc, int(P.end_idx[row]))
    out[0].size = float(P.M_norm[svc][row])
    return out


def zwin_at(P: Prepared, svc: str, end_step: int) -> np.ndarray:
    from ..rerank import z_window
    w = z_window(P.z[svc], end_step)
    return w if w is not None else np.zeros((30, P.z[svc].shape[1]), np.float32)


# ---------------------------------------------------------------------------- methods

def darius_library(library, cfg: EngineConfig, n_windows: int):
    """Product path for labelled incidents: exact scan of the incident library."""
    def run(P, q):
        res = score_library(library, query_windows(P, q, n_windows), cfg, q["wts"], q["exclude"])
        return {k: v[0] for k, v in res.items()}
    return run


def darius_history(containers, cfg: EngineConfig, n_windows: int):
    """History-only path: top windows from the store, mapped to incidents by time."""
    all_inc = None

    def run(P, q):
        nonlocal all_inc
        if all_inc is None:
            all_inc = _incidents(P)
        hits = search_windows(containers, query_windows(P, q, n_windows), cfg, q["wts"], q["exclude"])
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
    ts, M, L, pk, svc, ids, zw, mn = [], [], [], [], [], [], [], []
    for inc in P.ds.incidents:
        s = inc["service"]
        rows = np.flatnonzero((P.ts[s] >= inc["start"]) & (P.ts[s] <= inc["end"] + PAD))
        ts.append(P.ts[s][rows]); M.append(P.M[s][rows]); L.append(P.L[s][rows]); pk.append(P.peak[s][rows])
        svc.append(np.full(len(rows), s, dtype=object)); ids.append(np.full(len(rows), inc["id"], dtype=object))
        zw.append(np.stack([zwin_at(P, s, int(e)) for e in P.end_idx[rows]]) if len(rows) else
                  np.zeros((0, 30, P.z[s].shape[1]), np.float32))
        mn.append(P.M_norm[s][rows])
    return ExactSegment(np.concatenate(ts), np.concatenate(M), np.concatenate(L), np.concatenate(pk),
                        services=np.concatenate(svc), incident=np.concatenate(ids),
                        zwin=np.concatenate(zw), mnorm=np.concatenate(mn))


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


def score_method(P: Prepared, queries, outs: list[dict], penalty: float = 0.0, tau: float | None = None,
                 mode: str = "subtract") -> dict:
    """outs[i] = {"inc": {incident id: score}, "hits": Hits | None}. With penalty > 0 every
    incident score is reduced by penalty x the best unlabelled history score, where
    "unlabelled" depends on which incidents are labelled (it changes per open-set fold).
    tau: a threshold fixed elsewhere (the dev split); otherwise this split's own p10."""
    type_of = {i["id"]: i["type"] for i in P.ds.incidents}
    all_inc = _incidents(P)

    def known(q, incs):
        return [i for i in incs if i.end <= q["wts"]]

    def ranked(q, out, incs):
        kn = known(q, incs)
        ok = {i.id for i in kn}
        bg = background_score(out["hits"], kn, PAD) if (penalty and out.get("hits") is not None) else 0.0
        return sorted(((k, contrast(v, bg, penalty, mode)) for k, v in out["inc"].items() if k in ok),
                      key=lambda kv: -kv[1])

    rec = {1: [], 3: [], 5: []}; mrr = []; rec_svc5 = []; rec_b5 = []
    known_best, conf_best = [], defaultdict(list)
    for q, out in zip(queries, outs):
        r = ranked(q, out, all_inc)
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
        svc_of = {i.id: i.service for i in all_inc}
        if any(i.service == q["service"] for i in prior):
            relsvc = [type_of[x[0]] == q["type"] and svc_of[x[0]] == q["service"] for x in r]
            f2 = next((k for k, v in enumerate(relsvc) if v), None)
            rec_svc5.append(f2 is not None and f2 < 5)

    known_s, novel_s = [], []
    for f in range(len(FAULT_TYPES) // 2):
        held = set(FAULT_TYPES[2 * f: 2 * f + 2])
        incs = [i for i in all_inc if i.tags["type"] not in held]
        for q, out in zip(queries, outs):
            if q["kind"] != "incident":
                continue
            r = ranked(q, out, incs)
            best = r[0][1] if r else -1e9
            if q["type"] in held:
                novel_s.append(best)
            elif any(i.tags["type"] == q["type"] for i in known(q, incs)):
                known_s.append(best)
    tau_own = float(np.percentile(known_best, 10)) if known_best else float("nan")
    t = tau if tau is not None else tau_own
    out = {
        "queries": len(known_best),
        "recall@1": float(np.mean(rec[1])), "recall@3": float(np.mean(rec[3])), "recall@5": float(np.mean(rec[5])),
        "mrr": float(np.mean(mrr)),
        "recall@5_same_service": float(np.mean(rec_svc5)) if rec_svc5 else float("nan"),
        "recall@5_reworded_logs": float(np.mean(rec_b5)) if rec_b5 else float("nan"),
        "open_set_auroc": auroc(known_s, novel_s),
        "tau_own_p10": tau_own,
        "tau": t,
        "repeat_pass@tau": float(np.mean(np.array(known_best) >= t)) if known_best else float("nan"),
        "novel_match_rate@tau": float(np.mean(np.array(novel_s) >= t)) if novel_s else float("nan"),
    }
    for kind, v in conf_best.items():
        out[f"false_match_rate_{kind}@tau"] = float(np.mean(np.array(v) >= t))
    allc = [x for v in conf_best.values() for x in v]
    out["false_match_rate@tau"] = float(np.mean(np.array(allc) >= t)) if allc else float("nan")
    return out


def collect(fn, P, queries) -> tuple[list[dict], list[float]]:
    outs, lat = [], []
    for q in queries:
        a = time.perf_counter()
        r = fn(P, q)
        lat.append(time.perf_counter() - a)
        outs.append(r if isinstance(r, dict) and "inc" in r else {"inc": r, "hits": None})
    return outs, lat


def _latency(res, lat):
    res["query_ms_p50"] = float(np.percentile(lat, 50) * 1000)
    res["query_ms_p99"] = float(np.percentile(lat, 99) * 1000)
    return res


def _logres(name, res):
    log(f"{name}: R@5={res['recall@5']:.3f} MRR={res['mrr']:.3f} AUROC={res['open_set_auroc']:.3f} "
        f"pass={res['repeat_pass@tau']:.2f} FMR={res['false_match_rate@tau']:.3f} tau={res['tau']:.3f} "
        f"p50={res.get('query_ms_p50', float('nan')):.1f}ms")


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
    store.view()
    after = store.stats()
    return store, {"seal_s": t_seal, "compact_s": t_comp, "before_compaction": before,
                   "after_compaction": after, "flat_view_windows": len(store.view()),
                   "flat_view_ram_bytes": store.view().ram_bytes(), **comp}


class Split:
    """One simulated fleet, featurized, with its tiered store and incident library."""

    def __init__(self, name, seed, days, services, per_type, cfg, tmp: Path):
        self.name, self.seed = name, seed
        log(f"[{name}] simulating {services} services x {days} days, seed {seed}")
        t0 = time.perf_counter()
        self.ds = simulate(days=days, n_services=services, per_type=per_type, seed=seed)
        self.simulate_s = time.perf_counter() - t0
        self.P = prepare(self.ds)
        log(f"[{name}] {self.P.n_windows} windows, {self.P.timings['log_lines']} log lines, "
            f"{len(self.P.templates)} templates")
        self.queries = build_queries(self.P)
        self.lib = build_library(self.P)
        self.exact = exact_containers(self.P)
        self.store, self.store_stats = build_tiered_store(self.P, tmp / f"store-{name}", cfg)
        self.tiered = [c for c in self.store.searchables() if c is not self.store.library]

    def close(self):
        for v in self.store.segments.values():
            for s in v:
                s.close()


def darius_full(library, history, cfg: EngineConfig, n_windows: int):
    """Product path: exact incident library + history search (background for contrast)."""
    def run(P, q):
        wins = query_windows(P, q, n_windows)
        res = score_library(library, wins, cfg, q["wts"], q["exclude"])
        hits = search_windows(history, wins, cfg, q["wts"], q["exclude"])
        return {"inc": {k: v[0] for k, v in res.items()}, "hits": hits}
    return run


def self_calibration(S: "Split", cfg: EngineConfig, penalty: float, mode: str, n: int = 200, q: float = 0.95,
                     seed: int = 0) -> dict:
    """Evaluate the engine's self-calibrated threshold on one fleet.

    Calibration sample: anomalous (peak |z| >= 3) windows outside labelled incidents,
    excluding look-alike events with an odd index. False matches are then measured
    only on those odd-index look-alikes, so no evaluated event was used to calibrate.
    """
    rng = np.random.default_rng(seed)
    P = S.P
    held = [q_ for i, q_ in enumerate([x for x in S.queries if x["kind"] != "incident"]) if i % 2 == 1]
    pool = []
    for svc in P.ds.services:
        ts = P.ts[svc]
        ok = P.peak[svc] >= 3.0
        ok[:2] = False
        for inc in P.ds.incidents:
            if inc["service"] == svc:
                ok &= ~((ts >= inc["start"] - 3600) & (ts <= inc["end"] + PAD + 3600))
        for h in held:
            if h["service"] == svc:
                ok &= ~((ts >= h["ts"] - 3600) & (ts <= h["ts"] + 3600))
        pool += [(svc, int(r)) for r in np.flatnonzero(ok)]
    picks = rng.choice(len(pool), size=min(n, len(pool)), replace=False)
    cal_q = [{"kind": "calibration", "service": pool[i][0], "row": pool[i][1], "wts": int(P.ts[pool[i][0]][pool[i][1]]),
              "type": None, "id": None, "variant": None,
              "exclude": (pool[i][0], int(P.ts[pool[i][0]][pool[i][1]]) - 6 * 3600,
                          int(P.ts[pool[i][0]][pool[i][1]]) + 6 * 3600)} for i in picks]
    fn = darius_full(S.lib, S.tiered, cfg, 3)
    all_inc = _incidents(P)

    def best(q_, out):
        kn = [i for i in all_inc if i.end <= q_["wts"]]
        ok = {i.id for i in kn}
        bg = background_score(out["hits"], kn, PAD)
        vals = [contrast(v, bg, penalty, mode) for k, v in out["inc"].items() if k in ok]
        return max(vals) if vals else -1e9

    cal_outs, _ = collect(fn, P, cal_q)
    cal_scores = [best(q_, o) for q_, o in zip(cal_q, cal_outs)]
    tau = float(np.quantile(cal_scores, q))
    outs, _ = collect(fn, P, S.queries)
    m = score_method(P, S.queries, outs, penalty, tau=tau, mode=mode)
    held_ids = {(h["service"], h["ts"]) for h in held}
    held_scores = [best(q_, o) for q_, o in zip(S.queries, outs) if (q_["service"], q_["ts"]) in held_ids]
    return {"tau_self": tau, "calibration_samples": len(cal_q), "pool": len(pool), "quantile": q,
            "repeat_pass": m["repeat_pass@tau"], "novel_pass": m["novel_match_rate@tau"],
            "heldout_lookalikes": len(held_scores),
            "heldout_lookalike_pass": float(np.mean(np.array(held_scores) >= tau)) if held_scores else float("nan"),
            "recall@5": m["recall@5"], "open_set_auroc": m["open_set_auroc"]}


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


def fanout(P: Prepared, cfg: EngineConfig, queries, root: Path, sizes=(7, 30, 90, 140)) -> list[dict]:
    """Query latency as the number of daily segments grows: one search per segment
    (v0.1) against one concatenated FlatView scan (v0.2)."""
    from ..rabitq import HAVE_NUMBA
    from ..segments import FlatView, RaBitQSegment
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
        for mode in ("per-segment loop", "FlatView scan"):
            containers = segs if mode == "per-segment loop" else [FlatView(segs)]
            lat = []
            for q in inc_q:
                wins = query_windows(P, q, 3)
                a = time.perf_counter()
                search_windows(containers, wins, cfg, None, None)
                lat.append(time.perf_counter() - a)
            row = {"segments": S, "windows_searched": int(sum(len(x) for x in segs)), "mode": mode,
                   "numba": HAVE_NUMBA, "ms_p50": float(np.percentile(lat, 50) * 1000),
                   "ms_p99": float(np.percentile(lat, 99) * 1000)}
            log(f"  fan-out S={S} {mode}: p50={row['ms_p50']:.1f}ms p99={row['ms_p99']:.1f}ms")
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
        return {"steps": steps, "seconds": dt_, "steps_per_s": steps / dt_, "log_lines": n_lines}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------- main

W_GRID = (0.5, 0.6, 0.7, 0.8)
PENALTY_GRID = (0.0, 0.25, 0.5, 0.75, 1.0)
MODES = ("subtract", "hinge")


def objective(m: dict) -> float:
    """Dev selection: separation of new failures + rejection of look-alikes + ranking."""
    return m["open_set_auroc"] + (1.0 - m["false_match_rate@tau"]) + m["mrr"]


def main(days=14, services=10, per_type=10, seed=42, dev_seed=7, out="results", skip_index=False):
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    base_cfg = EngineConfig()
    results = {"config": {"days": days, "services": services, "per_type": per_type, "test_seed": seed,
                          "dev_seed": dev_seed, "python": platform.python_version(),
                          "machine": platform.machine()}}
    tmp = Path(tempfile.mkdtemp(prefix="darius-bench-"))
    try:
        dev = Split("dev", dev_seed, days, services, per_type, base_cfg, tmp)
        test = Split("test", seed, days, services, per_type, base_cfg, tmp)
        results["featurize"] = {**test.P.timings, "windows": test.P.n_windows, "templates": len(test.P.templates),
                                "windows_per_s_metrics": test.P.n_windows / test.P.timings["metric_vectors_s"],
                                "lines_per_s_drain3": test.P.timings["log_lines"] / test.P.timings["drain3_s"]}
        results["queries"] = {"incident": sum(q["kind"] == "incident" for q in test.queries),
                              "confounder": sum(q["kind"] != "incident" for q in test.queries)}
        results["store"] = test.store_stats

        # ------------------------------------------------ dev: choose w_metrics and penalty
        log("[dev] tuning fusion weight and background penalty")
        grid = {}
        for w in W_GRID:
            cfg = EngineConfig(**V02_SCORING, w_metrics=w)
            outs, _ = collect(darius_full(dev.lib, dev.tiered, cfg, 3), dev.P, dev.queries)
            for mode in MODES:
                for pen in PENALTY_GRID:
                    if pen == 0.0 and mode != "subtract":
                        continue
                    m = score_method(dev.P, dev.queries, outs, pen, mode=mode)
                    m["objective"] = objective(m)
                    grid[f"{w}|{mode}|{pen}"] = {"w_metrics": w, "mode": mode, "penalty": pen, **m}
                    log(f"  w={w} {mode} penalty={pen}: J={m['objective']:.3f} AUROC={m['open_set_auroc']:.3f} "
                        f"FMR={m['false_match_rate@tau']:.3f} MRR={m['mrr']:.3f}")
        best = max(grid.values(), key=lambda m: m["objective"])
        w_star, pen_star, mode_star = best["w_metrics"], best["penalty"], best["mode"]
        log(f"[dev] chose w_metrics={w_star} {mode_star} penalty={pen_star} tau={best['tau_own_p10']:.3f}")
        results["dev_grid"] = list(grid.values())
        results["chosen"] = {"w_metrics": w_star, "background_penalty": pen_star, "background_mode": mode_star,
                             "threshold": best["tau_own_p10"]}
        cfg_star = EngineConfig(**V02_SCORING, w_metrics=w_star, background_penalty=pen_star, background_mode=mode_star)

        # ------------------------------------------------ methods: tau from dev, scored on test
        def variants(S: Split):
            P_soft = soft_floor_variant(S.P)
            return {
                "darius": (darius_full(S.lib, S.tiered, cfg_star, 3), pen_star),
                "darius, no background contrast": (darius_full(S.lib, S.tiered, cfg_star, 3), 0.0),
                "darius, single window": (darius_full(S.lib, S.exact, cfg_star, 1), pen_star),
                "darius, metrics only": (darius_full(S.lib, S.exact, EngineConfig(**V02_SCORING, w_metrics=1.0), 3), pen_star),
                "darius, logs only": (darius_full(S.lib, S.exact, EngineConfig(**V02_SCORING, w_metrics=0.0), 3), pen_star),
                "darius, soft norm floor (25 / 3)": (on(P_soft, darius_full(build_library(P_soft),
                                                     exact_containers(P_soft), cfg_star, 3)), pen_star),
                "MASS (matrix profile)": (baseline_scores(MassBaseline(S.P, S.ds.incidents, PAD)), 0.0),
                "Template-set Jaccard": (baseline_scores(JaccardBaseline(S.P, S.ds.incidents, PAD)), 0.0),
                "MinHash LSH": (baseline_scores(MinHashBaseline(S.P, S.ds.incidents, PAD)), 0.0),
                "DTW-kNN": (baseline_scores(DtwBaseline(S.P, S.ds.incidents, PAD)), 0.0),
            }

        log("[dev] calibrating thresholds per method")
        dev_tau = {}
        for name, (fn, pen) in variants(dev).items():
            outs, _ = collect(fn, dev.P, dev.queries)
            dev_tau[name] = score_method(dev.P, dev.queries, outs, pen, mode=mode_star)["tau_own_p10"]
        results["dev_tau"] = dev_tau
        log("[test] scoring at dev thresholds")
        results["methods"] = {}
        for name, (fn, pen) in variants(test).items():
            outs, lat = collect(fn, test.P, test.queries)
            res = _latency(score_method(test.P, test.queries, outs, pen, tau=dev_tau[name], mode=mode_star), lat)
            _logres(name, res)
            results["methods"][name] = res

        from .hybrid import run_stage
        results["v03"] = run_stage(dev, test, w_star, pen_star, mode_star)
        (out / "results.json").write_text(json.dumps(results, indent=1, default=float))

        log("[test] history-only retrieval: compression effect")
        results["history_only"] = {}
        for name, cont in (("exact float32", test.exact), ("tiered RaBitQ (FlatView) + fp16 rerank", test.tiered)):
            outs, lat = collect(darius_history(cont, cfg_star, 3), test.P, test.queries)
            res = _latency(score_method(test.P, test.queries, outs), lat)
            _logres(f"history: {name}", res)
            results["history_only"][name] = res

        log("[test] self-calibrated threshold")
        results["self_calibration"] = self_calibration(test, cfg_star, pen_star, mode_star)
        log(f"  {results['self_calibration']}")

        log("fan-out latency")
        results["fanout"] = fanout(test.P, cfg_star, test.queries, tmp / "fanout")
        dev.close(); test.close()
        if not skip_index:
            log("index ablation")
            results["index_ablation"] = index_ablation(test.P)
        log("streaming ingest throughput")
        results["streaming"] = streaming_throughput(test.P)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        # keep whatever finished, even if a later stage failed
        (out / "results.json").write_text(json.dumps(results, indent=1, default=float))

    (out / "results.json").write_text(json.dumps(results, indent=1, default=float))
    from .report import write_report
    write_report(results, out / "report.md")
    log(f"wrote {out / 'report.md'}")
    return results


if __name__ == "__main__":
    main()
