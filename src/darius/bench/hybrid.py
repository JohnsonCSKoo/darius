"""v0.3 benchmark stage: darius gates, a magnitude-aware reranker orders the shortlist.

Per query we precompute once: darius library scores for every beta in the grid,
history hits, and reranker distances (DTW and Euclidean) to every incident's windows
and to every history hit. Each setting in the dev grid is then a re-scoring through
rerank.decide_and_rank, the same function the product query path uses.
"""

from __future__ import annotations

import math
import time
from dataclasses import asdict, replace

import numpy as np

from ..config import STEP_S, EngineConfig
from ..query import background_score, map_incidents, rerank_distances, score_library, search_windows
from ..rerank import VETO_DROP, HybridParams, decide_and_rank, distances, per_incident_min
from ..sim import FAULT_TYPES
from .run import PAD, Split, _incidents, auroc, log, query_windows, zwin_at

BETAS = (0.0, 0.1, 0.25, 0.5, 1.0, 2.0)
KINDS = ("dtw", "euclid")
K_GRID = (5, 10, 20, 40)
ALPHA_GRID = (0.0, 0.25, 0.5, 0.75, 1.0)
C_GRID = (1.0, 5.0, 20.0)
RATIO_GRID = (math.inf, 3.0, 2.0, 1.5, 1.25, 1.0)
# The objective assumes ~90% of dev repeats pass tau (tau is their p10). A veto can only
# remove passes, so vetoing variants must keep dev repeat-pass within 2 points of 0.90;
# otherwise "fewer false matches" is bought by calling real repeats new.
MIN_DEV_PASS = 0.88


