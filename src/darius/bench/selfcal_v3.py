"""Does a configuration still work with the product's self-calibrated threshold?

The product sets tau at the 95th percentile of decision scores for ~200 anomalous
(peak |z| >= 3) windows outside labelled incidents (engine.calibrate). The dev-split
benchmarks use a label-based tau (p10 of repeats) instead. This scores the synthetic
test fleet at the self-calibrated tau. Odd-index look-alike events are kept out of the
calibration sample and are the only look-alikes counted.
"""

from __future__ import annotations

import numpy as np

from ..query import map_incidents
from ..rerank import VETO_DROP, decide_and_rank
from .hybrid import Precomputed
from .run import PAD, _incidents


class _Calib:
    """Split stand-in whose queries are calibration windows."""

    def __init__(self, S, queries):
        self.P, self.lib, self.tiered, self.queries = S.P, S.lib, S.tiered, queries


def calibration_queries(S, n: int = 200, seed: int = 0) -> tuple[list, set]:
    rng = np.random.default_rng(seed)
    P = S.P
    looks = [q for q in S.queries if q["kind"] != "incident"]
    held = {(q["service"], q["ts"]) for i, q in enumerate(looks) if i % 2 == 1}
    pool = []
    for svc in P.ds.services:
        ts = P.ts[svc]
        ok = P.peak[svc] >= 3.0
        ok[:2] = False
        for inc in P.ds.incidents:
            if inc["service"] == svc:
                ok &= ~((ts >= inc["start"] - 3600) & (ts <= inc["end"] + PAD + 3600))
        for s, t in held:
            if s == svc:
                ok &= ~((ts >= t - 3600) & (ts <= t + 3600))
        pool += [(svc, int(r)) for r in np.flatnonzero(ok)]
    picks = rng.choice(len(pool), size=min(n, len(pool)), replace=False)
    qs = []
    for i in picks:
        svc, row = pool[i]
        t = int(P.ts[svc][row])
        qs.append({"kind": "calibration", "service": svc, "row": row, "wts": t, "ts": t, "type": None, "id": None,
                   "variant": None, "exclude": (svc, t - 6 * 3600, t + 6 * 3600)})
    return qs, held


def _decisions(D: Precomputed, queries, p, beta, incs) -> list[float]:
    kind = p.rerank if p.rerank != "none" else "dtw"
    out = []
    for qi, q in enumerate(queries):
        kn = [i for i in incs if i.end <= q["wts"]]
        ids = map_incidents(D.hits[qi], kn, PAD)
        free = np.array([x is None for x in ids], bool)
        bg = float(max(0.0, D.hits[qi].score[free].max())) if free.any() else 0.0
        hd = D.hit_d[kind][qi]
        rr_bg = float(hd[free].min()) if (free.any() and len(hd)) else None
        rr = D.rr[kind][qi] if (p.rerank != "none" or p.novelty_gamma > 0 or p.rr_only) else None
        _, dec, veto = decide_and_rank(D.inc[beta][qi], bg, {i.id for i in kn}, p, rr, rr_bg, D.qnorm[qi])
        out.append(dec - (VETO_DROP if veto else 0.0))
    return out


def self_calibrated(S, D_test: Precomputed, variants: dict, w_metrics: float, q: float = 0.95) -> dict:
    """variants: name -> (HybridParams, beta). Metrics on the synthetic test fleet at the
    self-calibrated tau (repeats = incident queries with an earlier same-type incident)."""
    cal_q, held = calibration_queries(S)
    betas = sorted({b for _, b in variants.values()})
    Dc = Precomputed(_Calib(S, cal_q), w_metrics, betas)
    incs = _incidents(S.P)
    out = {}
    for name, (p, b) in variants.items():
        tau = float(np.quantile(_decisions(Dc, cal_q, p, b, incs), q))
        dec = _decisions(D_test, S.queries, p, b, incs)
        rep, look = [], []
        for d, tq in zip(dec, S.queries):
            if tq["kind"] == "incident":
                if any(i.tags["type"] == tq["type"] and i.end <= tq["wts"] for i in incs):
                    rep.append(d >= tau)
            elif (tq["service"], tq["ts"]) in held:
                look.append(d >= tau)
        out[name] = {"tau_self": tau, "repeat_pass@tau_self": float(np.mean(rep)),
                     "heldout_lookalike_pass@tau_self": float(np.mean(look)), "heldout_lookalikes": len(look)}
    return out


class SelfCal:
    """Calibration sample built once on a fleet; evaluate(target, p, beta) gives the
    self-calibrated tau and the pass rates on `target` (the same fleet or another one)."""

    def __init__(self, S, w_metrics: float, betas, q: float = 0.95):
        self.S, self.q = S, q
        self.cal_q, self.held = calibration_queries(S)
        self.Dc = Precomputed(_Calib(S, self.cal_q), w_metrics, betas)
        self.incs = _incidents(S.P)

    def tau(self, p, b) -> float:
        return float(np.quantile(_decisions(self.Dc, self.cal_q, p, b, self.incs), self.q))

    def evaluate(self, S_target, D_target: Precomputed, p, b) -> dict:
        tau = self.tau(p, b)
        incs = _incidents(S_target.P)
        looks = [q for q in S_target.queries if q["kind"] != "incident"]
        held = {(q["service"], q["ts"]) for i, q in enumerate(looks) if i % 2 == 1}
        dec = _decisions(D_target, S_target.queries, p, b, incs)
        rep, look = [], []
        for d, tq in zip(dec, S_target.queries):
            if tq["kind"] == "incident":
                if any(i.tags["type"] == tq["type"] and i.end <= tq["wts"] for i in incs):
                    rep.append(d >= tau)
            elif (tq["service"], tq["ts"]) in held:
                look.append(d >= tau)
        return {"tau_self": tau, "repeat_pass@tau_self": float(np.mean(rep)),
                "heldout_lookalike_pass@tau_self": float(np.mean(look)), "heldout_lookalikes": len(look)}
