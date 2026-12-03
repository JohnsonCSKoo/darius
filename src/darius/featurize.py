"""Window featurizers.

Metrics: robust z-score against a seasonal baseline -> 30 levels + 29 deltas per
role -> fixed orthogonal projection to METRIC_DIM -> soft normalise.

Logs: Drain3 templates -> per-window template counts -> log1p * IDF -> signed
feature hashing to LOG_DIM -> soft normalise.

Soft normalise = v / max(|v|, floor); floor 0 (default) is plain L2. Scores are
inner products, at most 1.

Batch functions (used by the benchmark) and streaming classes (used by the
server) share the same rules so their vectors agree.
"""

from __future__ import annotations

import hashlib
import math
import re
import warnings
from collections import defaultdict

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from . import config as _config
from .config import LOG_DIM, LOG_NORM_FLOOR, METRIC_DIM, METRIC_NORM_FLOOR, N_ROLES, STEP_S, WINDOW_STEPS, Z_CLIP

HOUR_S = 3600
SAMPLES_PER_HOUR = HOUR_S // STEP_S
MAD_K = 1.4826
_RAW_DIM = N_ROLES * (2 * WINDOW_STEPS - 1)
_PROJ_SEED = 0x0DA1A5


# --------------------------------------------------------------------------- baseline

MIN_BUCKET_COVERAGE = 0.5      # a role needs samples in half the steps of an hour to enter the baseline


