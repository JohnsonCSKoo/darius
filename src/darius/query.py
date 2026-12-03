"""Query path: search every container -> keep global top windows -> temporal chain
check -> map windows to incidents -> rank incidents -> threshold."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import EngineConfig
from .store import Incident, incident_type


@dataclass
class QueryWindow:
    ts: int
    m: np.ndarray
    l: np.ndarray
    z: np.ndarray | None = None       # (30, R) raw z-scores (reranker)
    size: float | None = None         # pre-normalisation metric norm (magnitude term)
    raw: np.ndarray | None = None     # (390, R) step values up to the window's end (second_view)


@dataclass
class Hits:
    service: np.ndarray     # object
    ts: np.ndarray          # int64
    score: np.ndarray       # float32
    incident: np.ndarray    # object, library hits carry their incident id, else None
    peak: np.ndarray        # float32
    size: np.ndarray        # float32 pre-normalisation metric norm, NaN where unknown (v0.6)

    @staticmethod
    def empty() -> "Hits":
        return Hits(np.zeros(0, object), np.zeros(0, np.int64), np.zeros(0, np.float32),
                    np.zeros(0, object), np.zeros(0, np.float32), np.zeros(0, np.float32))


def search_windows(containers, windows: list[QueryWindow], cfg: EngineConfig,
                   ts_max: int | None = None, exclude: tuple[str, int, int] | None = None) -> Hits:
    """windows[0] is the newest query window; windows[i] is i strides older."""
    qms = [w.m.astype(np.float32) for w in windows]
    qls = [w.l.astype(np.float32) for w in windows]
    found = []
    for seg in containers:
        if hasattr(seg, "search_parts"):            # FlatView: many segments, one scan
            found.extend(p for p in seg.search_parts(qms[0], qls[0], cfg.w_metrics, cfg.view_candidates,
                                                     ts_max, exclude) if len(p[1]))
            continue
        rows, s = seg.search(qms[0], qls[0], cfg.w_metrics, cfg.candidates, cfg.nprobe, ts_max, exclude)
        if len(rows):
            found.append((seg, rows, s))
    if not found:
        return Hits.empty()
    allscores = np.concatenate([f[2] for f in found])
    if len(allscores) > cfg.top_windows:
        cut = np.partition(allscores, len(allscores) - cfg.top_windows)[len(allscores) - cfg.top_windows]
    else:
        cut = -np.inf
    parts = []
    for seg, rows, s in found:
        sel = s >= cut
        rows, s = rows[sel], s[sel]
        if not len(rows):
            continue
        if len(windows) > 1:
            s = seg.chain(rows, qms, qls, cfg.w_metrics, cfg.temporal_slack_steps)
        inc = seg.incident[rows] if getattr(seg, "incident", None) is not None else np.full(len(rows), None, object)
        size = seg.size(rows) if hasattr(seg, "size") else np.full(len(rows), np.nan, np.float32)
        parts.append(Hits(seg.service_of(rows), seg.ts[rows].astype(np.int64), s.astype(np.float32),
                          np.asarray(inc, object), seg.peak(rows), np.asarray(size, np.float32)))
    if not parts:
        return Hits.empty()
    return Hits(*(np.concatenate([getattr(p, f) for p in parts])
                  for f in ("service", "ts", "score", "incident", "peak", "size")))


def history_magnitude(hits: Hits, qwin: "QueryWindow | None", cfg: EngineConfig) -> Hits:
    """v0.6: the magnitude term on history hits, as score_library applies it to the library.

    Without it, a labelled incident's windows found in the history segments (they are kept
    there too) and every normal window keep their unadjusted score, so a small wobble with
    a fault's direction scores like the fault: it inflates the background score, and the
    history copy of an incident can out-score its magnitude-adjusted library copy."""
    mode = getattr(cfg, "history_magnitude", "off")
    beta = getattr(cfg, "magnitude_beta", 0.0)
    if mode == "off" or beta <= 0 or qwin is None or not len(hits.score):
        return hits
    from dataclasses import replace as _replace
    from .rerank import apply_magnitude, magnitude_factor
    qpeak = float(np.abs(qwin.z).max()) if qwin.z is not None else None
    fac = np.ones(len(hits.score), np.float32)
    by_size = np.isfinite(hits.size) if (mode == "size" and qwin.size is not None) else np.zeros(len(fac), bool)
    if by_size.any():
        fac[by_size] = magnitude_factor(qwin.size, hits.size[by_size], beta)
    rest = ~by_size
    if rest.any() and qpeak is not None:
        fac[rest] = magnitude_factor(qpeak, hits.peak[rest], beta)
    return _replace(hits, score=apply_magnitude(hits.score, fac).astype(np.float32))


def map_incidents(hits: Hits, incidents: list[Incident], pad: int) -> np.ndarray:
    """Per hit, the incident id it falls into (library id wins), or None."""
    out = np.array(hits.incident, dtype=object)
    by_svc: dict[str, list[Incident]] = {}
    for inc in incidents:
        by_svc.setdefault(inc.service, []).append(inc)
    valid = {i.id for i in incidents}
    for i in range(len(out)):
        if out[i] is not None and out[i] not in valid:
            out[i] = None
    for svc, incs in by_svc.items():
        idx = np.flatnonzero((hits.service == svc) & np.array([o is None for o in out], bool))
        if not len(idx):
            continue
        t = hits.ts[idx]
        for inc in incs:
            inside = (t >= inc.start) & (t <= inc.end + pad)
            for j in idx[inside]:
                if out[j] is None:
                    out[j] = inc.id
    return out


def rank_incidents(hits: Hits, incidents: list[Incident], pad: int) -> list[tuple[str, float, int, float]]:
    """[(incident id, best score, matched ts, peak)] best first."""
    ids = map_incidents(hits, incidents, pad)
    best: dict[str, tuple[float, int, float]] = {}
    for i, inc in enumerate(ids):
        if inc is None:
            continue
        s = float(hits.score[i])
        if inc not in best or s > best[inc][0]:
            best[inc] = (s, int(hits.ts[i]), float(hits.peak[i]))
    return sorted(((k, *v) for k, v in best.items()), key=lambda r: -r[1])


def unlabelled_clusters(hits: Hits, incidents: list[Incident], pad: int, bucket_s: int = 1800):
    ids = map_incidents(hits, incidents, pad)
    best: dict[tuple[str, int], tuple[float, int]] = {}
    for i in np.flatnonzero(np.array([x is None for x in ids], bool)):
        key = (hits.service[i], int(hits.ts[i]) // bucket_s)
        s = float(hits.score[i])
        if key not in best or s > best[key][0]:
            best[key] = (s, int(hits.ts[i]))
    return sorted(((k[0], v[1], v[0]) for k, v in best.items()), key=lambda r: -r[2])


def score_library(library, windows: list[QueryWindow], cfg: EngineConfig, ts_max: int | None = None,
                  exclude=None) -> dict[str, tuple[float, int, float]]:
    """Exact score for every labelled incident: its best (temporally chained) window.
    Returns {incident id: (score, matched ts, peak)}."""
    if library is None or len(library) == 0:
        return {}
    qms = [w.m.astype(np.float32) for w in windows]
    qls = [w.l.astype(np.float32) for w in windows]
    mask = library.ts_mask(ts_max, exclude)
    rows = np.arange(len(library)) if mask is None else np.flatnonzero(mask)
    if not len(rows):
        return {}
    if len(windows) > 1:
        s = library.chain(rows, qms, qls, cfg.w_metrics, cfg.temporal_slack_steps)
    else:
        m, l = library.vectors(rows)
        from .segments import fuse
        s = fuse(m @ qms[0], l @ qls[0], qls[0], cfg.w_metrics)
    beta = getattr(cfg, "magnitude_beta", 0.0)
    if beta > 0 and windows[0].size is not None and getattr(library, "mnorm", None) is not None:
        from .rerank import apply_magnitude, magnitude_factor
        s = apply_magnitude(s, magnitude_factor(windows[0].size, library.mnorm[rows].astype(np.float32), beta))
    inc = np.asarray(library.incident)[rows]
    order = np.argsort(-s, kind="stable")
    out: dict[str, tuple[float, int, float]] = {}
    peaks = library.peak(rows)
    for j in order:
        k = inc[j]
        if k not in out:
            out[k] = (float(s[j]), int(library.ts[rows[j]]), float(peaks[j]))
    return out


def merge_rankings(*parts: dict) -> list[tuple[str, float, int, float]]:
    best: dict[str, tuple[float, int, float]] = {}
    for part in parts:
        for k, v in part.items():
            if k not in best or v[0] > best[k][0]:
                best[k] = v
    return sorted(((k, *v) for k, v in best.items()), key=lambda r: -r[1])


def background_score(hits: Hits, incidents: list[Incident], pad: int) -> float:
    """Best score among history windows that belong to no labelled incident (0 if none)."""
    if not len(hits.score):
        return 0.0
    ids = map_incidents(hits, incidents, pad)
    free = np.array([x is None for x in ids], bool)
    return float(max(0.0, hits.score[free].max())) if free.any() else 0.0


def contrast(score: float, background: float, penalty: float, mode: str = "subtract") -> float:
    bg = max(0.0, background)
    if mode == "hinge":
        return score - penalty * max(0.0, bg - score)
    return score - penalty * bg


def rerank_distances(library, qz: np.ndarray, kind: str, band: int, candidates, ts_max=None, exclude=None,
                     roles: np.ndarray | None = None) -> dict:
    """Best-window reranker distance for each candidate incident in the library."""
    from .rerank import distances, per_incident_min
    if library is None or getattr(library, "zwin", None) is None or not len(library):
        return {}
    mask = library.ts_mask(ts_max, exclude)
    inc = np.asarray(library.incident)
    by_inc = getattr(library, "_rows_by_incident", None)
    if by_inc is None:                  # the library is rebuilt on every label, so this is cached per build
        by_inc = {}
        for r, k in enumerate(inc):
            by_inc.setdefault(k, []).append(r)
        by_inc = library._rows_by_incident = {k: np.asarray(v, np.int64) for k, v in by_inc.items()}
    picked = [by_inc[c] for c in candidates if c in by_inc]
    rows = np.sort(np.concatenate(picked)) if picked else np.zeros(0, np.int64)
    if mask is not None:
        rows = rows[mask[rows]]
    if not len(rows):
        return {}
    W = library.zwin[rows].astype(np.float32)
    if roles is not None:                                # v0.9 dtw_roles "live"
        qz, W = qz[:, roles], W[..., roles]
    d = distances(kind, qz, W, band)
    return per_incident_min(d, inc[rows])


def effective_novelty_mode(cfg: EngineConfig, store=None) -> str:
    """v0.7: resolve novelty_mode "auto" from the store's leave-one-out library R@1 (set at
    calibration): strict ("gate") while it is unknown or below cfg.strict_below."""
    if cfg.novelty_mode != "auto":
        return cfg.novelty_mode
    band = getattr(cfg, "strict_band", 0.0)
    if band <= 0:
        r1 = getattr(store, "library_r1", None)
        return "gate" if r1 is None or r1 < cfg.strict_below else "rank"
    mode = "gate"                       # v0.8 hysteresis, folded over every calibration so far
    for r1 in getattr(store, "library_r1_history", None) or []:
        if r1 is None or r1 < cfg.strict_below - band:
            mode = "gate"
        elif r1 >= cfg.strict_below + band:
            mode = "rank"
    return mode


def veto_ratio(cfg: EngineConfig, live: int) -> float:
    """v0.8: the ratio-veto limit for an alert window with `live` live roles."""
    from .config import N_ROLES
    mode = getattr(cfg, "veto_live", "fixed")
    if mode == "scaled":
        return cfg.rerank_ratio_max * float(np.sqrt(N_ROLES / max(live, 1)))
    if mode == "off_below" and live < getattr(cfg, "veto_min_live", 4):
        return float("inf")
    return cfg.rerank_ratio_max


def drop_gap_edges(hits: Hits, store) -> Hits:
    """v0.7: remove history hits on windows at a data-gap edge (store.edges)."""
    edges = getattr(store, "edges", None)
    if not edges or not len(hits.ts):
        return hits
    keep = np.fromiter((int(t) not in edges.get(s, ()) for s, t in zip(hits.service, hits.ts)), bool, len(hits.ts))
    if keep.all():
        return hits
    return Hits(*(getattr(hits, f)[keep] for f in ("service", "ts", "score", "incident", "peak", "size")))


def hybrid_params(cfg: EngineConfig, store=None):
    from .rerank import HybridParams
    return HybridParams(penalty=cfg.background_penalty, mode=cfg.background_mode, rerank=cfg.rerank,
                        k=cfg.rerank_k, alpha=cfg.rerank_alpha, c=cfg.rerank_rrf_c, ratio_max=cfg.rerank_ratio_max,
                        novelty_gamma=cfg.novelty_gamma, novelty_mode=effective_novelty_mode(cfg, store))


def find_matches(store, service: str, windows: list[QueryWindow], cfg: EngineConfig,
                 ts_max: int | None = None, exclude=None, top: int | None = 3, distinct: bool = True) -> dict:
    """The most similar past incidents: the first `top` in rank order, with distinct=True only
    the first of each fault type (store.incident_type). They are always listed; `confident`
    marks the ones whose own score passed the threshold."""
    with store.lock:                                  # consistent snapshot while labelling may run
        containers = [c for c in store.searchables() if c is not store.library]
        incs = list(store.incidents.values())
        incidents = dict(store.incidents)
        library = store.library
    raw_hits = search_windows(containers, windows, cfg, ts_max, exclude)
    if getattr(cfg, "gap_edges", "keep") == "skip":
        raw_hits = drop_gap_edges(raw_hits, store)
    hits = history_magnitude(raw_hits, windows[0] if windows else None, cfg)
    lib = score_library(library, windows, cfg, ts_max, exclude)
    hist = {k: (s, t, p) for k, s, t, p in rank_incidents(hits, incs, cfg.incident_pad_s)}
    ranked = [r for r in merge_rankings(lib, hist) if r[0] in incidents]
    loose = unlabelled_clusters(raw_hits, incs, cfg.incident_pad_s)     # listing: plain similarity
    bg_hits = hits
    if getattr(cfg, "bg_scope", "all") == "own" and len(hits.score):          # v0.9
        own = np.asarray(hits.service, dtype=object) == service
        bg_hits = Hits(*(getattr(hits, f)[own] for f in ("service", "ts", "score", "incident", "peak", "size")))
    bg = background_score(bg_hits, incs, cfg.incident_pad_s)
    info = {r[0]: r[1:] for r in ranked}
    raw_scores = {k: v[0] for k, v in info.items()}
    p = hybrid_params(cfg, store)
    rr, rr_bg = None, None
    qz = windows[0].z if windows else None
    from .rerank import live_roles
    live = live_roles(qz) if qz is not None else None
    roles = None
    if qz is not None and getattr(cfg, "dtw_roles", "all") == "live":          # v0.9
        from .rerank import live_mask
        m = live_mask(qz)
        roles = np.flatnonzero(m) if 0 < m.sum() < len(m) else None
    if live is not None and getattr(cfg, "veto_live", "fixed") != "fixed":
        from dataclasses import replace as _replace
        p = _replace(p, ratio_max=veto_ratio(cfg, live))
    kind = p.rerank if p.rerank != "none" else "dtw"
    if (p.rerank != "none" or p.novelty_gamma > 0) and qz is not None:
        shortlist = sorted(raw_scores, key=lambda k: -raw_scores[k])[: p.k]
        rr = rerank_distances(library, qz, kind, cfg.rerank_band, shortlist, ts_max, exclude, roles)
        if np.isfinite(p.ratio_max) and p.rerank != "none":
            from .rerank import distances
            ids = map_incidents(hits, incs, cfg.incident_pad_s)
            free = np.array([i is None for i in ids], bool)
            if getattr(cfg, "veto_scope", "all") == "own":
                free &= np.asarray(hits.service, dtype=object) == service
            if free.any():
                W, ok = store.z_windows(np.asarray(hits.service, dtype=object)[free], np.asarray(hits.ts)[free])
                if ok.any():
                    Wb, qb = W[ok], qz
                    if roles is not None:
                        Wb, qb = Wb[..., roles], qz[:, roles]
                    rr_bg = float(distances(kind, qb, Wb, cfg.rerank_band).min())
    from .rerank import decide_and_rank, novelty_term
    qnorm = float(np.linalg.norm(qz)) if qz is not None else None
    order, decision, vetoed = decide_and_rank(raw_scores, bg, set(raw_scores), p, rr, rr_bg, qnorm)
    # novelty: computed on darius's own shortlist (before the reranker re-orders it), as in the gate
    nov = novelty_term(sorted(raw_scores, key=lambda k: -raw_scores[k]), rr, p.k, qnorm)
    confidence = decision
    if p.novelty_mode == "rank" and p.novelty_gamma > 0 and nov is not None:
        confidence = decision - p.novelty_gamma * nov
    second = None
    if getattr(cfg, "second_view", "off") == "last_hour" and windows and windows[0].raw is not None:
        from . import lasthour
        z2, second = lasthour.last_hour_z(windows[0].raw, fallback=cfg.extra.get("second_view_fallback", True))
        if z2 is not None:
            order, second = lasthour.rank(library, z2, windows[0].l, cfg, order, ts_max, exclude), "used"
    # The decision belongs to the best-scoring incident; the reranker then orders them by shape.
    # Every other incident is held to the same test with its own score.
    scores = {k: contrast(v, bg, cfg.background_penalty, cfg.background_mode) for k, v in raw_scores.items()}
    best_id = max(scores, key=scores.get) if scores else None
    extra = scores[best_id] - decision if scores else 0.0                  # the novelty term, when it is in the gate
    matches, seen = [], set()
    for inc_id in order:
        if top is not None and len(matches) >= top:
            break
        inc = incidents[inc_id]
        key, kind_name = incident_type(inc)
        if distinct and key in seen:
            continue
        seen.add(key)
        raw, ts, peak = info[inc_id]
        own = decision if inc_id == best_id else scores[inc_id] - extra
        m = {"incident": inc_id, "type": kind_name, "title": inc.title, "url": inc.url, "service": inc.service,
             "start": inc.start, "end": inc.end, "score": round(scores[inc_id], 4), "raw_score": round(raw, 4),
             "matched_at": ts, "peak_z": round(peak, 2), "confident": bool(own >= cfg.threshold and not vetoed)}
        if rr is not None and inc_id in rr:
            m["rerank_distance"] = round(float(rr[inc_id]), 3)
        matches.append(m)
    best = float(decision) if order else 0.0
    return {
        "service": service,
        "at": windows[0].ts if windows else None,
        "best_score": round(best, 4),
        "confidence": round(float(confidence), 4) if order else 0.0,
        "novelty": None if nov is None else round(float(nov), 4),
        "novelty_mode": p.novelty_mode,
        "threshold": round(float(cfg.threshold), 4),
        "background_score": round(bg, 4),
        "confident": any(m["confident"] for m in matches),
        "rerank": p.rerank,
        "vetoed": bool(vetoed),
        "history_distance": None if rr_bg is None else round(rr_bg, 3),
        "live_roles": live,
        "second_view": second,
        "matches": matches,
        "unlabelled": [{"service": s, "at": t, "score": round(sc, 4)} for s, t, sc in loose[:top]
                       if sc >= cfg.unlabelled_min_score],
    }
