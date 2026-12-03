"""Long-run replay benchmark: stream a multi-week recording through the real Engine.

Unlike the RCAEval harness (short clips scored offline), this drives the product path
end to end: watermark ingest, daily seal and compaction, the incident library, and the
self-calibrated threshold, all evolving as the recording plays.

Protocol
  ingest     every service's samples and log lines, in time order, cut at every event
  alert      each fault is queried at start + ALERT_DELAY_S on its own service
  label      each fault is labelled ("operator closes the ticket") at end + LABEL_DELAY_S,
             unless its type is held out; held-out types are never labelled, so every
             occurrence is a *new* failure for the whole run
  look-alike events the recording marks as benign (e.g. GAIA "normal memory freed") are
             queried like faults and never labelled
  background BACKGROUND_PER_DAY random alerts a day on a random service, kept only if the
             newest window has peak |z| >= 3 and no fault or look-alike is within an hour
             (what an anomaly alert would fire on); never labelled
  threshold  the product's self-calibration, run synchronously: once when the first labels
             exist, then at each daily seal (when labels changed). The live engine also
             recalibrates in the background after every label; doing that here (GAIA has
             ~23 labels a day) cost more than the rest of the replay put together. Every
             variant gets its own tau from the same calibration sample.

Ground truth for a fault query
  repeat     an incident of the same type was labelled before the alert
  new        no labelled incident of that type yet (first occurrence, or a held-out type)

Variants are scored against the same store, so they differ only in scoring and tau.

v0.6: variants are explicit (VARIANTS_V06), the baseline mode is a run option (it changes
the store, so each mode is its own replay), every query records the novelty term so the
"rank-only" variants are derived exactly from their gamma = 0 runs (same gate, same tau),
and scoring can be restricted to a time span (dev/test split inside one recording).
"""

from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Iterator, Protocol

import numpy as np

from ..config import DAY_S, STEP_S, EngineConfig, V02_SCORING
from ..engine import Engine, calibration_decisions
from ..rerank import VETO_DROP
from ..store import Incident
from .run import auroc, log
from .scratch import scratch_engine

ALERT_DELAY_S = 240
LABEL_DELAY_S = 600
CUT_S = 600
RECAL_EVERY_S = DAY_S
BACKGROUND_PER_DAY = 8
TOP = 5
FRESH_S = 120                  # a query needs a window that closed at most this long before the alert

V03_SCORING = {"rerank": "euclid", "rerank_k": 5, "rerank_alpha": 0.75, "rerank_rrf_c": 1.0,
               "rerank_ratio_max": 1.25, "magnitude_beta": 0.1, "novelty_gamma": 0.0}
VARIANTS_V05 = {
    "v0.4 default": {},
    "v0.4 without novelty term": {"novelty_gamma": 0.0},
    "v0.3 default": V03_SCORING,
    "v0.2 scoring": V02_SCORING,
}
V05_DEFAULT = {"novelty_gamma": 2.0, "novelty_mode": "gate", "history_magnitude": "off"}
VARIANTS_V06 = {
    "v0.5 default": V05_DEFAULT,
    "novelty off": {**V05_DEFAULT, "novelty_gamma": 0.0},
    "novelty off + history magnitude (size)": {**V05_DEFAULT, "novelty_gamma": 0.0, "history_magnitude": "size"},
    "novelty off + history magnitude (peak)": {**V05_DEFAULT, "novelty_gamma": 0.0, "history_magnitude": "peak"},
}
# variant -> (gamma = 0 source variant, gamma): same gate and tau as the source, confidence
# (AUROC) = decision - gamma * novelty, i.e. novelty_mode = "rank"
DERIVED_RANK = {
    "novelty for ranking only": ("novelty off", 2.0),
    "novelty for ranking only + history magnitude (size)": ("novelty off + history magnitude (size)", 2.0),
}
# v0.7 (results/v07/dev_protocol.md): self-calibrated strictness (a) and gap-edge windows out (d)
V06_DEFAULT = {"novelty_gamma": 0.0, "novelty_mode": "gate", "history_magnitude": "size", "gap_edges": "keep"}
VARIANTS_V07 = {
    "v0.6 default": V06_DEFAULT,
    "novelty in gate": {**V06_DEFAULT, "novelty_gamma": 2.0},
    "auto strictness": {**V06_DEFAULT, "novelty_gamma": 2.0, "novelty_mode": "auto"},
    "gap edges out": {**V06_DEFAULT, "gap_edges": "skip"},
    "auto strictness + gap edges out": {**V06_DEFAULT, "novelty_gamma": 2.0, "novelty_mode": "auto", "gap_edges": "skip"},
}
V07_DEFAULT = {**V06_DEFAULT, "novelty_gamma": 2.0, "novelty_mode": "auto", "strict_band": 0.0,
               "veto_scope": "all", "veto_live": "fixed"}
