"""v0.3 hybrid: darius gates, a magnitude-aware reranker re-orders the shortlist.

Shared by the product query path and both benchmarks so they cannot drift apart.

  gate      the repeat-vs-new decision is darius's contrast score against the
            (self-calibrated) threshold; the reranker never changes it
  shortlist darius's top K eligible incidents
  rerank    each candidate scored by its best-matching z-score window (30 steps x 8
            roles, not normalised), DTW (Sakoe band) or plain Euclidean
  blend     final = alpha / (c + rank_darius) + (1 - alpha) / (c + rank_reranker)
  extra A   magnitude: positive darius scores x exp(-beta |log(size_alert / size_incident)|),
            size = pre-normalisation norm of the metric window
  extra B   ratio veto: d(alert, best shortlisted incident) / d(alert, nearest unlabelled
            history window) > ratio_max -> no match is confident. (Dividing by a per-query constant
            cannot re-order candidates, so the ratio only acts on the decision.)
  novelty   (v0.4) decision -= gamma * d_best / |z_alert|: the relative magnitude-aware
            mismatch to the closest shortlisted incident. A never-seen fault type tends
            to match a known incident's direction but not its size or shape in z units.
            Needs no fault-type labels, so self-calibration still applies.
            v0.6: novelty_mode "rank" keeps the term out of the gate; it then only
            lowers the reported confidence (see query.find_matches).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .config import WINDOW_STEPS


# ---------------------------------------------------------------------------- distances

try:                                   # optional compiled DTW (pip install numba)
    from numba import njit

    @njit(cache=True, fastmath=True)
    def _dtw_numba(q, W, band):
        n = q.shape[0]
        out = np.empty(W.shape[0], np.float32)
        D = np.empty((n + 1, n + 1), np.float32)
        for k in range(W.shape[0]):
            D[:, :] = np.inf
            D[0, 0] = 0.0
            for i in range(1, n + 1):
                for j in range(max(1, i - band), min(n, i + band) + 1):
                    c = 0.0
                    for r in range(q.shape[1]):
                        d = W[k, j - 1, r] - q[i - 1, r]
                        c += d * d
                    D[i, j] = c + min(D[i - 1, j], D[i, j - 1], D[i - 1, j - 1])
            out[k] = np.sqrt(D[n, n])
        return out
except ImportError:                    # pragma: no cover
    _dtw_numba = None


def dtw_distances(q: np.ndarray, W: np.ndarray, band: int = 3) -> np.ndarray:
    """Dependent multivariate DTW with a Sakoe-Chiba band. q: (T, R), W: (N, T, R)."""
    W = np.asarray(W, np.float32)
    q = np.asarray(q, np.float32)
    n = q.shape[0]
    if len(W) == 0:
        return np.zeros(0, np.float32)
    if _dtw_numba is not None:
        return _dtw_numba(np.ascontiguousarray(q), np.ascontiguousarray(W), int(band))
    D = np.full((len(W), n + 1, n + 1), np.inf, np.float32)
    D[:, 0, 0] = 0
    for i in range(1, n + 1):
        lo, hi = max(1, i - band), min(n, i + band)
        cost = ((W[:, lo - 1:hi] - q[i - 1][None, None, :]) ** 2).sum(2)     # (N, hi-lo+1)
        for k, j in enumerate(range(lo, hi + 1)):
            D[:, i, j] = cost[:, k] + np.minimum(np.minimum(D[:, i - 1, j], D[:, i, j - 1]), D[:, i - 1, j - 1])
    return np.sqrt(D[:, n, n])


def euclid_distances(q: np.ndarray, W: np.ndarray) -> np.ndarray:
    W = np.asarray(W, np.float32)
    if len(W) == 0:
        return np.zeros(0, np.float32)
    return np.sqrt(((W - np.asarray(q, np.float32)[None]) ** 2).sum(axis=(1, 2)))


def distances(kind: str, q: np.ndarray, W: np.ndarray, band: int = 3) -> np.ndarray:
    if kind == "dtw":
        return dtw_distances(q, W, band)
    if kind == "euclid":
        return euclid_distances(q, W)
    raise ValueError(f"unknown reranker {kind!r}")


def per_incident_min(dist: np.ndarray, ids: np.ndarray) -> dict:
    out: dict = {}
    for d, k in zip(dist.tolist(), ids.tolist()):
        if k not in out or d < out[k]:
            out[k] = d
    return out


# ---------------------------------------------------------------------------- magnitude

def window_size(zwin: np.ndarray) -> np.ndarray:
    """Pre-normalisation norm of the metric vector for z windows (N, 30, R) or (30, R)."""
    from .featurize import _raw_window_features, projection
    w = np.asarray(zwin, np.float32)
    single = w.ndim == 2
    if single:
        w = w[None]
    n = np.linalg.norm(_raw_window_features(w) @ projection(), axis=1)
    return n[0] if single else n


def magnitude_factor(size_q: float, size_c: np.ndarray, beta: float) -> np.ndarray:
    size_c = np.asarray(size_c, np.float32)
    if beta <= 0:
        return np.ones_like(size_c)
    r = np.log((float(size_q) + 1e-6) / (size_c + 1e-6))
    return np.exp(-beta * np.abs(r)).astype(np.float32)


def apply_magnitude(scores: np.ndarray, factor: np.ndarray) -> np.ndarray:
    """Shrink positive similarities; a negative score is left alone (scaling it toward
    zero would raise it)."""
    return np.where(scores > 0, scores * factor, scores)


# ---------------------------------------------------------------------------- decision + order

@dataclass
class HybridParams:
    penalty: float = 0.0
    mode: str = "subtract"
    rerank: str = "none"           # none | dtw | euclid
    k: int = 20
    alpha: float = 0.5
    c: float = 5.0
    ratio_max: float = math.inf    # extra B veto; inf = off
    rr_only: bool = False          # reranker ranks and decides alone (DTW-kNN baselines)
    rr_only_ratio: bool = False    # ... deciding by the ratio test instead of raw distance
    novelty_gamma: float = 0.0     # v0.4: decision -= gamma * d_best / |z_alert|
    novelty_mode: str = "gate"     # v0.6: gate | rank (rank: the decision is left alone)


VETO_DROP = 100.0                  # vetoed answers are pushed below every real score
LIVE_EPS = 0.01                    # v0.8: a role is live in a window if any |z| exceeds this


def live_mask(z: np.ndarray) -> np.ndarray:
    """v0.9: per role, any |z| > LIVE_EPS over the window."""
    return (np.abs(np.nan_to_num(np.asarray(z, np.float32))) > LIVE_EPS).any(axis=0)


def live_roles(z: np.ndarray | None) -> int:
    """v0.8: roles with any |z| > LIVE_EPS over the window. Dead roles (missing, or constant:
    a constant equals its own median) z-score to exactly 0."""
    if z is None:
        return 0
    return int(live_mask(z).sum())


def blend(order: list, dist: dict, k: int, alpha: float, c: float) -> list:
    """Re-order the first k ids by rank fusion with the reranker's distances."""
    short = order[:k]
    if not short:
        return order
    by_r = sorted(short, key=lambda x: (dist.get(x, math.inf), short.index(x)))
    r_rank = {x: i + 1 for i, x in enumerate(by_r)}
    score = {x: alpha / (c + i + 1) + (1 - alpha) / (c + r_rank[x]) for i, x in enumerate(short)}
    return sorted(short, key=lambda x: (-score[x], short.index(x))) + order[k:]


