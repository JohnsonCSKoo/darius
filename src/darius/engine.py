"""Streaming pipeline: raw samples + log lines -> 10 s steps -> windows -> store.

Samples and log lines are bucketed by their own timestamp. A step is closed once the
service's watermark (latest timestamp seen minus allowed lateness) passes its end,
so metrics and logs may arrive in separate requests and slightly out of order.
Data for an already closed step is dropped and counted in `late_dropped`.

Samples within a step are averaged. A step with no samples carries the last value
forward for up to 3 steps, then becomes missing (z = 0).
"""

from __future__ import annotations

import json
import threading
import time
from collections import Counter, deque
from pathlib import Path

import numpy as np

from .config import DAY_S, N_ROLES, ROLES, STEP_S, STRIDE_S, STRIDE_STEPS, WINDOW_STEPS, EngineConfig
from .featurize import LogTemplater, StreamingBaseline, StreamingLogVectorizer, metric_vector
from .query import QueryWindow, find_matches
from .store import Incident, Store

_ROLE_IDX = {r: i for i, r in enumerate(ROLES)}


class _Step:
    __slots__ = ("sums", "counts", "logs")

    def __init__(self):
        self.sums = np.zeros(N_ROLES)
        self.counts = np.zeros(N_ROLES)
        self.logs = Counter()


class _ServiceState:
    def __init__(self, baseline: str = "v05"):
        self.baseline = StreamingBaseline(mode=baseline)
        self.step: int | None = None             # start ts of the next step to close
        self.pending: dict[int, _Step] = {}
        self.max_ts = 0
        self.late_dropped = 0
        self.last = np.full(N_ROLES, np.nan)
        self.stale = np.zeros(N_ROLES, int)
        self.z = deque(maxlen=WINDOW_STEPS)
        self.log_steps = deque(maxlen=WINDOW_STEPS)
        self.recent: deque[QueryWindow] = deque(maxlen=8)
        self.dark = deque(maxlen=WINDOW_STEPS)       # step had no data in any role (v0.7 gap edges)