_OWN, _SCALED, _OFF = {"veto_scope": "own"}, {"veto_live": "scaled"}, {"veto_live": "off_below"}
_HYST = {"strict_band": 0.05}
VARIANTS_V08 = {
    "v0.7 default": V07_DEFAULT,
    "veto own service": {**V07_DEFAULT, **_OWN},
    "veto margin by live roles": {**V07_DEFAULT, **_SCALED},
    "veto off below 4 live roles": {**V07_DEFAULT, **_OFF},
    "hysteresis": {**V07_DEFAULT, **_HYST},
    "veto own service + hysteresis": {**V07_DEFAULT, **_OWN, **_HYST},
    "veto margin + hysteresis": {**V07_DEFAULT, **_SCALED, **_HYST},
    "veto off below 4 + hysteresis": {**V07_DEFAULT, **_OFF, **_HYST},
}
V08_DEFAULT = {**V07_DEFAULT, "bg_scope": "all", "dtw_roles": "all"}
_BGOWN, _DTWLIVE = {"bg_scope": "own"}, {"dtw_roles": "live"}
VARIANTS_V09 = {
    "v0.8 default": V08_DEFAULT,
    "background own service": {**V08_DEFAULT, **_BGOWN},
    "DTW on live roles": {**V08_DEFAULT, **_DTWLIVE},
    "background own + DTW live": {**V08_DEFAULT, **_BGOWN, **_DTWLIVE},
    "veto own service": {**V08_DEFAULT, **_OWN},
    "veto margin by live roles": {**V08_DEFAULT, **_SCALED},
    "background own + veto own": {**V08_DEFAULT, **_BGOWN, **_OWN},
    "DTW live + veto margin": {**V08_DEFAULT, **_DTWLIVE, **_SCALED},
}
# round 10 (results/v10/protocol.md): the shipped defaults, and the last-hour second view beside them
VARIANTS_V10 = {"default": {"second_view": "off"}, "last-hour view": {"second_view": "last_hour"}}
SLOW_BURN_AT_S = 360                          # the whole 5-minute window lies inside the fault
SLOW_BURN_MIN = (0, 20, 30, 40, 60)           # how long it was already running in the hour before
COMMONEST = "3 commonest types so far"
VARIANTS = VARIANTS_V06
PRODUCT = "v0.5 default"


@dataclass
class Fault:
    id: str
    service: str
    start: int
    end: int
    kind: str
    lookalike: bool = False


class Recording(Protocol):
    name: str
    services: list[str]
    t0: int
    t1: int
    faults: list[Fault]

    def stream(self) -> Iterator[tuple[int, str, list, list]]:
        """Yield (ts, service, samples[(ts, {role: value})], lines[(ts, line)]) in ts order;
        ts is the start of a short block (a few minutes)."""


@dataclass
class Query:
    kind: str                     # repeat | new | lookalike | background
    fault: str | None
    fault_kind: str | None
    service: str
    at: int
    results: dict = field(default_factory=dict)   # variant -> summary


def run_file(name: str, holdout: str | None) -> str:
    import re
    return f"{name}-{re.sub(r'[^A-Za-z0-9._ ()-]+', '_', holdout) if holdout else 'all'}.json"


def _types(matches: list[dict], n: int = 3) -> list[dict]:
    """The first incident of each type, as the API and Slack list them."""
    seen, out = set(), []
    for x in matches:
        key = x["type"].casefold() or x["incident"]
        if key not in seen:
            seen.add(key)
            out.append(x)
            if len(out) == n:
                break
    return out


def commonest(incidents, n: int = 3) -> list[str]:
    """The n most frequent incident titles labelled so far; ties go to the most recent."""
    count, last = {}, {}
    for i, inc in enumerate(incidents):
        count[inc.title] = count.get(inc.title, 0) + 1
        last[inc.title] = i
    return sorted(count, key=lambda k: (-count[k], -last[k]))[:n]


