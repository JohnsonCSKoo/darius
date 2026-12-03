"""The last-hour view (EngineConfig.second_view = "last_hour", off by default).

The seasonal baseline asks "is this unusual for this hour of the week?". This view asks
"what changed compared with the hour before?". It only re-orders the listed incidents;
results/v10/protocol.md says what it does and why these constants.
"""

from __future__ import annotations

import warnings

import numpy as np

from .config import N_ROLES, WINDOW_STEPS, Z_CLIP
from .featurize import MAD_K, MIN_BUCKET_COVERAGE

REF_STEPS = 360                        # the 60 minutes before the window
RAW_STEPS = REF_STEPS + WINDOW_STEPS
EARLY, LATE = 120, 60                  # first 20 and last 10 minutes of that hour
MOVED = 3.0                            # scales; the |z| the engine calls anomalous


def _center_scale(r: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Median and scale per role; NaN where under half of the steps have data."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        m = np.nanmedian(r, axis=0)
        mad = np.nanmedian(np.abs(r - m), axis=0)
        sd = np.nanstd(r, axis=0)
    ok = np.isfinite(r).mean(axis=0) >= MIN_BUCKET_COVERAGE
    s = np.maximum.reduce([MAD_K * mad, 0.5 * sd, 0.05 * np.abs(m), np.full_like(m, 1e-3)])
    return np.where(ok, m, np.nan), np.where(ok, s, np.nan)


def last_hour_z(raw: np.ndarray | None, fallback: bool = True) -> tuple[np.ndarray | None, str | None]:
    """raw: (390, R) step values, the reference hour then the window; NaN = missing.
    -> ((30, R) z window, None), or (None, why the seasonal view is used alone)."""
    if raw is None or len(raw) < RAW_STEPS:
        return None, "no raw data"
    raw = np.asarray(raw[-RAW_STEPS:], np.float64)
    ref, win = raw[:REF_STEPS], raw[REF_STEPS:]
    m, s = _center_scale(ref)
    if not np.isfinite(m).any() or not np.isfinite(win).any():
        return None, "too little data in the last hour"
    z = np.clip(np.nan_to_num((win - m) / s), -Z_CLIP, Z_CLIP).astype(np.float32)
    if fallback:
        me, se = _center_scale(ref[:EARLY])
        ml, _ = _center_scale(ref[-LATE:])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            before, now = (ml - me) / se, (np.nanmedian(win, axis=0) - me) / se
        if np.any((np.abs(before) >= MOVED) & (np.abs(now) >= MOVED) & (np.sign(before) == np.sign(now))):
            return None, "already running in the last hour"
        if np.abs(z).max() < MOVED:
            return None, "nothing changed against the last hour"
    return z, None


def library_view(raws: np.ndarray) -> dict[str, np.ndarray]:
    """The second view of labelled windows: raws (N, 390, R) -> z (fp16), vector, size.
    Windows without one have size 0."""
    from .featurize import metric_vector
    from .rerank import window_size
    n = len(raws)
    out = empty_view(n)
    for i in range(n):
        z, _ = last_hour_z(raws[i])
        if z is not None:
            out["z"][i], out["m"][i], out["size"][i] = z, metric_vector(z)[0], window_size(z)
    return out


def empty_view(n: int) -> dict[str, np.ndarray]:
    from .config import METRIC_DIM
    return {"z": np.zeros((n, WINDOW_STEPS, N_ROLES), np.float16), "m": np.zeros((n, METRIC_DIM), np.float32),
            "size": np.zeros(n, np.float32)}


def rank(library, z: np.ndarray, l: np.ndarray, cfg, seasonal: list, ts_max=None, exclude=None) -> list:
    """Merge the seasonal order with the last-hour order of the same incidents."""
    from .featurize import metric_vector
    from .rerank import apply_magnitude, blend, distances, magnitude_factor, per_incident_min, window_size
    from .segments import fuse
    v = library.second
    if v is None or not len(library) or not seasonal:
        return seasonal
    mask = v["size"] > 0
    allowed = library.ts_mask(ts_max, exclude)
    if allowed is not None:
        mask = mask & allowed
    rows = np.flatnonzero(mask)
    if not len(rows):
        return seasonal
    s = fuse(v["m"][rows] @ metric_vector(z)[0], library.L[rows] @ l.astype(np.float32), l, cfg.w_metrics)
    if cfg.magnitude_beta > 0:
        s = apply_magnitude(s, magnitude_factor(float(window_size(z)), v["size"][rows], cfg.magnitude_beta))
    codes = getattr(library, "_incident_codes", None)                     # the library is rebuilt on every label
    if codes is None:
        codes = library._incident_codes = np.unique(np.asarray(library.incident).astype(str), return_inverse=True)
    ids, code = codes[0], codes[1][rows]
    best = np.full(len(ids), -np.inf, np.float32)
    np.maximum.at(best, code, s)
    known = set(seasonal)
    order = [str(ids[i]) for i in np.argsort(-best, kind="stable") if np.isfinite(best[i])]
    order = [k for k in order if k in known]
    if cfg.rerank != "none" and order:
        pick = np.isin(code, np.searchsorted(ids, order[: cfg.rerank_k]))
        d = per_incident_min(distances(cfg.rerank, z, v["z"][rows[pick]].astype(np.float32), cfg.rerank_band),
                             ids[code[pick]].astype(object))
        order = blend(order, d, cfg.rerank_k, cfg.rerank_alpha, cfg.rerank_rrf_c)
    r1 = {k: i + 1 for i, k in enumerate(seasonal)}
    r2 = {k: i + 1 for i, k in enumerate(order)}
    c = cfg.rerank_rrf_c
    return sorted(seasonal, key=lambda k: (-(1 / (c + r1[k]) + 1 / (c + r2.get(k, r1[k]))), r1[k]))