def _bucket_stats(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per-role median and MAD of one hour; NaN (missing) samples are ignored, and a role
    seen in fewer than MIN_BUCKET_COVERAGE of the steps gets NaN (no baseline from it).
    Earlier versions filled missing samples with 0 first, so an hour with a scrape gap
    became a baseline near 0 and real values after it z-scored at the clip."""
    values = np.asarray(values, dtype=np.float64)
    ok = np.isfinite(values)
    enough = ok.mean(axis=0) >= MIN_BUCKET_COVERAGE
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        med = np.nanmedian(values, axis=0)
        mad = np.nanmedian(np.abs(values - med), axis=0)
    med = np.where(enough, med, np.nan)
    mad = np.where(enough, mad, np.nan)
    return med, mad


# v0.6 baseline options (EngineConfig.baseline). "v05" is the v0.5 behaviour.
#   between  scale also covers how much the hour medians that form the baseline differ
#            from each other (sqrt(within^2 + between^2)); within-hour MAD alone is tiny
#            for smooth metrics, so ordinary hour-to-hour drift z-scored at the clip.
#   shift    level correction after a sustained shift (restart, redeploy): when each of
#            the last SHIFT_HOURS complete hours sat more than SHIFT_K seasonal scales
#            away from its own seasonal baseline on the same side, the role's median
#            becomes the median of those hours. Deviations are always measured against
#            the seasonal (uncorrected) baseline, so the correction holds for as long as
#            the shift does and stops once the seasonal baseline has caught up.
BASELINE_MODES = ("v05", "between", "shift", "between+shift")
SHIFT_HOURS = 3
SHIFT_K = 3.0


def _seasonal(b: int, stats: dict, between: bool):
    med = scale = None
    for lags in ((168, 336, 504, 672), (24, 48, 72), (1, 2, 3)):
        found = [stats[b - lag] for lag in lags if (b - lag) in stats]
        if not found:
            continue
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            meds = np.stack([f[0] for f in found])
            m = np.nanmedian(meds, axis=0)
            d = np.nanmedian(np.stack([f[1] for f in found]), axis=0)
            sc = _scale(m, d)
            if between and len(found) > 1:
                spread = np.nan_to_num(MAD_K * np.nanmedian(np.abs(meds - m), axis=0))
                sc = np.sqrt(sc * sc + spread * spread)
        if med is None:
            med, scale = m, sc
        else:
            fill = np.isnan(med)
            med, scale = np.where(fill, m, med), np.where(fill, sc, scale)
        if not np.isnan(med).any():
            break
    if med is None:
        return None
    return med, scale


def _shifted(b: int, base, stats: dict, devs: dict):
    """Apply the sustained-shift level correction to a seasonal baseline (see above)."""
    lags = range(1, SHIFT_HOURS + 1)
    if base is None or any((b - k) not in devs or (b - k) not in stats for k in lags):
        return base
    D = np.stack([devs[b - k] for k in lags])
    move = np.all(D > SHIFT_K, axis=0) | np.all(D < -SHIFT_K, axis=0)
    if not move.any():
        return base
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        recent = np.nanmedian(np.stack([stats[b - k][0] for k in lags]), axis=0)
    return np.where(move & np.isfinite(recent), recent, base[0]), base[1]


def _deviation(med_b: np.ndarray, seasonal) -> np.ndarray:
    """How far a finished hour's median sat from its seasonal baseline, in scales."""
    if seasonal is None:
        return np.zeros_like(med_b)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.nan_to_num((med_b - seasonal[0]) / seasonal[1])


def baseline_for_bucket(b: int, stats: dict[int, tuple[np.ndarray, np.ndarray]], mode: str = "v05",
                        devs: dict | None = None):
    """Seasonal baseline for hour-bucket b, using only buckets strictly before b.

    Preference, per role: same hour-of-week over the previous 4 weeks, then same
    hour-of-day over the previous 3 days, then the previous 3 hours. Returns
    (median, scale) with NaN for roles that have no baseline yet, or None.
    mode: see BASELINE_MODES; "shift" needs devs (bucket -> deviation, see _deviation).
    """
    base = _seasonal(b, stats, "between" in mode)
    if "shift" in mode and devs is not None:
        base = _shifted(b, base, stats, devs)
    return base


def _scale(med: np.ndarray, mad: np.ndarray) -> np.ndarray:
    return np.maximum.reduce([mad * MAD_K, 0.05 * np.abs(med), np.full_like(med, 1e-3)])


def _z(values: np.ndarray, base) -> np.ndarray:
    """(values - median) / scale; missing values and roles without a baseline -> 0."""
    with np.errstate(invalid="ignore"):
        z = (values - base[0]) / base[1]
    return np.clip(np.nan_to_num(z, nan=0.0, posinf=Z_CLIP, neginf=-Z_CLIP), -Z_CLIP, Z_CLIP)


def robust_z_batch(ts0: int, values: np.ndarray, mode: str = "v05") -> np.ndarray:
    """Seasonal robust z-scores for a contiguous series sampled every STEP_S.

    values: (T, R). NaN marks a missing role and becomes z = 0.
    """
    values = np.asarray(values, dtype=np.float64)
    T = values.shape[0]
    bucket = (ts0 + np.arange(T) * STEP_S) // HOUR_S
    stats: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    bounds: dict[int, tuple[int, int]] = {}
    starts = np.flatnonzero(np.r_[True, bucket[1:] != bucket[:-1]])
    ends = np.r_[starts[1:], T]
    for s, e in zip(starts, ends):
        b = int(bucket[s])
        bounds[b] = (s, e)
        if e - s == SAMPLES_PER_HOUR:          # only complete hours feed the baseline
            stats[b] = _bucket_stats(values[s:e])
    z = np.empty_like(values)
    devs: dict[int, np.ndarray] = {}
    between = "between" in mode
    for b, (s, e) in bounds.items():            # time order
        seasonal = _seasonal(b, stats, between)
        base = _shifted(b, seasonal, stats, devs) if "shift" in mode else seasonal
        if b in stats:
            devs[b] = _deviation(stats[b][0], seasonal)
        if base is None:                        # first hour of history: self-baseline
            med, mad = _bucket_stats(values[s:e])
            base = (med, _scale(med, mad))
        z[s:e] = _z(values[s:e], base)
    return z.astype(np.float32)


class StreamingBaseline:
    """Per-service streaming version of robust_z_batch."""

    def __init__(self, keep_hours: int = 24 * 7 * 5, mode: str = "v05"):
        if mode not in BASELINE_MODES:
            raise ValueError(f"unknown baseline mode {mode!r}")
        self.mode = mode
        self.stats: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        self.devs: dict[int, np.ndarray] = {}
        self.keep_hours = keep_hours
        self._cur_bucket: int | None = None
        self._cur: list[np.ndarray] = []
        self._seasonal = None             # seasonal baseline of the current hour (for its deviation)
        self._base = None                 # baseline for the current hour (stats only change at hour edges)

    def state(self) -> dict[str, np.ndarray]:
        """Everything learned so far, as plain arrays (Engine.save)."""
        hours = np.array(sorted(self.stats), np.int64)
        none = np.zeros((0, N_ROLES))
        return {"mode": np.array(self.mode), "hours": hours,
                "med": np.stack([self.stats[h][0] for h in hours]) if len(hours) else none,
                "mad": np.stack([self.stats[h][1] for h in hours]) if len(hours) else none,
                "dev": np.stack([self.devs.get(h, np.full(N_ROLES, np.nan)) for h in hours]) if len(hours) else none,
                "cur_hour": np.array(-1 if self._cur_bucket is None else self._cur_bucket, np.int64),
                "cur": np.stack(self._cur) if self._cur else none}

    def restore(self, d: dict) -> None:
        """Take over a state(). Deviations depend on the baseline mode, so they are dropped
        when it changed; the hour medians do not."""
        hours = [int(h) for h in d["hours"]]
        self.stats = {h: (d["med"][i], d["mad"][i]) for i, h in enumerate(hours)}
        same = str(d["mode"]) == self.mode
        self.devs = {h: d["dev"][i] for i, h in enumerate(hours) if same and np.isfinite(d["dev"][i]).all()}
        if int(d["cur_hour"]) >= 0:
            self._start_hour(int(d["cur_hour"]))
            self._cur = list(d["cur"])

    def _start_hour(self, b: int) -> None:
        self._cur_bucket, self._cur = b, []
        self._seasonal = _seasonal(b, self.stats, "between" in self.mode)
        self._base = _shifted(b, self._seasonal, self.stats, self.devs) if "shift" in self.mode else self._seasonal

    def z(self, ts: int, values: np.ndarray) -> np.ndarray:
        values = np.asarray(values, dtype=np.float64)
        b = ts // HOUR_S
        if b != self._cur_bucket:
            if self._cur_bucket is not None and len(self._cur) == SAMPLES_PER_HOUR:
                st = self.stats[self._cur_bucket] = _bucket_stats(np.stack(self._cur))
                self.devs[self._cur_bucket] = _deviation(st[0], self._seasonal)
                for old in [k for k in self.stats if k < b - self.keep_hours]:
                    del self.stats[old]
                for old in [k for k in self.devs if k < b - self.keep_hours]:
                    del self.devs[old]
            self._start_hour(b)
        self._cur.append(values)
        base = self._base
        if base is None:
            med, mad = _bucket_stats(np.stack(self._cur))
            base = (med, _scale(med, mad))
        return _z(values, base).astype(np.float32)


# --------------------------------------------------------------------------- metrics

_PROJ: np.ndarray | None = None


def projection() -> np.ndarray:
    """Fixed (_RAW_DIM -> METRIC_DIM) orthonormal projection, identical on every install."""
    global _PROJ
    if _PROJ is None:
        rng = np.random.default_rng(_PROJ_SEED)
        q, _ = np.linalg.qr(rng.standard_normal((_RAW_DIM, _RAW_DIM)))
        _PROJ = q[:, :METRIC_DIM].astype(np.float32)
    return _PROJ


def _raw_window_features(win: np.ndarray) -> np.ndarray:
    """win: (N, WINDOW_STEPS, R) z-scores -> (N, _RAW_DIM), role-major levels + weighted deltas."""
    diffs = np.diff(win, axis=1) * _config.DELTA_WEIGHT
    feats = np.concatenate([win, diffs], axis=1)          # (N, 59, R)
    return feats.transpose(0, 2, 1).reshape(len(win), -1)


def _soft_norm(x: np.ndarray, floor: float) -> np.ndarray:
    n = np.linalg.norm(x, axis=1, keepdims=True)
    return x / np.maximum(n, max(floor, 1e-12))


def metric_vectors(z: np.ndarray, end_idx: np.ndarray, return_norm: bool = False):
    """Windows ending at end_idx (inclusive) of a z-score series.

    Returns (vectors (N, METRIC_DIM) float32, peak |z| per window (N,) float32).
    """
    views = sliding_window_view(z, (WINDOW_STEPS, z.shape[1]))[:, 0]   # (T-29, 30, R)
    win = views[np.asarray(end_idx) - (WINDOW_STEPS - 1)]
    raw = _raw_window_features(win)
    proj = raw @ projection()
    vec = _soft_norm(proj, METRIC_NORM_FLOOR)
    peak = np.abs(win).max(axis=(1, 2))
    if return_norm:
        return vec.astype(np.float32), peak.astype(np.float32), np.linalg.norm(proj, axis=1).astype(np.float32)
    return vec.astype(np.float32), peak.astype(np.float32)


def metric_vector(win: np.ndarray) -> tuple[np.ndarray, float]:
    """Single window (WINDOW_STEPS, R) -> (vector, peak)."""
    raw = _raw_window_features(win[None].astype(np.float32))
    return _soft_norm(raw @ projection(), METRIC_NORM_FLOOR)[0], float(np.abs(win).max())


# --------------------------------------------------------------------------- logs

_MASKS = [
    (r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", "<UUID>"),
    (r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b", "<IP>"),
    (r"\b(?:ip|node|host|web|pod|worker)-[\w-]+\b", "<HOST>"),
    (r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)*-[0-9a-f]{5,10}-[a-z0-9]{5}\b", "<POD>"),
    (r"\b0x[0-9a-fA-F]+\b", "<HEX>"),
    (r"\b[0-9a-f]{12,}\b", "<HEX>"),
    (r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?:ms|s|MB|GB|KB|%)?(?![\w.])", "<NUM>"),
]


class LogTemplater:
    """Drain3 wrapper. Masks hostnames, pods, IPs, UUIDs and numbers first, so the
    same failure on a different host lands on the same template."""

    def __init__(self, sim_th: float = 0.5):
        from drain3 import TemplateMiner
        from drain3.template_miner_config import TemplateMinerConfig

        cfg = TemplateMinerConfig()
        cfg.masking_instructions = []
        cfg.drain_sim_th = sim_th
        cfg.drain_depth = 4
        cfg.profiling_enabled = False
        cfg.parametrize_numeric_tokens = True
        self._masks = [(re.compile(p), r) for p, r in _MASKS]
        self.miner = TemplateMiner(config=cfg)

    def mask(self, line: str) -> str:
        for rx, rep in self._masks:
            line = rx.sub(rep, line)
        return line

    def template_id(self, line: str) -> int:
        return int(self.miner.add_log_message(self.mask(line))["cluster_id"])

    def template_text(self, cid: int) -> str:
        for c in self.miner.drain.clusters:
            if c.cluster_id == cid:
                return c.get_template()
        return ""


def _hash_slot(cid: int) -> tuple[int, float]:
    h = hashlib.blake2b(str(cid).encode(), digest_size=8).digest()
    v = int.from_bytes(h, "little")
    return v % LOG_DIM, 1.0 if (v >> 63) & 1 else -1.0


def hash_matrix(n_templates: int) -> np.ndarray:
    """(n_templates, LOG_DIM) signed one-hot hashing matrix for template ids 1..n."""
    m = np.zeros((n_templates + 1, LOG_DIM), dtype=np.float32)
    for cid in range(1, n_templates + 1):
        slot, sign = _hash_slot(cid)
        m[cid, slot] = sign
    return m


def window_counts(step_counts: np.ndarray, end_idx: np.ndarray) -> np.ndarray:
    """step_counts: (T, C) per-step template counts -> (N, C) counts over each window."""
    cs = np.vstack([np.zeros((1, step_counts.shape[1]), dtype=np.float64), np.cumsum(step_counts, axis=0)])
    end_idx = np.asarray(end_idx)
    return (cs[end_idx + 1] - cs[end_idx + 1 - WINDOW_STEPS]).astype(np.float32)


def idf_from_df(df: np.ndarray, n_windows: int) -> np.ndarray:
    return np.log((1.0 + n_windows) / (1.0 + df)).astype(np.float32)


def log_vectors(counts: np.ndarray, idf: np.ndarray, hmat: np.ndarray, return_norm: bool = False):
    """counts: (N, C) window template counts -> (N, LOG_DIM) normalised vectors."""
    w = np.log1p(counts) * idf[None, : counts.shape[1]]
    h = w @ hmat[: counts.shape[1]]
    v = _soft_norm(h, LOG_NORM_FLOOR).astype(np.float32)
    if return_norm:
        return v, np.linalg.norm(h, axis=1).astype(np.float32)
    return v


class StreamingLogVectorizer:
    """Running document frequencies over emitted windows; IDF evolves over time."""

    def __init__(self):
        self.df: dict[int, int] = defaultdict(int)
        self.n_windows = 0

    def vector(self, counts: dict[int, int], update: bool = True) -> np.ndarray:
        if update:
            self.n_windows += 1
            for cid, c in counts.items():
                if c > 0:
                    self.df[cid] += 1
        v = np.zeros(LOG_DIM, dtype=np.float32)
        for cid, c in counts.items():
            if c <= 0:
                continue
            idf = math.log((1.0 + self.n_windows) / (1.0 + self.df.get(cid, 0)))
            slot, sign = _hash_slot(cid)
            v[slot] += sign * math.log1p(c) * idf
        return v / max(float(np.linalg.norm(v)), LOG_NORM_FLOOR, 1e-12)
