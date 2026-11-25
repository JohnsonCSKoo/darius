"""v0.3 variants on RCAEval, using the parameters chosen on the synthetic dev split
(results/results.json -> v03.params). Nothing here is tuned.

Same protocol as rcaeval.py (leave one case out, root-cause service queried 4 min after
injection, look-alike = last window before injection, open set = one fault type held
out at a time), with decisions and order from rerank.decide_and_rank.
"""

from __future__ import annotations

import math
import time

import numpy as np

from ..config import EngineConfig
from ..query import rerank_distances, score_library, search_windows
from ..rerank import VETO_DROP, HybridParams, decide_and_rank, distances, per_incident_min, window_size
from .rcaeval import Featurized
from .run import auroc

KINDS = ("dtw", "euclid")
QKINDS = ("alert", "normal")


def prepare(F: Featurized) -> None:
    F.lib.zwin = F.z_lib.astype(np.float16)
    F.lib.mnorm = window_size(F.z_lib).astype(np.float16)
    for cid, q in F.query.items():
        for kind, wins in q.items():
            z = np.asarray(F.z_q[(cid, kind)], np.float32)
            wins[0].z, wins[0].size = z, float(window_size(z))
    F.bg_index = {(s, int(t)): i for i, (s, t) in enumerate(zip(F.bg.services, F.bg.ts))}


class Pre:
    def __init__(self, F: Featurized, w_metrics: float, betas):
        prepare(F)
        self.F = F
        self.inc = {b: {} for b in betas}
        self.bg, self.rr, self.hit_d = {}, {k: {} for k in KINDS}, {k: {} for k in KINDS}
        self.qnorm = {}
        ids = np.asarray(F.lib.incident)
        for c in F.cases:
            for qk, wins in F.query[c.id].items():
                ex = (c.service, c.t0, c.end)
                key = (c.id, qk)
                self.qnorm[key] = float(np.linalg.norm(wins[0].z))
                for b in betas:
                    cfg = EngineConfig(w_metrics=w_metrics, magnitude_beta=b)
                    self.inc[b][key] = {k: v[0] for k, v in score_library(F.lib, wins, cfg, None, ex).items() if k != c.id}
                hits = search_windows([F.bg], wins, EngineConfig(w_metrics=w_metrics), None, ex)
                self.bg[key] = float(max(0.0, hits.score.max())) if len(hits.score) else 0.0
                hz = [F.z_bg[F.bg_index[(s, int(t))]] for s, t in zip(hits.service, hits.ts) if (s, int(t)) in F.bg_index]
                mask = F.lib.ts_mask(None, ex)
                rows = np.arange(len(F.lib)) if mask is None else np.flatnonzero(mask)
                for kind in KINDS:
                    d = distances(kind, wins[0].z, F.lib.zwin[rows].astype(np.float32))
                    self.rr[kind][key] = {k: v for k, v in per_incident_min(d, ids[rows]).items() if k != c.id}
                    self.hit_d[kind][key] = float(distances(kind, wins[0].z, np.stack(hz)).min()) if hz else None


def evaluate(D: Pre, p: HybridParams, beta: float, tau: float | None = None) -> dict:
    F = D.F
    fault_of = {c.id: c.fault for c in F.cases}
    svc_of = {c.id: c.service for c in F.cases}
    faults = sorted({c.fault for c in F.cases})
    kind = p.rerank if p.rerank != "none" else "dtw"

    def answer(c, qk, elig):
        key = (c.id, qk)
        if key not in D.bg:
            return None
        rr = D.rr[kind][key] if (p.rerank != "none" or p.rr_only or p.novelty_gamma > 0) else None
        return decide_and_rank(D.inc[beta][key], D.bg[key], elig, p, rr, D.hit_d[kind][key], D.qnorm[key])

    all_ids = {c.id for c in F.cases}
    r1, r5, mrr, x1, kd, kv, nd = [], [], [], [], [], [], []
    for c in F.cases:
        a = answer(c, "alert", all_ids - {c.id})
        if a is None:
            continue
        order, dec, veto = a
        first = next((i for i, k in enumerate(order) if fault_of[k] == c.fault), None)
        r1.append(first == 0); r5.append(first is not None and first < 5)
        mrr.append(0 if first is None else 1 / (first + 1))
        ox = [k for k in order if svc_of[k] != c.service]
        fx = next((i for i, k in enumerate(ox) if fault_of[k] == c.fault), None)
        x1.append(fx == 0)
        kd.append(dec); kv.append(veto)
        n = answer(c, "normal", all_ids - {c.id})
        if n is not None:
            nd.append((n[1], n[2]))
    known_s, novel_s = [], []
    for held in faults:
        elig_all = {i for i in all_ids if fault_of[i] != held}
        for c in F.cases:
            a = answer(c, "alert", elig_all - {c.id})
            if a is None:
                continue
            v = a[1] - (VETO_DROP if a[2] else 0.0)
            (novel_s if c.fault == held else known_s).append((a[1], a[2], v))
    kd_, kv_ = np.array(kd), np.array(kv)
    tau_own = float(np.percentile(kd_, 10))
    t = tau if tau is not None else tau_own
    look_own = [d >= tau_own and not v for d, v in nd]
    look_t = [d >= t and not v for d, v in nd]
    return {
        "cases": len(r1), "recall@1": float(np.mean(r1)), "recall@5": float(np.mean(r5)), "mrr": float(np.mean(mrr)),
        "cross_service_recall@1": float(np.mean(x1)),
        "open_set_auroc": auroc([x[2] for x in known_s], [x[2] for x in novel_s]),
        "tau_own_p10": tau_own, "tau": t,
        "repeat_pass@tau": float(np.mean((kd_ >= t) & ~kv_)),
        "lookalike_pass@own_tau": float(np.mean(look_own)) if nd else float("nan"),
        "lookalike_pass@tau": float(np.mean(look_t)) if nd else float("nan"),
        "novel_pass@own_tau": float(np.mean([d >= tau_own and not v for d, v, _ in novel_s])),
        "lookalike_queries": len(nd),
    }


