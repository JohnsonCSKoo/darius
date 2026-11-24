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
from collections import Counter, deque
from pathlib import Path

import numpy as np

from .config import DAY_S, N_ROLES, ROLES, STEP_S, STRIDE_STEPS, WINDOW_STEPS, EngineConfig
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
    def __init__(self):
        self.baseline = StreamingBaseline()
        self.step: int | None = None             # start ts of the next step to close
        self.pending: dict[int, _Step] = {}
        self.max_ts = 0
        self.late_dropped = 0
        self.last = np.full(N_ROLES, np.nan)
        self.stale = np.zeros(N_ROLES, int)
        self.z = deque(maxlen=WINDOW_STEPS)
        self.log_steps = deque(maxlen=WINDOW_STEPS)
        self.recent: deque[QueryWindow] = deque(maxlen=8)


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
        self._load_log_state()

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
            self.state[service] = _ServiceState()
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
        st.z.append(st.baseline.z(st.step, vals))
        st.log_steps.append(b.logs)
        end_step = st.step // STEP_S
        if len(st.z) == WINDOW_STEPS and (end_step + 1) % STRIDE_STEPS == 0:
            m, peak = metric_vector(np.stack(st.z))
            counts = Counter()
            for c in st.log_steps:
                counts.update(c)
            l = self.logvec.vector(counts)
            self.store.add_window(service, st.step, m, l, peak)
            st.recent.appendleft(QueryWindow(st.step, m, l))
        day = st.step // DAY_S
        if self._last_day is not None and day > self._last_day:
            self.store.seal(st.step)
            self.store.compact(st.step)
        self._last_day = day if self._last_day is None else max(self._last_day, day)

    # ---------------------------------------------------------------- query
    def query(self, service: str, at: int | None = None) -> dict:
        with self.lock:
            st = self.state.get(service)
            if st is None or not st.recent:
                return {"service": service, "error": "no windows for service yet", "matches": [], "novel": True}
            wins = list(st.recent)
            if at is not None:
                wins = [w for w in wins if w.ts <= at] or wins
            wins = wins[: self.cfg.temporal_windows]
            now = wins[0].ts
            return find_matches(self.store, service, wins, self.cfg,
                                ts_max=now - self.cfg.extra.get("recent_exclude_s", 900),
                                exclude=(service, now - self.cfg.extra.get("self_exclude_s", 6 * 3600), now))

    def label(self, inc: Incident) -> int:
        with self.lock:
            n = self.store.label(inc)
            self.store.checkpoint()
            return n