class Engine:
    def __init__(self, data_dir: str | Path, cfg: EngineConfig | None = None):
        self.cfg = cfg or EngineConfig()
        self.root = Path(data_dir)
        self.store = Store(self.root, self.cfg)
        self.templater = LogTemplater()
        self.logvec = StreamingLogVectorizer()
        self.state: dict[str, _ServiceState] = {}
        self.lock = threading.RLock()
        self._last_day: int | None = None
        self._calibrating = threading.Lock()
        self._closed = False
        self.calibration: dict = {"threshold": self.cfg.threshold, "source": "default"}
        self._load_log_state()
        cal = self.root / "calibration.json"
        if self.cfg.auto_threshold and cal.exists():
            self.calibration = json.loads(cal.read_text())
            self.cfg.threshold = float(self.calibration["threshold"])
            self.store.library_r1 = self.calibration.get("library_r1")
            self.store.library_r1_history = list(self.calibration.get("library_r1_history", []))

    # ---------------------------------------------------------------- state io
    def _load_log_state(self):
        f = self.root / "logstate.json"
        if f.exists():
            d = json.loads(f.read_text())
            self.logvec.n_windows = d["n_windows"]
            self.logvec.df.update({int(k): v for k, v in d["df"].items()})
        snap = self.root / "drain3.bin"
        if snap.exists():
            from drain3.file_persistence import FilePersistence
            self.templater.miner.persistence_handler = FilePersistence(str(snap))
            self.templater.miner.load_state()

    def save(self):
        with self.lock:
            self.store.checkpoint()
            (self.root / "logstate.json").write_text(json.dumps({"n_windows": self.logvec.n_windows,
                                                                 "df": {str(k): v for k, v in self.logvec.df.items()}}))
            from drain3.file_persistence import FilePersistence
            self.templater.miner.persistence_handler = FilePersistence(str(self.root / "drain3.bin"))
            self.templater.miner.save_state("checkpoint")

    # ---------------------------------------------------------------- ingest
    def _st(self, service: str) -> _ServiceState:
        if service not in self.state:
            self.state[service] = _ServiceState(self.cfg.baseline)
        return self.state[service]

    def _bucket(self, st: _ServiceState, ts: int) -> _Step | None:
        step = (int(ts) // STEP_S) * STEP_S
        if st.step is None:
            st.step = step
        if step < st.step:
            st.late_dropped += 1
            return None
        st.max_ts = max(st.max_ts, int(ts))
        b = st.pending.get(step)
        if b is None:
            b = st.pending[step] = _Step()
        return b

    def _add_metrics(self, st, ts, values):
        b = self._bucket(st, ts)
        if b is None:
            return
        for role, v in values.items():
            i = _ROLE_IDX.get(role)
            if i is not None and v is not None and np.isfinite(v):
                b.sums[i] += v
                b.counts[i] += 1

    def _add_logs(self, st, ts, lines):
        b = self._bucket(st, ts)
        if b is None:
            return
        for line in lines:
            b.logs[self.templater.template_id(line)] += 1

    def ingest_metrics(self, service: str, ts: int, values: dict[str, float]):
        with self.lock:
            st = self._st(service)
            self._add_metrics(st, ts, values)
            self._close_until(service, st.max_ts - self.cfg.allowed_lateness_s)

    def ingest_logs(self, service: str, ts: int, lines: list[str]):
        with self.lock:
            st = self._st(service)
            self._add_logs(st, ts, lines)
            self._close_until(service, st.max_ts - self.cfg.allowed_lateness_s)

    def ingest_batch(self, service: str, samples: list[tuple[int, dict]], lines: list[tuple[int, str]]):
        """Metrics and logs for the same period in one call; order inside does not matter."""
        with self.lock:
            st = self._st(service)
            for ts, values in sorted(samples, key=lambda x: x[0]):
                self._add_metrics(st, ts, values)
            by_ts: dict[int, list[str]] = {}
            for ts, line in lines:
                by_ts.setdefault(int(ts), []).append(line)
            for ts in sorted(by_ts):
                self._add_logs(st, ts, by_ts[ts])
            self._close_until(service, st.max_ts - self.cfg.allowed_lateness_s)

    def flush(self, service: str, ts: int):
        """Close every step that ends at or before ts, regardless of lateness."""
        with self.lock:
            self._close_until(service, ts)

    def _close_until(self, service: str, watermark: int):
        st = self._st(service)
        if st.step is None:
            return
        while st.step + STEP_S <= watermark:
            self._close_step(service, st, st.pending.pop(st.step, None) or _Step())
            st.step += STEP_S

    def _close_step(self, service: str, st: _ServiceState, b: _Step):
        has = b.counts > 0
        vals = np.where(has, b.sums / np.maximum(b.counts, 1), np.nan)
        st.stale = np.where(has, 0, st.stale + 1)
        carry = (~has) & (st.stale <= 3)
        vals[carry] = st.last[carry]
        st.last = np.where(has, vals, st.last)
        st.dark.append(not np.isfinite(vals).any())
        zt = st.baseline.z(st.step, vals)
        st.z.append(zt)
        self.store.add_z(service, st.step, zt)
        st.log_steps.append(b.logs)
        end_step = st.step // STEP_S
        if len(st.z) == WINDOW_STEPS and (end_step + 1) % STRIDE_STEPS == 0:
            zwin = np.stack(st.z)
            m, peak = metric_vector(zwin)
            counts = Counter()
            for c in st.log_steps:
                counts.update(c)
            l = self.logvec.vector(counts)
            from .rerank import window_size
            size = float(window_size(zwin))
            self.store.add_window(service, st.step, m, l, peak, size, edge=any(st.dark))
            st.recent.appendleft(QueryWindow(st.step, m, l, z=zwin.astype(np.float32), size=size))
        day = st.step // DAY_S
        if self._last_day is not None and day > self._last_day:
            self.store.seal(st.step)
            self.store.compact(st.step)
            self.store.view()            # rebuild the segment scan index now, not on the next alert
            self._recalibrate_async()
        self._last_day = day if self._last_day is None else max(self._last_day, day)

    # ---------------------------------------------------------------- query
    def query(self, service: str, at: int | None = None, top: int = 3, cfg: EngineConfig | None = None) -> dict:
        """cfg: score with other settings against the same store (benchmarks); default: the engine's own."""
        cfg = cfg or self.cfg
        with self.lock:
            st = self.state.get(service)
            if st is None or not st.recent:
                return {"service": service, "error": "no windows for service yet", "matches": [], "novel": True}
            wins = list(st.recent)
            if at is not None:
                wins = [w for w in wins if w.ts <= at] or wins
            wins = wins[: cfg.temporal_windows]
            now = wins[0].ts
            return find_matches(self.store, service, wins, cfg,
                                ts_max=now - cfg.extra.get("recent_exclude_s", 900),
                                exclude=(service, now - cfg.extra.get("self_exclude_s", 6 * 3600), now), top=top)

    def close(self) -> None:
        """Wait for a running calibration, then release the store's files. Does not save."""
        with self._calibrating, self.lock:
            self._closed = True
            self.store.close()

    def label(self, inc: Incident, calibrate: bool = True) -> int:
        with self.lock:
            n = self.store.label(inc)
            self.store.checkpoint(hot=False)
        if calibrate:
            self._recalibrate_async()
        return n

    # ---------------------------------------------------------------- calibration
    def _recalibrate_async(self):
        if self.cfg.auto_threshold and self.store.incidents:
            threading.Thread(target=self.calibrate, kwargs={"blocking": False}, daemon=True,
                             name="darius-calibrate").start()

    def _normal_samples(self, n: int, rng, anomalous: bool = True) -> list[tuple[str, list[QueryWindow]]]:
        """Up to n random stored windows (with their two predecessors) outside every
        labelled incident. anomalous=True keeps only windows with peak |z| >= 3, the kind
        of window an alert fires on (deploys, surges, unlabelled oddities); otherwise
        quiet windows (peak < 3)."""
        pad = self.cfg.incident_pad_s
        pools = []
        with self.store.lock:
            segs = [s for v in self.store.segments.values() for s in v]
            incidents = list(self.store.incidents.values())       # snapshot: labelling may run concurrently
            segs += [h.segment(svc) for svc, h in self.store.hot.items() if len(h)]
        for seg in segs:
            if len(seg) < 3:
                continue
            ts = seg.ts
            rows = np.arange(2, len(seg))
            ok = (ts[rows] - ts[rows - 2]) == 2 * STRIDE_S
            pk = seg.peak(rows)
            ok &= (pk >= 3.0) if anomalous else (pk < 3.0)
            for inc in incidents:
                if inc.service == seg.service:
                    ok &= ~((ts[rows] >= inc.start - 3600) & (ts[rows] <= inc.end + pad + 3600))
            rows = rows[ok]
            if len(rows):
                pools.append((seg, rows))
        total = sum(len(r) for _, r in pools)
        if total == 0:
            return []
        picks = rng.choice(total, size=min(n, total), replace=False)
        offsets = np.cumsum([0] + [len(r) for _, r in pools])
        out = []
        for p in np.sort(picks):
            i = int(np.searchsorted(offsets, p, side="right") - 1)
            seg, rows = pools[i]
            r = int(rows[p - offsets[i]])
            m, l = seg.vectors(np.array([r, r - 1, r - 2]))
            ts = seg.ts
            wins = [QueryWindow(int(ts[r - k]), m[k], l[k]) for k in range(3)]
            # The live query path scores window 0 with its raw z window (reranker, novelty
            # term) and size (magnitude term); calibration must score the same way.
            z = self.store.z_window(seg.service, int(ts[r]))
            if z is not None:
                from .rerank import window_size
                wins[0].z, wins[0].size = z, float(window_size(z))
            out.append((seg.service, wins))
        return out

    def calibration_samples(self, seed: int = 0) -> tuple[list, str]:
        rng = np.random.default_rng(seed)
        samples = self._normal_samples(self.cfg.calibration_samples, rng, anomalous=True)
        if len(samples) >= self.cfg.calibration_min_samples:
            return samples, "anomalous unlabelled windows"
        return (self._normal_samples(self.cfg.calibration_samples, rng, anomalous=False),
                "quiet windows (too few anomalous ones)")

    def calibrate(self, seed: int = 0, blocking: bool = True) -> dict:
        """Set the threshold from this deployment's own unlabelled traffic (see config)."""
        if not self._calibrating.acquire(blocking=blocking):
            return self.calibration
        try:
            if self._closed:                  # started in the background just before close()
                return self.calibration
            samples, kind = self.calibration_samples(seed)
            r1 = n_loo = None
            if self.cfg.novelty_mode == "auto":
                r1, n_loo = library_recall(self.store, self.cfg)
                self.store.library_r1 = r1
                self.store.library_r1_history = (self.store.library_r1_history + [r1])[-LOO_HISTORY:]
            scores = calibration_decisions(self.store, samples, self.cfg)
            if len(scores) < self.cfg.calibration_min_samples:
                return {**self.calibration, "skipped": f"only {len(scores)} normal samples scored"}
            tau = float(np.quantile(scores, self.cfg.calibration_quantile))
            self.calibration = {"threshold": tau, "source": "self-calibrated", "sample": kind, "samples": len(scores),
                                "quantile": self.cfg.calibration_quantile, "incidents": len(self.store.incidents),
                                "normal_score_median": float(np.median(scores)), "at": int(time.time()),
                                "library_r1": r1, "library_r1_incidents": n_loo,
                                "library_r1_history": self.store.library_r1_history}
            self.cfg.threshold = tau
            (self.root / "calibration.json").write_text(json.dumps(self.calibration, indent=1))
            return self.calibration
        finally:
            self._calibrating.release()


def calibration_decisions(store, samples, cfg: EngineConfig) -> list[float]:
    """Decision score of each calibration sample, scored exactly like a live alert.

    The gate compares the *decision* (after background contrast, magnitude and novelty
    terms) with tau, so tau must be a quantile of decisions; a vetoed sample counts as
    far below any threshold."""
    from .rerank import VETO_DROP
    skip = getattr(cfg, "gap_edges", "keep") == "skip"
    edges = getattr(store, "edges", {}) or {}
    out = []
    for svc, wins in samples:
        if skip and any(int(w.ts) in edges.get(svc, ()) for w in wins):
            continue
        t = wins[0].ts
        res = find_matches(store, svc, wins, cfg, exclude=(svc, t - 6 * 3600, t + 6 * 3600))
        if res["matches"]:
            out.append(res["best_score"] - (VETO_DROP if res["vetoed"] else 0.0))
    return out


LOO_MIN_INCIDENTS = 5
LOO_HISTORY = 500          # calibrations kept for the strictness hysteresis (v0.8)
LOO_ALERT_S = 240          # the replay's alert delay: query each incident where its alert would fire


def library_recall(store, cfg: EngineConfig, n: int | None = None) -> tuple[float | None, int]:
    """v0.7: leave-one-out R@1 over the incident library -> (R@1 or None, incidents used).

    The `n` most recent incidents that share their title with at least one other incident
    are each queried with their own library windows nearest start + LOO_ALERT_S, with their
    service's +-6 h excluded (as calibration does), and count as a hit when the top match
    has the same title. novelty_mode "auto" uses it: a library that cannot tell its own
    incidents apart gets the strict gate."""
    from dataclasses import replace
    from .rerank import window_size
    n = n or cfg.loo_incidents
    with store.lock:
        incs = list(store.incidents.values())
        lib = store.library
    titles = Counter(i.title for i in incs)
    cand = sorted((i for i in incs if titles[i.title] >= 2), key=lambda i: i.start)[-n:]
    if len(cand) < LOO_MIN_INCIDENTS or not len(lib):
        return None, len(cand)
    c = replace(cfg, novelty_gamma=0.0, novelty_mode="gate", extra=dict(cfg.extra))
    lib_inc = np.asarray(lib.incident, dtype=object)
    hit = used = 0
    for inc in cand:
        rows = np.flatnonzero(lib_inc == inc.id)
        if not len(rows):
            continue
        rows = rows[np.argsort(lib.ts[rows], kind="stable")]
        i = min(int(np.searchsorted(lib.ts[rows], inc.start + LOO_ALERT_S)), len(rows) - 1)
        pick = rows[max(0, i - 2):i + 1][::-1]               # newest first
        m, l = lib.vectors(pick)
        wins = [QueryWindow(int(lib.ts[r]), m[k], l[k]) for k, r in enumerate(pick)]
        if lib.zwin is not None:
            wins[0].z = np.asarray(lib.zwin[pick[0]], np.float32)
            wins[0].size = float(window_size(wins[0].z))
        res = find_matches(store, inc.service, wins, c, exclude=(inc.service, inc.start - 6 * 3600, inc.end + 6 * 3600))
        used += 1
        hit += bool(res["matches"]) and res["matches"][0]["title"] == inc.title
    return (hit / used if used >= LOO_MIN_INCIDENTS else None), used
