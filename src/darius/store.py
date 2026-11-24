"""Tiered window store.

hot       per-service ExactSegment of windows not yet sealed (current day)
daily     RaBitQSegment per service per UTC day, sealed when the day ends
weekly    daily segments older than 7 days merged per week, normal windows thinned
library   ExactSegment of windows around labelled incidents, kept forever
"""

from __future__ import annotations

import json
import shutil
import threading
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .config import DAY_S, LOG_DIM, METRIC_DIM, WEEK_S, EngineConfig
from .segments import ExactSegment, FlatView, RaBitQSegment


@dataclass
class Incident:
    id: str
    service: str
    start: int
    end: int
    title: str = ""
    url: str = ""
    tags: dict = field(default_factory=dict)


def _week_of(ts: int) -> int:
    return (ts // DAY_S + 3) // 7          # Monday-aligned weeks (epoch day 0 was a Thursday)


class _Hot:
    def __init__(self):
        self.ts: list[int] = []
        self.M: list[np.ndarray] = []
        self.L: list[np.ndarray] = []
        self.peak: list[float] = []
        self._seg: ExactSegment | None = None

    def add(self, ts, m, l, peak):
        self.ts.append(int(ts)); self.M.append(m); self.L.append(l); self.peak.append(float(peak))
        self._seg = None

    def segment(self, service: str) -> ExactSegment:
        if self._seg is None:
            if self.ts:
                self._seg = ExactSegment(self.ts, np.stack(self.M), np.stack(self.L), self.peak, service=service)
            else:
                self._seg = ExactSegment([], np.zeros((0, METRIC_DIM)), np.zeros((0, LOG_DIM)), [], service=service)
        return self._seg

    def take_before(self, cutoff: int):
        idx = [i for i, t in enumerate(self.ts) if t < cutoff]
        keep = [i for i, t in enumerate(self.ts) if t >= cutoff]
        out = ([self.ts[i] for i in idx], [self.M[i] for i in idx], [self.L[i] for i in idx], [self.peak[i] for i in idx])
        self.ts = [self.ts[i] for i in keep]; self.M = [self.M[i] for i in keep]
        self.L = [self.L[i] for i in keep]; self.peak = [self.peak[i] for i in keep]
        self._seg = None
        return out


class _Scoped:
    """A FlatView restricted to some services."""

    def __init__(self, view: FlatView, services: set[str]):
        self.view, self.services = view, services

    def search_parts(self, qm, ql, w, k, ts_max=None, exclude=None):
        return self.view.search_parts(qm, ql, w, k, ts_max, exclude, self.services)


class Store:
    def __init__(self, root: str | Path, cfg: EngineConfig | None = None):
        self.root = Path(root)
        self.cfg = cfg or EngineConfig()
        self.lock = threading.RLock()
        (self.root / "segments").mkdir(parents=True, exist_ok=True)
        (self.root / "hot").mkdir(parents=True, exist_ok=True)
        self.hot: dict[str, _Hot] = defaultdict(_Hot)
        self.segments: dict[str, list[RaBitQSegment]] = defaultdict(list)
        self.incidents: dict[str, Incident] = {}
        self.library = ExactSegment([], np.zeros((0, METRIC_DIM)), np.zeros((0, LOG_DIM)), [], services=[], incident=[])
        self._view: FlatView | None = None
        self._load()

    # ---------------------------------------------------------------- persistence
    def _load(self):
        for svc_dir in sorted((self.root / "segments").iterdir()):
            for seg_dir in sorted(svc_dir.iterdir()):
                if seg_dir.suffix == ".tmp" or not (seg_dir / "meta.json").exists():
                    continue
                self.segments[svc_dir.name].append(RaBitQSegment(seg_dir))
        inc_file = self.root / "incidents.json"
        if inc_file.exists():
            for d in json.loads(inc_file.read_text()):
                self.incidents[d["id"]] = Incident(**d)
        lib = self.root / "library.npz"
        if lib.exists():
            z = np.load(lib, allow_pickle=True)
            self.library = ExactSegment(z["ts"], z["M"], z["L"], z["peak"], services=z["services"], incident=z["incident"])
        for f in (self.root / "hot").glob("*.npz"):
            z = np.load(f)
            h = self.hot[f.stem]
            for t, m, l, p in zip(z["ts"], z["M"], z["L"], z["peak"]):
                h.add(int(t), m, l, float(p))

    def checkpoint(self):
        """Persist hot buffers, incidents and the library."""
        with self.lock:
            for svc, h in self.hot.items():
                f = self.root / "hot" / f"{svc}.npz"
                if h.ts:
                    np.savez(f, ts=np.array(h.ts), M=np.stack(h.M), L=np.stack(h.L), peak=np.array(h.peak))
                elif f.exists():
                    f.unlink()
            (self.root / "incidents.json").write_text(json.dumps([asdict(i) for i in self.incidents.values()], indent=1))
            lib = self.library
            np.savez(self.root / "library.npz", ts=lib.ts, M=lib.M, L=lib.L, peak=lib._peak,
                     services=np.asarray(lib.services, dtype=object), incident=np.asarray(lib.incident, dtype=object))

    # ---------------------------------------------------------------- writes
    def add_window(self, service: str, ts: int, m: np.ndarray, l: np.ndarray, peak: float):
        with self.lock:
            self.hot[service].add(ts, m, l, peak)

    def seal(self, now: int) -> int:
        """Move hot windows from finished UTC days into daily segments."""
        made = 0
        with self.lock:
            cutoff = (now // DAY_S) * DAY_S
            for svc, h in list(self.hot.items()):
                ts, M, L, peak = h.take_before(cutoff)
                if not ts:
                    continue
                days = defaultdict(list)
                for i, t in enumerate(ts):
                    days[t // DAY_S].append(i)
                for day, idx in days.items():
                    self._add_segment(svc, "day", day * DAY_S, np.array(ts)[idx], np.stack(M)[idx],
                                      np.stack(L)[idx], np.array(peak)[idx])
                    made += 1
        return made

    def _add_segment(self, svc, kind, start, ts, M, L, peak):
        # Several sealings of the same day append a suffix instead of overwriting.
        base = self.root / "segments" / svc / f"{kind}-{start}"
        path, n = base, 1
        while path.exists():
            path = base.with_name(f"{base.name}-{n}"); n += 1
        seg = RaBitQSegment.build(path, svc, kind, ts, M, L, peak, seed=self.cfg.seed)
        self.segments[svc].append(seg)
        self._view = None
        return seg

    def compact(self, now: int) -> dict:
        """Merge daily segments older than 7 days into their week's segment (thinning
        the newly merged normal windows; an existing week segment is rewritten, not
        re-thinned) and drop anything past retention."""
        merged = dropped = 0
        with self.lock:
            for svc, segs in self.segments.items():
                groups = defaultdict(list)
                for s in segs:
                    if s.kind == "day" and s.end_ts < now - 7 * DAY_S:
                        groups[_week_of(s.start_ts)].append(s)
                for week, old in groups.items():
                    existing = [s for s in segs if s.kind == "week" and _week_of(s.start_ts) == week]
                    parts, keeps = [], []
                    for s in old:
                        p = s.raw()
                        parts.append(p); keeps.append(self._thin_mask(svc, p[0], p[3]))
                    for s in existing:
                        p = s.raw()
                        parts.append(p); keeps.append(np.ones(len(p[0]), bool))
                    ts = np.concatenate([p[0] for p in parts]); M = np.concatenate([p[1] for p in parts])
                    L = np.concatenate([p[2] for p in parts]); peak = np.concatenate([p[3] for p in parts])
                    keep = np.concatenate(keeps)
                    for s in old + existing:
                        segs.remove(s); s.close(); shutil.rmtree(s.path)
                    self._view = None
                    if keep.any():
                        self._add_segment(svc, "week", int(week * WEEK_S - 3 * DAY_S), ts[keep], M[keep], L[keep], peak[keep])
                    merged += 1
                horizon = now - self.cfg.retention_days * DAY_S
                for s in [s for s in segs if s.end_ts < horizon]:
                    segs.remove(s); s.close(); shutil.rmtree(s.path)
                    self._view = None
                    dropped += 1
        return {"merged_weeks": merged, "dropped_segments": dropped}

    def _thin_mask(self, svc, ts, peak):
        order = np.argsort(ts)
        keep = np.zeros(len(ts), bool)
        keep[order[:: self.cfg.thin_normal_every]] = True
        keep |= peak >= 3.0
        pad = self.cfg.incident_pad_s
        for inc in self.incidents.values():
            if inc.service == svc:
                keep |= (ts >= inc.start - pad) & (ts <= inc.end + pad)
        return keep

    # ---------------------------------------------------------------- incidents
    def label(self, inc: Incident) -> int:
        """Record an incident and copy its windows into the permanent library."""
        with self.lock:
            self.incidents[inc.id] = inc
            pad = self.cfg.incident_pad_s
            ts_l, M_l, L_l, P_l = [], [], [], []
            for seg in [self.hot[inc.service].segment(inc.service)] + self.segments.get(inc.service, []):
                if len(seg) == 0:
                    continue
                rows = np.flatnonzero((seg.ts >= inc.start) & (seg.ts <= inc.end + pad))
                if len(rows):
                    m, l = seg.vectors(rows)
                    ts_l.append(seg.ts[rows]); M_l.append(m); L_l.append(l); P_l.append(seg.peak(rows))
            lib = self.library
            keep = lib.incident != inc.id if len(lib) else np.zeros(0, bool)
            n_new = sum(len(t) for t in ts_l)
            self.library = ExactSegment(
                np.concatenate([lib.ts[keep]] + ts_l),
                np.concatenate([lib.M[keep]] + M_l) if n_new or len(lib) else np.zeros((0, METRIC_DIM)),
                np.concatenate([lib.L[keep]] + L_l) if n_new or len(lib) else np.zeros((0, LOG_DIM)),
                np.concatenate([lib._peak[keep]] + P_l),
                services=np.concatenate([lib.services[keep], np.full(n_new, inc.service, dtype=object)]),
                incident=np.concatenate([np.asarray(lib.incident, dtype=object)[keep], np.full(n_new, inc.id, dtype=object)]),
            )
            return n_new

    # ---------------------------------------------------------------- reads
    def view(self) -> FlatView:
        """All flat segments as one scan target (rebuilt after seal/compact)."""
        with self.lock:
            if self._view is None:
                self._view = FlatView([s for v in self.segments.values() for s in v])
            return self._view

    def searchables(self, services: list[str] | None = None) -> list:
        with self.lock:
            svcs = services if services is not None else sorted(set(self.hot) | set(self.segments))
            out = []
            for s in svcs:
                if s in self.hot and self.hot[s].ts:
                    out.append(self.hot[s].segment(s))
                out.extend(seg for seg in self.segments.get(s, []) if not seg.flat)
            view = self.view()
            if len(view):
                out.append(view if services is None else _Scoped(view, set(services)))
            if len(self.library):
                out.append(self.library)
            return out

    def stats(self) -> dict:
        with self.lock:
            segs = [s for v in self.segments.values() for s in v]
            n_seg = sum(len(s) for s in segs)
            ram = sum(s.ram_bytes() for s in segs)
            return {
                "services": sorted(set(self.hot) | set(self.segments)),
                "hot_windows": sum(len(h.ts) for h in self.hot.values()),
                "segment_windows": n_seg,
                "segments": len(segs),
                "segment_ram_bytes": ram,
                "segment_ram_bytes_per_window": ram / n_seg if n_seg else None,
                "segment_disk_bytes": sum(s.disk_bytes() for s in segs),
                "library_windows": len(self.library),
                "incidents": len(self.incidents),
            }