def novelty_term(order: list, rr: dict | None, k: int, qnorm: float | None) -> float | None:
    """d(alert, closest of the first k candidates) / |z_alert|, or None when not computable."""
    if not rr or not qnorm:
        return None
    short = [x for x in order[:k] if x in rr]
    if not short:
        return None
    return min(rr[x] for x in short) / max(qnorm, 1e-6)


def decide_and_rank(inc_raw: dict, bg: float, eligible, p: HybridParams,
                    rr: dict | None = None, rr_bg: float | None = None,
                    qnorm: float | None = None) -> tuple[list, float, bool]:
    """-> (ordered incident ids, decision score, vetoed).

    inc_raw: darius score per incident (magnitude already applied when enabled).
    rr: reranker distance per incident; rr_bg: distance to nearest unlabelled history window.
    qnorm: Frobenius norm of the alert's z window (novelty term).
    The decision score is darius's contrast score (or, for rr_only, minus distance/ratio),
    minus the novelty term when gamma > 0.
    """
    from .query import contrast
    if p.rr_only:
        ids = [k for k in (rr or {}) if k in eligible]
        order = sorted(ids, key=lambda k: rr[k])
        if not order:
            return [], -1e9, False
        best = rr[order[0]]
        if p.rr_only_ratio:
            return order, -(best / max(rr_bg or 0.0, 1e-6)), False
        return order, -best, False
    scores = {k: contrast(v, bg, p.penalty, p.mode) for k, v in inc_raw.items() if k in eligible}
    order = sorted(scores, key=lambda k: -scores[k])
    if not order:
        return [], -1e9, False
    decision = scores[order[0]]
    vetoed = False
    if p.novelty_gamma > 0 and p.novelty_mode == "gate":
        nov = novelty_term(order, rr, p.k, qnorm)
        if nov is not None:
            decision -= p.novelty_gamma * nov
    if p.rerank != "none" and rr:
        order = blend(order, rr, p.k, p.alpha, p.c)
        if math.isfinite(p.ratio_max) and rr_bg is not None and rr_bg > 0:
            short = [x for x in order[: p.k] if x in rr]
            if short:
                vetoed = min(rr[x] for x in short) / rr_bg > p.ratio_max
    return order, decision, vetoed


def z_window(series: np.ndarray, end: int) -> np.ndarray | None:
    """(30, R) slice of a z-score series ending at step `end` (inclusive)."""
    if end < WINDOW_STEPS - 1 or end >= len(series):
        return None
    return np.nan_to_num(np.asarray(series[end - WINDOW_STEPS + 1:end + 1], np.float32))