def latency(F: Featurized, cfg: EngineConfig, p: HybridParams, n: int = 80) -> dict:
    lat = []
    all_ids = {c.id for c in F.cases}
    kind = p.rerank if p.rerank != "none" else "dtw"
    for c in F.cases[:n]:
        wins = F.query[c.id].get("alert")
        if wins is None:
            continue
        a = time.perf_counter()
        ex = (c.service, c.t0, c.end)
        raw = {k: v[0] for k, v in score_library(F.lib, wins, cfg, None, ex).items() if k != c.id}
        hits = search_windows([F.bg], wins, cfg, None, ex)
        bg = float(max(0.0, hits.score.max())) if len(hits.score) else 0.0
        rr = rr_bg = None
        if p.rerank != "none" or p.rr_only or p.novelty_gamma > 0:
            cand = sorted(raw, key=lambda k: -raw[k])[: p.k] if not p.rr_only else set(raw)
            rr = rerank_distances(F.lib, wins[0].z, kind, cfg.rerank_band, cand, None, ex)
        if math.isfinite(p.ratio_max) or p.rr_only_ratio:
            hz = [F.z_bg[F.bg_index[(s, int(t))]] for s, t in zip(hits.service, hits.ts) if (s, int(t)) in F.bg_index]
            if hz:
                rr_bg = float(distances(kind, wins[0].z, np.stack(hz)).min())
        decide_and_rank(raw, bg, all_ids - {c.id}, p, rr, rr_bg, float(np.linalg.norm(wins[0].z)))
        lat.append(time.perf_counter() - a)
    return {"query_ms_p50": float(np.percentile(lat, 50) * 1000), "query_ms_p99": float(np.percentile(lat, 99) * 1000)}


def variants_from(params: dict) -> dict:
    out = {}
    for name, d in params.items():
        d = dict(d)
        beta = d.pop("beta")
        if d.get("ratio_max") in (None, "inf", "Infinity"):
            d["ratio_max"] = math.inf
        out[name] = (HybridParams(**d), float(beta))
    return out


def run_systems(feats: dict, variants: dict, w_metrics: float) -> dict:
    """feats: name -> Featurized. Thresholds transfer from the next system (as in v0.2)."""
    betas = sorted({b for _, b in variants.values()})
    pre = {name: Pre(F, w_metrics, betas) for name, F in feats.items()}
    own = {name: {v: evaluate(D, p, b) for v, (p, b) in variants.items()} for name, D in pre.items()}
    names = list(feats)
    out = {}
    for i, name in enumerate(names):
        donor = names[(i + 1) % len(names)] if len(names) > 1 else name
        F = feats[name]
        res = {}
        for v, (p, b) in variants.items():
            r = evaluate(pre[name], p, b, tau=own[donor][v]["tau_own_p10"])
            cfg = EngineConfig(w_metrics=w_metrics, magnitude_beta=b, rerank_k=p.k, rerank_band=3)
            r.update(latency(F, cfg, p))
            lib = F.lib
            base = lib.M.nbytes + lib.L.nbytes + lib.ts.nbytes + lib._peak.nbytes
            extra = (lib.zwin.nbytes if (p.rerank != "none" or p.rr_only or p.novelty_gamma > 0) else 0)                 + (lib.mnorm.nbytes if b > 0 else 0)
            r["library_bytes_per_window"] = (base + extra) / len(lib)
            r["tau_from"] = donor
            res[v] = r
        out[name] = res
    return out