class Precomputed:
    def __init__(self, S: Split, w_metrics: float, betas=BETAS):
        t0 = time.perf_counter()
        self.S = S
        P, lib = S.P, S.lib
        self.inc = {b: [] for b in betas}
        self.hits, self.rr, self.hit_d = [], {k: [] for k in KINDS}, {k: [] for k in KINDS}
        self.qnorm = []
        ids = np.asarray(lib.incident)
        for q in S.queries:
            wins = query_windows(P, q, 3)
            for b in betas:
                cfg = EngineConfig(w_metrics=w_metrics, magnitude_beta=b)
                self.inc[b].append({k: v[0] for k, v in score_library(lib, wins, cfg, q["wts"], q["exclude"]).items()})
            self.qnorm.append(float(np.linalg.norm(wins[0].z)))
            hits = search_windows(S.tiered, wins, EngineConfig(w_metrics=w_metrics), q["wts"], q["exclude"])
            self.hits.append(hits)
            mask = lib.ts_mask(q["wts"], q["exclude"])
            rows = np.arange(len(lib)) if mask is None else np.flatnonzero(mask)
            hz = np.stack([zwin_at(P, s, int((t - P.ds.ts0) // STEP_S)) for s, t in zip(hits.service, hits.ts)]) \
                if len(hits.ts) else np.zeros((0, 30, 8), np.float32)
            for kind in KINDS:
                d = distances(kind, wins[0].z, lib.zwin[rows].astype(np.float32))
                self.rr[kind].append(per_incident_min(d, ids[rows]))
                self.hit_d[kind].append(distances(kind, wins[0].z, hz))
        self._free = {}
        log(f"  precomputed {len(S.queries)} queries x {len(betas)} betas ({time.perf_counter() - t0:.0f}s)")

    def free_mask(self, qi: int, label_key, incs) -> np.ndarray:
        """History hits outside every labelled incident (cached per label set)."""
        key = (qi, label_key)
        if key not in self._free:
            ids = map_incidents(self.hits[qi], incs, PAD)
            self._free[key] = np.array([x is None for x in ids], bool)
        return self._free[key]


def score_v3(D: Precomputed, p: HybridParams, beta: float, tau: float | None = None) -> dict:
    S, P = D.S, D.S.P
    queries = S.queries
    type_of = {i["id"]: i["type"] for i in P.ds.incidents}
    svc_of = {i["id"]: i["service"] for i in P.ds.incidents}
    all_inc = _incidents(P)
    folds = [("all", all_inc)] + [(f, [i for i in all_inc if i.tags["type"] not in set(FAULT_TYPES[2 * f: 2 * f + 2])])
                                  for f in range(len(FAULT_TYPES) // 2)]
    kind = p.rerank if p.rerank != "none" else "dtw"

    def answer(qi, q, label_key, incs):
        kn = [i for i in incs if i.end <= q["wts"]]
        elig = {i.id for i in kn}
        free = D.free_mask(qi, label_key, kn if label_key == "all" else incs)
        hits = D.hits[qi]
        bg = float(max(0.0, hits.score[free].max())) if free.any() else 0.0
        hd = D.hit_d[kind][qi]
        rr_bg = float(hd[free].min()) if (free.any() and len(hd)) else None
        rr = D.rr[kind][qi] if (p.rerank != "none" or p.rr_only or p.novelty_gamma > 0) else None
        order, dec, veto = decide_and_rank(D.inc[beta][qi], bg, elig, p, rr, rr_bg, D.qnorm[qi])
        return order, dec, veto

    rec = {1: [], 3: [], 5: []}; mrr = []; x1 = []; svc5 = []; b5 = []
    known_dec, known_veto, conf = [], [], {}
    for qi, q in enumerate(queries):
        order, dec, veto = answer(qi, q, "all", all_inc)
        if q["kind"] != "incident":
            conf.setdefault(q["kind"], []).append((dec, veto))
            continue
        prior = [i for i in all_inc if i.end <= q["wts"] and i.tags["type"] == q["type"]]
        if not prior:
            continue
        known_dec.append(dec); known_veto.append(veto)
        first = next((k for k, x in enumerate(order) if type_of[x] == q["type"]), None)
        for k in rec:
            rec[k].append(first is not None and first < k)
        mrr.append(0 if first is None else 1 / (first + 1))
        ox = [x for x in order if svc_of[x] != q["service"]]
        fx = next((k for k, x in enumerate(ox) if type_of[x] == q["type"]), None)
        x1.append(fx == 0)
        if q["variant"] == "B":
            b5.append(first is not None and first < 5)
        if any(i.service == q["service"] for i in prior):
            fs = next((k for k, x in enumerate(order) if type_of[x] == q["type"] and svc_of[x] == q["service"]), None)
            svc5.append(fs is not None and fs < 5)
    known_s, novel_s = [], []
    for f, incs in folds[1:]:
        held = set(FAULT_TYPES[2 * f: 2 * f + 2])
        for qi, q in enumerate(queries):
            if q["kind"] != "incident":
                continue
            _, dec, veto = answer(qi, q, f, incs)
            v = dec - (VETO_DROP if veto else 0.0)
            if q["type"] in held:
                novel_s.append((dec, veto, v))
            elif any(i.tags["type"] == q["type"] and i.end <= q["wts"] for i in incs):
                known_s.append(v)
    kd = np.array(known_dec); kv = np.array(known_veto)
    tau_own = float(np.percentile(kd, 10)) if len(kd) else float("nan")
    t = tau if tau is not None else tau_own
    passed = lambda d, v: (d >= t) & ~v                                       # noqa: E731
    out = {
        "queries": len(kd), "recall@1": float(np.mean(rec[1])), "recall@3": float(np.mean(rec[3])),
        "recall@5": float(np.mean(rec[5])), "mrr": float(np.mean(mrr)),
        "cross_service_recall@1": float(np.mean(x1)), "recall@5_same_service": float(np.mean(svc5)),
        "recall@5_reworded_logs": float(np.mean(b5)) if b5 else float("nan"),
        "open_set_auroc": auroc(known_s, [x[2] for x in novel_s]),
        "tau_own_p10": tau_own, "tau": t,
        "repeat_pass@tau": float(np.mean(passed(kd, kv))),
        "novel_match_rate@tau": float(np.mean([d >= t and not v for d, v, _ in novel_s])),
    }
    allc = []
    for k, vals in conf.items():
        r = [d >= t and not v for d, v in vals]
        out[f"false_match_rate_{k}@tau"] = float(np.mean(r)); allc += r
    out["false_match_rate@tau"] = float(np.mean(allc)) if allc else float("nan")
    return out


def objective(m: dict) -> float:
    return m["open_set_auroc"] + (1.0 - m["false_match_rate@tau"]) + m["mrr"]


# ---------------------------------------------------------------------------- product-path latency

def latency(S: Split, cfg: EngineConfig, p: HybridParams, n: int = 80) -> dict:
    """Time the real per-alert work: library scan (+ magnitude), history search, shortlist
    rerank on stored z windows, background z distances (veto only), decide_and_rank."""
    P, lib = S.P, S.lib
    incs = _incidents(P)
    lat = []
    for q in [q for q in S.queries if q["kind"] == "incident"][:n]:
        a = time.perf_counter()
        wins = query_windows(P, q, 3)
        raw = {k: v[0] for k, v in score_library(lib, wins, cfg, q["wts"], q["exclude"]).items()}
        hits = search_windows(S.tiered, wins, cfg, q["wts"], q["exclude"])
        kn = [i for i in incs if i.end <= q["wts"]]
        bg = background_score(hits, kn, PAD)
        rr = rr_bg = None
        kind = p.rerank if p.rerank != "none" else "dtw"
        if p.rerank != "none" or p.rr_only or p.novelty_gamma > 0:
            cand = sorted(raw, key=lambda k: -raw[k])[: p.k] if not p.rr_only else set(raw)
            rr = rerank_distances(lib, wins[0].z, kind, cfg.rerank_band, cand, q["wts"], q["exclude"])
        if math.isfinite(p.ratio_max) or p.rr_only_ratio:
            ids = map_incidents(hits, kn, PAD)
            hz = [zwin_at(P, s, int((t - P.ds.ts0) // STEP_S)) for s, t, i in zip(hits.service, hits.ts, ids) if i is None]
            if hz:
                rr_bg = float(distances(kind, wins[0].z, np.stack(hz)).min())
        decide_and_rank(raw, bg, {i.id for i in kn}, p, rr, rr_bg, float(np.linalg.norm(wins[0].z)))
        lat.append(time.perf_counter() - a)
    return {"query_ms_p50": float(np.percentile(lat, 50) * 1000), "query_ms_p99": float(np.percentile(lat, 99) * 1000)}


def library_bytes(lib, rerank: bool, magnitude: bool) -> float:
    base = lib.M.nbytes + lib.L.nbytes + lib.ts.nbytes + lib._peak.nbytes
    extra = (lib.zwin.nbytes if rerank else 0) + (lib.mnorm.nbytes if magnitude else 0)
    return (base + extra) / len(lib)


# ---------------------------------------------------------------------------- stage

def run_stage(dev: Split, test: Split, w_metrics: float, penalty: float, mode: str) -> dict:
    base = HybridParams(penalty=penalty, mode=mode)
    log("[v0.3] precomputing dev")
    Dd = Precomputed(dev, w_metrics)
    res = {"grid": {}}

    # 1. reranker kind, K, alpha, c on dev by MRR (beta 0, no veto)
    best_h = {}
    for kind in KINDS:
        cands = []
        for k in K_GRID:
            for a in ALPHA_GRID:
                for c in C_GRID:
                    m = score_v3(Dd, replace(base, rerank=kind, k=k, alpha=a, c=c), 0.0)
                    cands.append({"kind": kind, "k": k, "alpha": a, "c": c, "mrr": m["mrr"], "recall@1": m["recall@1"],
                                  "objective": objective(m)})
        cands.sort(key=lambda r: (-r["mrr"], -r["recall@1"], -r["alpha"], r["k"]))
        best_h[kind] = cands[0]
        res["grid"][f"rerank_{kind}"] = cands
        log(f"  [dev] best {kind}: {cands[0]}")
    # 2. beta on dev by objective (no rerank)
    beta_rows = []
    for b in BETAS:
        m = score_v3(Dd, base, b)
        beta_rows.append({"beta": b, "objective": objective(m), "open_set_auroc": m["open_set_auroc"],
                          "false_match_rate@tau": m["false_match_rate@tau"], "mrr": m["mrr"]})
    beta_star = max(beta_rows, key=lambda r: (round(r["objective"], 6), -r["beta"]))["beta"]
    res["grid"]["beta"] = beta_rows
    log(f"  [dev] beta*={beta_star}")
    kind_star = max(KINDS, key=lambda k: (best_h[k]["mrr"], best_h[k]["recall@1"], k == "euclid"))
    hp = {k: replace(base, rerank=k, k=best_h[k]["k"], alpha=best_h[k]["alpha"], c=best_h[k]["c"]) for k in KINDS}
    # 3. ratio veto on dev by objective (with the chosen reranker)
    ratio_rows = []
    for r in RATIO_GRID:
        m = score_v3(Dd, replace(hp[kind_star], ratio_max=r), 0.0)
        ratio_rows.append({"ratio_max": r, "objective": objective(m), "false_match_rate@tau": m["false_match_rate@tau"],
                           "repeat_pass@tau": m["repeat_pass@tau"], "open_set_auroc": m["open_set_auroc"]})
    pick = lambda rows: max(rows, key=lambda r: (round(r["objective"], 6), r["ratio_max"]))["ratio_max"]   # noqa: E731
    ratio_star = pick([r for r in ratio_rows if r["repeat_pass@tau"] >= MIN_DEV_PASS])
    res["ratio_unconstrained"] = pick(ratio_rows)
    res["grid"]["ratio"] = ratio_rows
    log(f"  [dev] kind*={kind_star} ratio_max*={ratio_star}")

    variants = {
        "darius v0.2": (base, 0.0),
        "hybrid (DTW)": (hp["dtw"], 0.0),
        "hybrid (Euclidean)": (hp["euclid"], 0.0),
        "extra A: magnitude": (base, beta_star),
        f"hybrid ({kind_star}) + A": (hp[kind_star], beta_star),
        f"hybrid ({kind_star}) + B": (replace(hp[kind_star], ratio_max=ratio_star), 0.0),
        "everything (hybrid + A + B)": (replace(hp[kind_star], ratio_max=ratio_star), beta_star),
        "DTW-kNN": (HybridParams(rr_only=True), 0.0),
        "DTW-kNN + ratio test (B alone)": (HybridParams(rr_only=True, rr_only_ratio=True), 0.0),
    }
    dev_scores = {n: score_v3(Dd, p, b) for n, (p, b) in variants.items()}
    res["dev"] = {n: {**m, "objective": objective(m)} for n, m in dev_scores.items()}
    rank = lambda names: max(names, key=lambda n: (round(objective(dev_scores[n]), 4), -list(variants).index(n)))  # noqa: E731
    product = [n for n in variants if not variants[n][0].rr_only]
    chosen = rank([n for n in product if dev_scores[n]["repeat_pass@tau"] >= MIN_DEV_PASS])
    res["chosen_variant"] = chosen
    res["chosen_variant_unconstrained"] = rank(product)
    res["min_dev_pass"] = MIN_DEV_PASS
    res["params"] = {n: {**asdict(p), "beta": b} for n, (p, b) in variants.items()}
    log(f"  [dev] default variant: {chosen}")
    del Dd

    log("[v0.3] precomputing test")
    Dt = Precomputed(test, w_metrics, betas=sorted({0.0, beta_star}))
    res["test"] = {}
    for n, (p, b) in variants.items():
        m = score_v3(Dt, p, b, tau=dev_scores[n]["tau_own_p10"])
        cfg = EngineConfig(w_metrics=w_metrics, background_penalty=penalty, background_mode=mode, magnitude_beta=b,
                           rerank=p.rerank, rerank_k=p.k, rerank_alpha=p.alpha, rerank_rrf_c=p.c,
                           rerank_ratio_max=p.ratio_max)
        m.update(latency(test, cfg, p))
        m["library_bytes_per_window"] = library_bytes(test.lib, p.rerank != "none" or p.rr_only, b > 0)
        res["test"][n] = m
        log(f"  [test] {n}: R@1={m['recall@1']:.3f} R@5={m['recall@5']:.3f} xsvc={m['cross_service_recall@1']:.3f} "
            f"AUROC={m['open_set_auroc']:.3f} pass={m['repeat_pass@tau']:.2f} FMR={m['false_match_rate@tau']:.3f} "
            f"p99={m['query_ms_p99']:.0f}ms")
    res["chosen"] = {"kind": kind_star, "beta": beta_star, "ratio_max": ratio_star,
                     **{f"{k}_{x}": best_h[k][x] for k in KINDS for x in ("k", "alpha", "c")}}
    return res