def slow_burn_raw(ring, ts: int, minutes: int):
    """The hour before the fault, its last `minutes` replaced by the alert window's own level, then
    the window itself. ring: engine._RawRing; ts: end of the window, SLOW_BURN_AT_S into the fault."""
    end = len(ring.v) - (ring.next_ts - STEP_S - ts) // STEP_S
    win, skip = ring.v[end - 30:end], SLOW_BURN_AT_S // STEP_S
    ref = ring.v[end - skip - 360:end - skip].copy()
    if end - skip - 360 < 0 or end > len(ring.v) or len(win) != 30:
        return None
    if minutes:
        n = minutes * 60 // STEP_S
        ref[-n:] = np.tile(win, (n // 30 + 1, 1))[-n:]
    return np.vstack([ref, win])


def _summary(res: dict, tau: float) -> dict:
    """res: a query with top=None, distinct=False (every incident, in rank order)."""
    m = res.get("matches") or []
    shown = _types(m)
    dec = float(res.get("best_score", 0.0)) - (VETO_DROP if res.get("vetoed") else 0.0)
    return {"decision": dec, "pass": bool(res.get("confident")), "tau": tau,
            "novelty": res.get("novelty"), "mode": res.get("novelty_mode"),
            "top": [x["title"] for x in m[:TOP]], "types": [x["title"] for x in shown],
            "badges": [x["confident"] for x in shown], "second_view": res.get("second_view"), "vetoed": bool(res.get("vetoed")),
            "raw": m[0]["raw_score"] if m else None, "background": res.get("background_score"),
            "nearest_unlabelled": (res.get("unlabelled") or [None])[0]}


def _has_signal(q: dict) -> bool:
    """False for an alert whose window carried no data at all (all z = 0, e.g. just after a
    recording gap): nothing matches and the decision is exactly 0. Such queries say nothing
    about matching and are counted separately."""
    r = next(iter(q["results"].values()))
    return bool(r["top"]) or r["decision"] != 0.0


def _cfgs(base: EngineConfig, variants: dict) -> dict[str, EngineConfig]:
    return {name: replace(base, **kw, extra=dict(base.extra)) for name, kw in variants.items()}


def _derive(runs: list[dict]) -> None:
    """Add the DERIVED_RANK variants to every query in place."""
    for r in runs:
        for q in r["queries"]:
            for name, (src, gamma) in DERIVED_RANK.items():
                x = q["results"].get(src)
                if x is None or "decision" not in x:
                    continue
                y = dict(x)
                if x.get("novelty") is not None:
                    y["decision"] = x["decision"] - gamma * float(x["novelty"])
                q["results"][name] = y


def _dtw_knn(eng: Engine, qz, ts_max: int, exclude) -> str | None:
    """Reference ranker: the labelled incident whose stored window is nearest by DTW."""
    from ..query import rerank_distances
    if qz is None or not eng.store.incidents:
        return None
    d = rerank_distances(eng.store.library, qz, "dtw", eng.cfg.rerank_band, list(eng.store.incidents), ts_max, exclude)
    if not d:
        return None
    best = min(d, key=d.get)
    return eng.store.incidents[best].title


def replay(rec: Recording, out_dir: Path, holdout: str | None = None, cfg: EngineConfig | None = None,
           seed: int = 0, max_days: float | None = None, workdir: Path | None = None,
           variants: dict | None = None) -> dict:
    base = cfg or EngineConfig()
    with scratch_engine(f"darius-replay-{rec.name}-", base, workdir) as eng:
        return _replay(eng, rec, out_dir, holdout, base, seed, max_days, variants or VARIANTS)


def _replay(eng: Engine, rec: Recording, out_dir: Path, holdout: str | None, base: EngineConfig, seed: int,
            max_days: float | None, variants: dict) -> dict:
    product = next(iter(variants))
    cfgs = _cfgs(base, variants)
    taus = {n: base.threshold for n in cfgs}
    gate = lambda c: replace(c, second_view="off", threshold=0.0, extra={})            # noqa: E731  what tau depends on
    slow = holdout is None and any(c.second_view != "off" for c in cfgs.values())
    pending_cal = {"flag": False}
    eng._recalibrate_async = lambda: pending_cal.__setitem__("flag", True)      # run it ourselves, in order
    rng = np.random.default_rng(seed)
    t_end = rec.t1 if max_days is None else min(rec.t1, rec.t0 + int(max_days * DAY_S))

    # ---- schedule
    events: list[tuple[int, int, str, object]] = []          # (ts, order, what, payload)
    for f in rec.faults:
        if f.start + ALERT_DELAY_S < t_end:
            events.append((f.start + ALERT_DELAY_S, 1, "query", f))
        if slow and not f.lookalike and SLOW_BURN_AT_S <= f.end - f.start and f.start + SLOW_BURN_AT_S < t_end:
            events.append((f.start + SLOW_BURN_AT_S, 1, "slowburn", f))
        if not f.lookalike and f.kind != holdout and f.end + LABEL_DELAY_S < t_end:
            events.append((f.end + LABEL_DELAY_S, 0, "label", f))
    busy = sorted((f.service, f.start - 3600, f.end + 3600) for f in rec.faults)
    n_bg = int((t_end - rec.t0) / DAY_S * BACKGROUND_PER_DAY)
    for t in (np.sort(rng.integers(rec.t0 + DAY_S, t_end, size=n_bg)) if t_end > rec.t0 + DAY_S else []):
        events.append((int(t), 2, "background", rec.services[int(rng.integers(len(rec.services)))]))
    events.sort(key=lambda e: (e[0], e[1]))

    labelled_kinds: dict[str, int] = {}                        # kind -> first label ts
    queries: list[Query] = []
    calib_log, lat = [], []
    stats = {"labels": 0, "background_skipped": 0, "samples": 0, "lines": 0, "no_data": {}}
    last_cal = -10**12
    t_wall = time.time()
    ev_i = 0
    seen_services: set[str] = set()

    def flush_to(t):
        for s in seen_services:
            eng.flush(s, t)

    def window_at(svc, t):
        """The newest closed window at or before t, if the service had data just before t."""
        st = eng.state.get(svc)
        if st is None:
            return None
        w = next((w for w in st.recent if w.ts <= t), None)
        if w is None or t - w.ts > FRESH_S or w.z is None or not np.any(w.z):
            return None
        return w

    def calibrate(now):
        nonlocal last_cal
        samples, kind = eng.calibration_samples()               # the live engine's fixed seed
        from ..engine import library_recall
        r1, n_loo = library_recall(eng.store, base)          # v0.7: novelty_mode "auto" reads it
        eng.store.library_r1 = r1
        eng.store.library_r1_history.append(r1)               # v0.8: strict_band folds over it
        row = {"at": now, "sample": kind, "n": len(samples), "labels": stats["labels"], "tau": {},
               "library_r1": r1, "library_r1_incidents": n_loo}
        if len(samples) >= base.calibration_min_samples:
            same: list = []                                          # variants that differ only in the order share tau
            for n, c in cfgs.items():
                twin = next((t for g, t in same if g == gate(c)), None)
                if twin is None:
                    dec = calibration_decisions(eng.store, samples, c)
                    twin = float(np.quantile(dec, base.calibration_quantile)) if len(dec) >= base.calibration_min_samples else taus[n]
                    same.append((gate(c), twin))
                row["tau"][n] = taus[n] = twin
        for n, c in cfgs.items():
            c.threshold = taus[n]
        calib_log.append(row)
        last_cal = now
        pending_cal["flag"] = False

    def run_events(upto):
        nonlocal ev_i
        while ev_i < len(events) and events[ev_i][0] <= upto:
            t, _, what, payload = events[ev_i]
            ev_i += 1
            flush_to(t)
            if what == "label":
                f = payload
                eng.label(Incident(f.id, f.service, f.start, f.end, title=f.kind, tags={"kind": f.kind}),
                          calibrate=False)
                labelled_kinds.setdefault(f.kind, t)
                stats["labels"] += 1
                pending_cal["flag"] = True
                continue
            if what == "slowburn":
                f = payload
                w, st = window_at(f.service, t), eng.state.get(f.service)
                if w is None or labelled_kinds.get(f.kind, t + 1) > t:
                    continue
                q = Query("slowburn", f.id, f.kind, f.service, t)
                brief = lambda r: {"top": [x["title"] for x in r["matches"][:1]], "types": [x["title"] for x in _types(r["matches"])],   # noqa: E731
                                   "badges": [x["confident"] for x in r["matches"][:1]], "second_view": r.get("second_view")}
                for n, c in cfgs.items():
                    if c.second_view == "off":
                        q.results[n] = brief(eng.query(f.service, at=t, top=None, distinct=False, cfg=c))
                        continue
                    bare = replace(c, extra={**c.extra, "second_view_fallback": False})
                    for mins in SLOW_BURN_MIN:
                        raw = slow_burn_raw(st.raw, w.ts, mins)
                        if raw is None:
                            stats["slowburn_no_hour"] = stats.get("slowburn_no_hour", 0) + 1
                            break
                        for label, cc in ((f"{n}, {mins} min", c), (f"{n} without fallback, {mins} min", bare)):
                            q.results[label] = brief(eng.query(f.service, at=t, top=None, distinct=False, cfg=cc, raw=raw))
                queries.append(q)
                continue
            if what == "background":
                svc = payload
                w = window_at(svc, t)
                if w is None or float(np.abs(w.z).max()) < 3.0 or \
                        any(s == svc and a <= t <= b for s, a, b in busy):
                    stats["background_skipped"] += 1
                    continue
                q = Query("background", None, None, svc, t)
            else:
                f = payload
                if f.lookalike:
                    q = Query("lookalike", f.id, f.kind, f.service, t)
                else:
                    known = f.kind in labelled_kinds and labelled_kinds[f.kind] <= t
                    q = Query("repeat" if known else "new", f.id, f.kind, f.service, t)
            w = window_at(q.service, t)
            if w is None:
                stats["no_data"][q.kind] = stats["no_data"].get(q.kind, 0) + 1
                continue
            for n, c in cfgs.items():
                t0 = time.perf_counter()
                res = eng.query(q.service, at=t, top=None, distinct=False, cfg=c)
                if n == product:
                    lat.append((time.perf_counter() - t0) * 1000)
                if "error" in res:
                    break
                q.results[n] = _summary(res, taus[n])
            else:
                q.results["DTW-kNN"] = {"top": [_dtw_knn(eng, w.z, w.ts - 900, (q.service, w.ts - 6 * 3600, w.ts))]}
                q.results[COMMONEST] = {"top": commonest(eng.store.incidents.values())}
                queries.append(q)

    next_report = rec.t0 + DAY_S
    for ts, svc, samples, lines in rec.stream():
        if ts >= t_end:
            break
        run_events(ts)
        if pending_cal["flag"] and (not calib_log or ts - last_cal >= RECAL_EVERY_S or ts // DAY_S != last_cal // DAY_S):
            calibrate(ts)
        seen_services.add(svc)
        eng.ingest_batch(svc, samples, lines)
        stats["samples"] += len(samples)
        stats["lines"] += len(lines)
        if ts >= next_report:
            done = [q for q in queries if q.kind == "repeat"]
            ok = sum(1 for q in done if q.results[product]["pass"] and q.results[product]["top"][:1] == [q.fault_kind])
            log(f"  [{rec.name} holdout={holdout}] day {(ts - rec.t0) / DAY_S:.0f}: {len(queries)} queries, "
                f"{stats['labels']} labels, tau={taus[product]:.3f}, repeats correct+pass {ok}/{len(done)}, "
                f"{time.time() - t_wall:.0f}s")
            next_report += DAY_S
    run_events(t_end)
    eng.save()
    store_stats = eng.store.stats()
    wall = time.time() - t_wall

    R = {"recording": rec.name, "holdout": holdout, "days": (t_end - rec.t0) / DAY_S, "services": rec.services,
         "t0": rec.t0, "baseline": base.baseline, "variants": variants,
         "wall_s": wall, "stats": stats, "store": store_stats, "calibration": calib_log,
         "latency_ms": {"p50": float(np.percentile(lat, 50)) if lat else None,
                        "p99": float(np.percentile(lat, 99)) if lat else None},
         "queries": [asdict(q) for q in queries]}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / run_file(rec.name, holdout)).write_text(json.dumps(R, default=float))
    return R


# ------------------------------------------------------------------ scoring
def score(runs: list[dict], span: tuple[float, float | None] | None = None) -> dict:
    """Pool runs of one recording (one per holdout). Repeats and look-alikes come from the
    run without a holdout; new failures from the holdout runs (plus first occurrences).
    span: (lo, hi) in days from the recording start; only queries at times in [lo, hi) count."""
    full = next((r for r in runs if r["holdout"] is None), runs[0])
    if "variants" in full:
        _derive(runs)
        variants = list(full["variants"]) + [n for n, (src, _) in DERIVED_RANK.items() if src in full["variants"]]
    else:
        variants = list(VARIANTS_V05)
    variants += ["DTW-kNN"] + ([COMMONEST] if any(COMMONEST in q["results"] for q in full["queries"][:50]) else [])

    def inside(q, r):
        if span is None:
            return True
        d = (q["at"] - r.get("t0", 0)) / DAY_S
        return d >= span[0] and (span[1] is None or d < span[1])

    out = {}
    for n in variants:
        m = {}
        fq = [q for q in full["queries"] if inside(q, full) and q["kind"] != "slowburn"]      # scored by results/v10
        rep = [q for q in fq if q["kind"] == "repeat" and _has_signal(q)]
        new = [q for r in runs for q in r["queries"] if q["kind"] == "new" and _has_signal(q) and inside(q, r)]
        look = [q for q in fq if q["kind"] == "lookalike" and _has_signal(q)]
        bg = [q for q in fq if q["kind"] == "background"]
        m["no_signal_excluded"] = sum(1 for q in fq if not _has_signal(q))
        if not rep:
            continue
        top = [q["results"][n]["top"] for q in rep]
        m["repeats"] = len(rep)
        m["recall@1"] = float(np.mean([t[:1] == [q["fault_kind"]] for t, q in zip(top, rep)]))
        m["recall@3"] = float(np.mean([q["fault_kind"] in t[:3] for t, q in zip(top, rep)]))
        if n not in ("DTW-kNN", COMMONEST):
            if all("types" in q["results"][n] for q in rep):             # round 10
                R = [q["results"][n] for q in rep]
                m["recall@3_types"] = float(np.mean([q["fault_kind"] in x["types"] for x, q in zip(R, rep)]))
                m["badge_right"] = float(np.mean([x["types"][:1] == [q["fault_kind"]] and x["badges"][:1] == [True]
                                                  for x, q in zip(R, rep)]))
                m["new_badge"] = float(np.mean([any(q["results"][n]["badges"]) for q in new])) if new else None
                m["second_view"] = dict(Counter(x["second_view"] for x in R))
            res = lambda qs: [q["results"][n] for q in qs]   # noqa: E731
            m["repeat_pass"] = float(np.mean([x["pass"] for x in res(rep)]))
            m["repeat_correct_and_pass"] = float(np.mean([x["pass"] and x["top"][:1] == [q["fault_kind"]]
                                                          for x, q in zip(res(rep), rep)]))
            m["new"] = len(new)
            m["new_pass"] = float(np.mean([x["pass"] for x in res(new)])) if new else None
            m["lookalikes"] = len(look)
            m["lookalike_pass"] = float(np.mean([x["pass"] for x in res(look)])) if look else None
            m["background"] = len(bg)
            m["background_pass"] = float(np.mean([x["pass"] for x in res(bg)])) if bg else None
            if new:
                m["open_set_auroc"] = float(auroc([x["decision"] for x in res(rep)], [x["decision"] for x in res(new)]))
            per_kind = {}
            for k in sorted({q["fault_kind"] for q in rep}):
                qs = [q for q in rep if q["fault_kind"] == k]
                per_kind[k] = {"n": len(qs),
                               "recall@1": float(np.mean([q["results"][n]["top"][:1] == [k] for q in qs])),
                               "pass": float(np.mean([q["results"][n]["pass"] for q in qs]))}
            m["per_kind"] = per_kind
            weekly = []
            t0 = full.get("t0") or min(q["at"] for q in full["queries"])
            for w in range(int((max(q["at"] for q in fq) - t0) // (7 * DAY_S)) + 1):
                qs = [q for q in rep if w * 7 * DAY_S <= q["at"] - t0 < (w + 1) * 7 * DAY_S]
                bw = [q for q in bg if w * 7 * DAY_S <= q["at"] - t0 < (w + 1) * 7 * DAY_S]
                weekly.append({"week": w + 1, "repeats": len(qs),
                               "correct_and_pass": float(np.mean([q["results"][n]["pass"] and q["results"][n]["top"][:1] == [q["fault_kind"]] for q in qs])) if qs else None,
                               "background_pass": float(np.mean([q["results"][n]["pass"] for q in bw])) if bw else None})
            m["weekly"] = weekly
        out[n] = m
    return out


# ------------------------------------------------------------------ driver + report
MIN_HOLDOUT = 4                 # hold out a fault type only if it occurs at least this often


def _run_one(args):
    kind, cache, out, holdout, max_days, baseline, variants, overrides = args
    from .winproc import unthrottle_self
    unthrottle_self()
    from .recordings import GridRecording
    rec = GridRecording.load(Path(cache))
    t = time.time()
    R = replay(rec, Path(out) / "runs", holdout=holdout, max_days=max_days, cfg=EngineConfig(baseline=baseline, **overrides),
               variants=variants)
    log(f"  [{kind}] holdout={holdout}: {len(R['queries'])} queries in {time.time() - t:.0f}s")
    return kind, holdout


def main(specs: dict[str, Path], cache_root: Path, out: Path, jobs: int = 4, holdouts: bool = True,
         max_days: float | None = None, baseline: str = "v05", variants: dict | None = None,
         spans: dict | None = None, title: str = "darius replay benchmark (v0.6)", run: bool = True,
         overrides: dict | None = None):
    """specs: recording kind -> raw data root (gaia, openrca-bank, openrca-market-1, openrca-market-2).
    max_days: float, or {kind: float} per recording. spans: {kind: (lo_days, hi_days)} to score."""
    variants = variants or VARIANTS
    from concurrent.futures import ProcessPoolExecutor
    from .recordings import load_or_build
    out = Path(out)
    tasks, recs = [], {}
    for kind, root in specs.items():
        rec = load_or_build(kind, Path(root), Path(cache_root) / kind)
        recs[kind] = rec
        counts = Counter(f.kind for f in rec.faults if not f.lookalike)
        hs = [None] + ([k for k, n in sorted(counts.items()) if n >= MIN_HOLDOUT] if holdouts else [])
        md = max_days.get(kind) if isinstance(max_days, dict) else max_days
        tasks += [(kind, str(Path(cache_root) / kind), str(out), h, md, baseline, variants, overrides or {}) for h in hs
                  if not (out / "runs" / run_file(rec.name, h)).exists()]      # resumable
        del rec.grid, rec.logs
    if run and tasks:
        # longest first: the long recordings are the critical path
        tasks.sort(key=lambda t: -(recs[t[0]].steps if t[4] is None else min(recs[t[0]].steps, t[4] * DAY_S / 10)))
        log(f"replay: {len(tasks)} runs on {jobs} processes")
        with ProcessPoolExecutor(jobs) as ex:
            for kind, h in ex.map(_run_one, tasks):
                pass
    summary = {}
    for kind, rec in recs.items():
        runs = [json.loads(p.read_text()) for p in sorted((out / "runs").glob(f"{rec.name}-*.json"))]
        span = (spans or {}).get(kind)
        summary[kind] = {"scores": score(runs, span), "span_days": span, "baseline": runs[0].get("baseline", "v05"),
                         "runs": [{k: r[k] for k in ("holdout", "days", "wall_s", "stats", "store",
                                                     "latency_ms")} for r in runs],
                         "calibration": next(r for r in runs if r["holdout"] is None)["calibration"],
                         "faults": dict(Counter(f.kind for f in rec.faults)), "services": len(rec.services),
                         "notes": rec.notes}
    (out / "replay.json").write_text(json.dumps(summary, indent=1, default=float))
    write_report(summary, out / "report.md", title)
    return summary


def _f(x, nd=3):
    return "-" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:.{nd}f}"


def _table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    return "\n".join(out + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows])


def write_report(S: dict, path: Path, title: str = "darius replay benchmark (v0.5)"):
    L = [f"# {title}", "",
         "Each recording is streamed through the real engine in time order: watermark ingest, daily seal and "
         "compaction, the incident library, and the self-calibrated threshold all evolve as it plays. Faults are "
         f"queried {ALERT_DELAY_S} s after they start and labelled {LABEL_DELAY_S} s after they end. "
         "Repeats and look-alikes come from the run where every fault type is labelled; new failures come from "
         "runs that hold one fault type out (never labelled) plus first occurrences. Background alerts are random "
         f"times ({BACKGROUND_PER_DAY}/day) where the service's newest window has peak |z| >= 3 and no fault is within "
         "an hour. Every variant gets its own self-calibrated threshold from the same calibration sample.", "",
         "Latency below is measured inside the replays, with many replays running in parallel, so it is inflated; "
         "see scripts/latency_probe.py for latency measured alone.", "",
         "Rank-only variants share the gate and tau of their gamma = 0 source; only the confidence that orders "
         "alerts (open-set AUROC) includes the novelty term.", ""]
    for kind, s in S.items():
        full = next(r for r in s["runs"] if r["holdout"] is None)
        sp = s.get("span_days")
        span_txt = "" if not sp else f" (queries on days {sp[0]}-{sp[1] if sp[1] is not None else 'end'})"
        L += [f"## {kind}{span_txt}", "", f"Baseline: {s.get('baseline', 'v05')}.", "",
              f"{full['days']:.1f} days, {s['services']} services, faults: "
              + ", ".join(f"{k} {v}" for k, v in sorted(s["faults"].items(), key=lambda x: -x[1])) + ".", "",
              f"Runs: {len(s['runs'])} (holdouts: {', '.join(str(r['holdout']) for r in s['runs'] if r['holdout'])}). "
              f"Full run: {full['wall_s'] / 60:.0f} min wall, {full['stats']['samples'] / 1e6:.1f}M samples, "
              f"{full['stats']['lines'] / 1e6:.1f}M log lines, {full['stats']['labels']} labels; queries skipped for "
              f"missing data: {full['stats']['no_data'] or 'none'}. Product query latency p50 "
              f"{_f(full['latency_ms']['p50'], 1)} ms, p99 {_f(full['latency_ms']['p99'], 1)} ms. Store at the end: "
              f"{(full['store'].get('segment_disk_bytes', 0) + full['store'].get('zseries_disk_bytes', 0)) / 2**20:.0f} MiB "
              f"on disk (segments + z-series), {_f(full['store'].get('segment_ram_bytes_per_window'), 0)} B RAM per stored "
              f"window, {full['store'].get('library_windows', 0)} library windows "
              f"({_f(full['store'].get('library_ram_bytes_per_window'), 0)} B each).", ""]
        if any("recall@3_types" in m for m in s["scores"].values()):
            L.append(_table(["Repeats", "Right type first", "In the first 3 incidents", "In the 3 listed types",
                             "First is right and confident", "New faults: any listed is confident"],
                            [[n, _f(m["recall@1"]), _f(m["recall@3"]), _f(m["recall@3"] if n == COMMONEST else m.get("recall@3_types")),
                              _f(m.get("badge_right")), _f(m.get("new_badge"))] for n, m in s["scores"].items()]))
            L += [""]
        rows = []
        for n, m in s["scores"].items():
            rows.append([n, m.get("repeats"), _f(m.get("recall@1")), _f(m.get("recall@3")), _f(m.get("repeat_pass"), 2),
                         _f(m.get("repeat_correct_and_pass"), 2), f"{_f(m.get('new_pass'), 2)} (n={m.get('new', '-')})",
                         _f(m.get("open_set_auroc")), f"{_f(m.get('lookalike_pass'), 2)} (n={m.get('lookalikes', '-')})",
                         f"{_f(m.get('background_pass'), 2)} (n={m.get('background', '-')})"])
        L.append(_table(["Variant", "Repeats", "R@1", "R@3", "Repeats pass tau", "Right match and pass",
                         "New failures pass", "Open-set AUROC", "Look-alikes pass", "Background alerts pass"], rows))
        prod = next(iter(s["scores"]))
        p = s["scores"].get(prod, {})
        if p.get("per_kind"):
            L += ["", f"Per fault type ({prod}):", ""]
            L.append(_table(["Fault type", "Repeats", "R@1", "Pass tau"],
                            [[k, v["n"], _f(v["recall@1"]), _f(v["pass"], 2)] for k, v in p["per_kind"].items()]))
        if p.get("weekly") and len(p["weekly"]) > 1:
            cal = s["calibration"]
            L += ["", f"Week by week ({prod}):", ""]
            rows = []
            for w in p["weekly"]:
                t_hi = (min((c["at"] for c in cal), default=0)) + w["week"] * 7 * DAY_S
                cw = [c for c in cal if c["at"] < t_hi and c["tau"]]
                if not w["repeats"] and w["background_pass"] is None:
                    continue
                rows.append([w["week"], w["repeats"], _f(w["correct_and_pass"], 2), _f(w["background_pass"], 2),
                             _f(cw[-1]["tau"].get(prod) if cw else None), cw[-1]["sample"] if cw else "-"])
            L.append(_table(["Week", "Repeats", "Right match and pass", "Background alerts pass", "tau at week end",
                             "Calibration sample"], rows))
        L.append("")
    path.write_text("\n".join(L), encoding="utf-8")
