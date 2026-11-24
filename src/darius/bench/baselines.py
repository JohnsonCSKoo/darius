"""Baselines. Each exposes incident_scores(query) -> {incident id: best score}, the
same contract the darius methods use, so one scorer ranks them all.

MassBaseline      matrix-profile distance profile (MASS): mean per-role Pearson
                  correlation of the raw 5-min subsequence against every 10 s offset
                  of every service's raw series.
JaccardBaseline   Drain3 template-set Jaccard, exact scan.
MinHashBaseline   128-permutation MinHash, 32x4 LSH banding; windows that are not
                  LSH candidates score nothing.
DtwBaseline       dependent DTW (Sakoe band 3) on seasonal z-scores. Like the
                  darius library it only scans incident windows (a full-history
                  DTW scan is not tractable).

An incident's score is the best score of any window/offset ending in
[start, end + pad] that passes the query's time filters.
"""

from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from ..config import STEP_S, STRIDE_STEPS, WINDOW_STEPS
from ..featurize import window_counts
from .data import Prepared


def _allowed(ts, svc, row_svc, ts_max, exclude):
    m = np.ones(len(ts), bool)
    if ts_max is not None:
        m &= ts <= ts_max
    if exclude is not None and exclude[0] == row_svc:
        m &= ~((ts >= exclude[1]) & (ts <= exclude[2]))
    return m


class _PerIncident:
    """Precomputed index ranges of each incident inside a service's score array."""

    def _ranges(self, ts_by_svc, incidents, pad):
        self.ranges = []
        for inc in incidents:
            ts = ts_by_svc[inc["service"]]
            a = int(np.searchsorted(ts, inc["start"], "left"))
            b = int(np.searchsorted(ts, inc["end"] + pad, "right"))
            self.ranges.append((inc["id"], inc["service"], a, b))

    def _reduce(self, scores_by_svc):
        out = {}
        for iid, svc, a, b in self.ranges:
            seg = scores_by_svc[svc][a:b]
            if len(seg):
                v = float(seg.max())
                if np.isfinite(v):
                    out[iid] = v
        return out


class MassBaseline(_PerIncident):
    name = "MASS (matrix profile)"

    def __init__(self, P: Prepared, incidents, pad):
        self.P = P
        self.win, self.std, self.ts = {}, {}, {}
        for svc in P.ds.services:
            x = P.ds.metrics[svc].astype(np.float64)
            win = sliding_window_view(x, WINDOW_STEPS, axis=0)           # (T-29, R, 30)
            self.win[svc] = win
            self.std[svc] = win.std(axis=2)
            self.ts[svc] = P.ds.ts0 + (np.arange(win.shape[0]) + WINDOW_STEPS - 1) * STEP_S
        self._ranges(self.ts, incidents, pad)

    def incident_scores(self, svc, ts, ts_max, exclude):
        end = (ts - self.P.ds.ts0) // STEP_S
        q = self.P.ds.metrics[svc][end - WINDOW_STEPS + 1:end + 1].astype(np.float64)
        qs = q.std(0)
        valid = qs > 1e-9 * (np.abs(q).mean(0) + 1e-12)
        zq = np.where(valid, (q - q.mean(0)) / np.where(valid, qs, 1), 0)
        needed = {s for _, s, _, _ in self.ranges}
        scores = {}
        for s in needed:
            win, sd = self.win[s], self.std[s]
            corr = np.zeros(win.shape[0])
            for r in np.flatnonzero(valid):
                dot = win[:, r, :] @ zq[:, r]
                corr += np.where(sd[:, r] > 1e-12, dot / (WINDOW_STEPS * np.maximum(sd[:, r], 1e-12)), 0)
            corr /= max(1, valid.sum())
            corr[~_allowed(self.ts[s], svc, s, ts_max, exclude)] = -np.inf
            scores[s] = corr
        return self._reduce(scores)


class _SetBase(_PerIncident):
    def __init__(self, P: Prepared, incidents, pad):
        self.P = P
        self.sets = {svc: window_counts(P.step_counts[svc], P.end_idx) > 0 for svc in P.ds.services}
        self._ranges(P.ts, incidents, pad)

    def query_set(self, svc, ts):
        return self.sets[svc][self.P.row_of(ts)]


class JaccardBaseline(_SetBase):
    name = "Template-set Jaccard"

    def incident_scores(self, svc, ts, ts_max, exclude):
        q = self.query_set(svc, ts).astype(np.float32)
        scores = {}
        for s, B in self.sets.items():
            inter = B.astype(np.float32) @ q
            union = B.sum(1) + q.sum() - inter
            j = np.where(union > 0, inter / np.maximum(union, 1), 0)
            j[~_allowed(self.P.ts[s], svc, s, ts_max, exclude)] = -np.inf
            scores[s] = j
        return self._reduce(scores)


class MinHashBaseline(_SetBase):
    name = "MinHash LSH"

    def __init__(self, P, incidents, pad, perms=128, bands=32, seed=3):
        super().__init__(P, incidents, pad)
        self.bands, self.rows = bands, perms // bands
        rng = np.random.default_rng(seed)
        C = next(iter(self.sets.values())).shape[1]
        self.H = rng.integers(0, 2**31 - 1, size=(C, perms), dtype=np.int64)
        self.sig, self.keys = {}, {}
        for s, B in self.sets.items():
            sig = np.empty((len(B), perms), np.int64)
            for a in range(0, len(B), 1024):
                b = B[a:a + 1024]
                sig[a:a + 1024] = np.where(b[:, :, None], self.H[None], np.iinfo(np.int64).max).min(1)
            self.sig[s] = sig
            self.keys[s] = self._band_keys(sig)

    def _band_keys(self, sig):
        g = sig.reshape(len(sig), self.bands, self.rows)
        mult = np.array([1, 1_000_003, 998_244_353, 1_000_000_007], dtype=np.int64)[: self.rows]
        return (g * mult).sum(2)

    def incident_scores(self, svc, ts, ts_max, exclude):
        row = self.P.row_of(ts)
        qsig, qkey = self.sig[svc][row], self.keys[svc][row]
        scores = {}
        for s in self.sets:
            cand = (self.keys[s] == qkey[None]).any(1)
            est = np.where(cand, (self.sig[s] == qsig[None]).mean(1), -np.inf)
            est[~_allowed(self.P.ts[s], svc, s, ts_max, exclude)] = -np.inf
            scores[s] = est
        return self._reduce(scores)


class DtwBaseline:
    name = "DTW-kNN"

    def __init__(self, P: Prepared, incidents, pad: int, band: int = 3):
        self.P, self.band = P, band
        self.views = {s: sliding_window_view(P.z[s], (WINDOW_STEPS, P.z[s].shape[1]))[:, 0] for s in P.ds.services}
        svcs, tss, wins, ids = [], [], [], []
        for inc in incidents:
            ts = P.ts[inc["service"]]
            rows = np.flatnonzero((ts >= inc["start"]) & (ts <= inc["end"] + pad))
            svcs.append(np.full(len(rows), inc["service"], dtype=object)); tss.append(ts[rows])
            ids.append(np.full(len(rows), inc["id"], dtype=object))
            wins.append(self.views[inc["service"]][P.end_idx[rows] - (WINDOW_STEPS - 1)])
        self.svc = np.concatenate(svcs); self.ts = np.concatenate(tss); self.ids = np.concatenate(ids)
        self.win = np.concatenate(wins).astype(np.float32)            # (N, 30, R)

    def _dtw(self, q, win):
        n, b = WINDOW_STEPS, self.band
        D = np.full((len(win), n + 1, n + 1), np.inf, np.float32)
        D[:, 0, 0] = 0
        for i in range(1, n + 1):
            for j in range(max(1, i - b), min(n, i + b) + 1):
                cost = ((win[:, j - 1] - q[i - 1]) ** 2).sum(1)
                D[:, i, j] = cost + np.minimum(np.minimum(D[:, i - 1, j], D[:, i, j - 1]), D[:, i - 1, j - 1])
        return np.sqrt(D[:, n, n])

    def incident_scores(self, svc, ts, ts_max, exclude):
        row = self.P.row_of(ts)
        q = self.views[svc][self.P.end_idx[row] - (WINDOW_STEPS - 1)]
        m = np.ones(len(self.ts), bool)
        if ts_max is not None:
            m &= self.ts <= ts_max
        if exclude is not None:
            m &= ~((self.svc == exclude[0]) & (self.ts >= exclude[1]) & (self.ts <= exclude[2]))
        idx = np.flatnonzero(m)
        score = -self._dtw(q, self.win[idx])
        out = {}
        for k in np.argsort(-score):
            iid = self.ids[idx[k]]
            if iid not in out:
                out[iid] = float(score[k])
        return out
