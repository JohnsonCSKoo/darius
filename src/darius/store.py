"""Tiered window store.

hot       per-service ExactSegment of windows not yet sealed (current day)
daily     RaBitQSegment per service per UTC day, sealed when the day ends
weekly    daily segments older than 7 days merged per week, normal windows thinned
library   ExactSegment of windows around labelled incidents, kept forever
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .config import DAY_S, LOG_DIM, METRIC_DIM, N_ROLES, STEP_S, WEEK_S, WINDOW_STEPS, EngineConfig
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


def incident_type(inc: Incident) -> tuple[str, str]:
    """(key, name) of an incident's fault type: tags["type"] when set, else the title, compared
    without case and extra spaces. An incident with neither is a type of its own."""
    name = str(inc.tags.get("type") or inc.title or "").strip()
    return (" ".join(name.casefold().split()) or f"id:{inc.id}", name)


def _week_of(ts: int) -> int:
    return (ts // DAY_S + 3) // 7          # Monday-aligned weeks (epoch day 0 was a Thursday)


class _Hot:
    """Today's windows for one service, in growable arrays so a query can search them
    without copying (windows arrive every 30 s, so a cache rebuilt per new window
    re-stacked up to a day of vectors on almost every alert)."""

    def __init__(self, cap: int = 512):
        self.n = 0
        self._ts = np.zeros(cap, np.int64)
        self._M = np.zeros((cap, METRIC_DIM), np.float32)
        self._L = np.zeros((cap, LOG_DIM), np.float32)
        self._peak = np.zeros(cap, np.float32)
        self._size = np.full(cap, np.nan, np.float32)

    def __len__(self):
        return self.n

    @property
    def ts(self):
        return self._ts[:self.n]

    @property
    def M(self):
        return self._M[:self.n]

    @property
    def L(self):
        return self._L[:self.n]

    @property
    def peak(self):
        return self._peak[:self.n]

    @property
    def size(self):
        return self._size[:self.n]

    def add(self, ts, m, l, peak, size=float("nan")):
        if self.n == len(self._ts):
            cap = 2 * len(self._ts)
            for name in ("_ts", "_M", "_L", "_peak", "_size"):
                old = getattr(self, name)
                new = np.zeros((cap,) + old.shape[1:], old.dtype)
                new[:self.n] = old[:self.n]
                setattr(self, name, new)
        self._ts[self.n] = int(ts); self._M[self.n] = m; self._L[self.n] = l; self._peak[self.n] = float(peak)
        self._size[self.n] = float(size)
        self.n += 1

    def segment(self, service: str) -> ExactSegment:
        ts = self.ts
        if self.n > 1 and np.any(ts[1:] < ts[:-1]):           # not expected: steps close in order
            return ExactSegment(ts, self.M, self.L, self.peak, service=service, mnorm=self.size)
        return ExactSegment.presorted(ts, self.M, self.L, self.peak, service=service, mnorm=self.size)

    def take_before(self, cutoff: int):
        idx = self.ts < cutoff
        out = (self.ts[idx].copy(), self.M[idx].copy(), self.L[idx].copy(), self.peak[idx].copy(), self.size[idx].copy())
        keep = ~idx
        k = int(keep.sum())
        cap = max(512, 2 * k)
        for name in ("_ts", "_M", "_L", "_peak", "_size"):    # fresh buffers: a query may still hold views of the old ones
            arr = getattr(self, name)
            new = np.zeros((cap,) + arr.shape[1:], arr.dtype)
            new[:k] = arr[:self.n][keep]
            setattr(self, name, new)
        self.n = k
        return out


class _Scoped:
    """A FlatView restricted to some services."""

    def __init__(self, view: FlatView, services: set[str]):
        self.view, self.services = view, services

    def search_parts(self, qm, ql, w, k, ts_max=None, exclude=None):
        return self.view.search_parts(qm, ql, w, k, ts_max, exclude, self.services)


ZDISK_CACHE_DAYS = 4096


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
        self.library = ExactSegment([], np.zeros((0, METRIC_DIM)), np.zeros((0, LOG_DIM)), [], services=[], incident=[],
                                    zwin=np.zeros((0, WINDOW_STEPS, N_ROLES)), mnorm=np.zeros(0))
        self._view: FlatView | None = None
        # v0.7: window end ts per service for windows at a data-gap edge (gap_edges = "skip"),
        # and the library's leave-one-out R@1 from the last calibration (novelty_mode "auto")
        self.edges: dict[str, set[int]] = defaultdict(set)
        self.library_r1: float | None = None
        self.library_r1_history: list = []          # v0.8: every calibration's value (strict_band)
        # Per-step z-scores (fp16, 16 B per 10 s step): the incident library needs raw
        # z windows for the reranker, and compressed segments cannot reproduce them.
        (self.root / "zseries").mkdir(parents=True, exist_ok=True)
        self.zhot: dict[str, dict[int, np.ndarray]] = defaultdict(dict)
        # Flushed days read back from disk, kept in RAM (138 KB per service-day). A query
        # reads up to a few hundred z windows (veto, reranker); reopening a file for each
        # one made the live query path ~100x slower than the benchmarks.
        self._zdisk: dict[tuple[str, int], np.ndarray | None] = {}
        self.keep_raw = self.cfg.second_view != "off"          # the last-hour view needs step values back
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
            n = len(z["ts"])
            zw = z["zwin"] if "zwin" in z.files else np.zeros((n, WINDOW_STEPS, N_ROLES), np.float16)
            mn = z["mnorm"] if "mnorm" in z.files else np.zeros(n, np.float16)
            second = {k: z[f"second_{k}"] for k in ("z", "m", "size")} if "second_z" in z.files else None
            self.library = ExactSegment(z["ts"], z["M"], z["L"], z["peak"], services=z["services"],
                                        incident=z["incident"], zwin=zw, mnorm=mn, second=second)
        ef = self.root / "edges.json"
        if ef.exists():
            for svc, ts in json.loads(ef.read_text()).items():
                self.edges[svc] = set(ts)
        for f in (self.root / "hot").glob("z_*.npy"):
            svc, day = f.stem[2:].rsplit("_", 1)
            self.zhot[svc][int(day)] = np.load(f)
        for f in (self.root / "hot").glob("*.npz"):
            z = np.load(f)
            h = self.hot[f.stem]
            sz = z["size"] if "size" in z.files else np.full(len(z["ts"]), np.nan, np.float32)
            for t, m, l, p, q in zip(z["ts"], z["M"], z["L"], z["peak"], sz):
                h.add(int(t), m, l, float(p), float(q))

    def checkpoint(self, hot: bool = True):
        """Persist incidents and the library, and (hot=True) the hot buffers and z-series.
        A label only needs the first part; rewriting a day of hot windows per label is slow
        when labels are frequent."""
        with self.lock:
            (self.root / "incidents.json").write_text(json.dumps([asdict(i) for i in self.incidents.values()], indent=1))
            lib = self.library
            np.savez(self.root / "library.npz", ts=lib.ts, M=lib.M, L=lib.L, peak=lib._peak,
                     services=np.asarray(lib.services, dtype=object), incident=np.asarray(lib.incident, dtype=object),
                     zwin=lib.zwin, mnorm=lib.mnorm, **{f"second_{k}": v for k, v in (lib.second or {}).items()})
            if not hot:
                return
            (self.root / "edges.json").write_text(json.dumps({s: sorted(v) for s, v in self.edges.items() if v}))
            for svc, h in self.hot.items():
                f = self.root / "hot" / f"{svc}.npz"
                if len(h):
                    np.savez(f, ts=h.ts, M=h.M, L=h.L, peak=h.peak, size=h.size)
                elif f.exists():
                    f.unlink()
            for f in (self.root / "hot").glob("z_*.npy"):
                f.unlink()
            for svc, days in self.zhot.items():
                for day, arr in days.items():
                    np.save(self.root / "hot" / f"z_{svc}_{day}.npy", arr)

    # ---------------------------------------------------------------- writes
    def add_window(self, service: str, ts: int, m: np.ndarray, l: np.ndarray, peak: float,
                   size: float = float("nan"), edge: bool = False):
        """size: the window's pre-normalisation metric norm (rerank.window_size), for the
        magnitude term against history (v0.6). edge: the window holds a step with no data
        in any role (v0.7, gap_edges)."""
        with self.lock:
            self.hot[service].add(ts, m, l, peak, size)
            if edge:
                self.edges[service].add(int(ts))

    # ---------------------------------------------------------------- z-score series
    def add_z(self, service: str, step_ts: int, z: np.ndarray):
        day = int(step_ts // DAY_S)
        with self.lock:
            arr = self.zhot[service].get(day)
            if arr is None:
                arr = self.zhot[service][day] = np.full((DAY_S // STEP_S, N_ROLES), np.nan, np.float16)
            arr[(int(step_ts) % DAY_S) // STEP_S] = z

    def _zrows(self, service: str, day: int, idx: np.ndarray) -> np.ndarray | None:
        """Rows idx of a day's z series (float32, NaN = no data). Late steps of an already
        flushed day (another service crossed midnight first and triggered the seal) live
        in memory and are merged over the file row by row."""
        arr = self.zhot.get(service, {}).get(day)
        key = (service, day)
        with self.lock:
            if key not in self._zdisk:
                if len(self._zdisk) >= ZDISK_CACHE_DAYS:
                    self._zdisk.pop(next(iter(self._zdisk)))
                f = self.root / "zseries" / service / f"{day}.npy"
                self._zdisk[key] = np.load(f) if f.exists() else None
            disk = self._zdisk[key]
        if arr is None and disk is None:
            return None
        if disk is None:
            return arr[idx].astype(np.float32)
        out = disk[idx].astype(np.float32)
        if arr is not None:
            a = arr[idx]
            have = ~np.isnan(a)
            out[have] = a[have]
        return out

    def z_window(self, service: str, end_ts: int) -> np.ndarray | None:
        """(30, R) z-scores of the window ending at end_ts; missing steps are 0. None if no data."""
        W, ok = self.z_windows(np.array([service], dtype=object), np.array([int(end_ts)]))
        return W[0] if ok[0] else None

    def z_windows(self, services: np.ndarray, end_ts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Batch of windows: (N, 30, R) z-scores (missing steps 0) and ok[N] (False = no data at all).
        One gather per (service, day) instead of one lookup per window."""
        end_ts = np.asarray(end_ts, np.int64)
        services = np.asarray(services, dtype=object)
        n = len(end_ts)
        out = np.full((n, WINDOW_STEPS, N_ROLES), np.nan, np.float32)
        if n == 0:
            return out, np.zeros(0, bool)
        steps = end_ts[:, None] - np.arange(WINDOW_STEPS - 1, -1, -1)[None, :] * STEP_S
        days = steps // DAY_S
        rows = (steps % DAY_S) // STEP_S
        for svc in set(services.tolist()):
            sm = (services == svc)[:, None]
            for day in np.unique(days[sm[:, 0]]):
                m = sm & (days == day)
                r = self._zrows(svc, int(day), rows[m])
                if r is not None:
                    out[m] = r
        ok = ~np.isnan(out).all(axis=(1, 2))
        return np.nan_to_num(out), ok

    # ---------------------------------------------------------------- raw step values (second_view only)
    def _raw_files(self, service: str, day: int) -> tuple[Path, Path]:
        d = self.root / "raw" / service
        return d / f"{day}.f32", d / f"{day}.npz"                      # being written, sealed (compressed)

    def add_raw(self, service: str, first_ts: int, block: np.ndarray) -> None:
        """Write consecutive step values to the day files (nothing stays in RAM)."""
        steps = np.arange(len(block)) * STEP_S + int(first_ts)
        with self.lock:
            for day in np.unique(steps // DAY_S):
                sel = steps // DAY_S == day
                f, _ = self._raw_files(service, int(day))
                if not f.exists():
                    f.parent.mkdir(parents=True, exist_ok=True)
                    np.full((DAY_S // STEP_S, N_ROLES), np.nan, np.float32).tofile(f)
                with open(f, "r+b") as h:
                    h.seek(int((steps[sel][0] % DAY_S) // STEP_S) * N_ROLES * 4)
                    h.write(np.ascontiguousarray(block[sel], np.float32).tobytes())

    def _raw_day(self, service: str, day: int) -> np.ndarray | None:
        f, sealed = self._raw_files(service, day)
        out = None
        if sealed.exists():
            with np.load(sealed) as z:
                out = z["v"]
        if f.exists():
            new = np.fromfile(f, np.float32).reshape(-1, N_ROLES)
            out = new if out is None else np.where(np.isnan(new), out, new)
        return out

    def raw_windows(self, service: str, end_ts: np.ndarray, n: int) -> np.ndarray:
        """(len(end_ts), n, R) step values ending at each end_ts; NaN where nothing is stored."""
        end_ts = np.asarray(end_ts, np.int64)
        out = np.full((len(end_ts), n, N_ROLES), np.nan, np.float32)
        steps = end_ts[:, None] - np.arange(n - 1, -1, -1)[None, :] * STEP_S
        with self.lock:
            for day in np.unique(steps // DAY_S):
                d = self._raw_day(service, int(day))
                if d is not None:
                    m = steps // DAY_S == day
                    out[m] = d[(steps[m] % DAY_S) // STEP_S]
        return out

    def _seal_raw(self, cutoff_day: int) -> None:
        for f in (self.root / "raw").glob("*/*.f32"):
            if int(f.stem) < cutoff_day:
                v, (_, sealed) = self._raw_day(f.parent.name, int(f.stem)), self._raw_files(f.parent.name, int(f.stem))
                tmp = sealed.with_suffix(".tmp")
                with open(tmp, "wb") as h:
                    np.savez_compressed(h, v=v)
                os.replace(tmp, sealed)
                f.unlink()

    def _flush_z(self, cutoff_day: int):
        for svc, days in self.zhot.items():
            for day in [d for d in days if d < cutoff_day]:
                d = self.root / "zseries" / svc
                d.mkdir(parents=True, exist_ok=True)
                arr = days.pop(day)
                self._zdisk.pop((svc, day), None)
                f = d / f"{day}.npy"
                if f.exists():                                # merge late steps into the flushed day
                    disk = np.load(f)
                    have = ~np.isnan(arr)
                    disk[have] = arr[have]
                    arr = disk
                np.save(f, arr)

    def seal(self, now: int) -> int:
        """Move hot windows from finished UTC days into daily segments."""
        made = 0
        with self.lock:
            cutoff = (now // DAY_S) * DAY_S
            self._flush_z(cutoff // DAY_S)
            if self.keep_raw:
                self._seal_raw(cutoff // DAY_S)
            for svc, h in list(self.hot.items()):
                ts, M, L, peak, size = h.take_before(cutoff)
                if not len(ts):
                    continue
                days = defaultdict(list)
                for i, t in enumerate(ts):
                    days[t // DAY_S].append(i)
                for day, idx in days.items():
                    self._add_segment(svc, "day", day * DAY_S, ts[idx], M[idx], L[idx], peak[idx], size[idx])
                    made += 1
        return made

    def _add_segment(self, svc, kind, start, ts, M, L, peak, size=None):
        # Several sealings of the same day append a suffix instead of overwriting.
        base = self.root / "segments" / svc / f"{kind}-{start}"
        path, n = base, 1
        while path.exists():
            path = base.with_name(f"{base.name}-{n}"); n += 1
        seg = RaBitQSegment.build(path, svc, kind, ts, M, L, peak, seed=self.cfg.seed, mnorm=size)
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
                    size = np.concatenate([p[4] for p in parts])
                    keep = np.concatenate(keeps)
                    for s in old + existing:
                        segs.remove(s); s.close(); shutil.rmtree(s.path)
                    self._view = None
                    if keep.any():
                        self._add_segment(svc, "week", int(week * WEEK_S - 3 * DAY_S), ts[keep], M[keep], L[keep],
                                          peak[keep], size[keep])
                    merged += 1
                horizon = now - self.cfg.retention_days * DAY_S
                for s in [s for s in segs if s.end_ts < horizon]:
                    segs.remove(s); s.close(); shutil.rmtree(s.path)
                    self._view = None
                    dropped += 1
            horizon_day = (now - self.cfg.retention_days * DAY_S) // DAY_S
            for f in (self.root / "zseries").glob("*/*.npy"):
                if int(f.stem) < horizon_day:
                    f.unlink()
                    self._zdisk.pop((f.parent.name, int(f.stem)), None)
            for f in (self.root / "raw").glob("*/*"):
                if f.stem.isdigit() and int(f.stem) < horizon_day:
                    f.unlink()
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
            new_ts = np.concatenate(ts_l) if ts_l else np.zeros(0, np.int64)
            zw, _ = self.z_windows(np.full(n_new, inc.service, dtype=object), new_ts)   # no data -> zeros
            from .rerank import window_size
            mn = window_size(zw) if n_new else np.zeros(0, np.float32)
            old_zw = lib.zwin if lib.zwin is not None else np.zeros((len(lib), WINDOW_STEPS, N_ROLES), np.float16)
            old_mn = lib.mnorm if lib.mnorm is not None else np.zeros(len(lib), np.float16)
            second = None
            if self.keep_raw:
                from . import lasthour
                new = lasthour.library_view(self.raw_windows(inc.service, new_ts, lasthour.RAW_STEPS))
                old = lib.second or lasthour.empty_view(len(lib))
                second = {k: np.concatenate([old[k][keep], new[k]]) for k in new}
            self.library = ExactSegment(
                np.concatenate([lib.ts[keep]] + ts_l),
                np.concatenate([lib.M[keep]] + M_l) if n_new or len(lib) else np.zeros((0, METRIC_DIM)),
                np.concatenate([lib.L[keep]] + L_l) if n_new or len(lib) else np.zeros((0, LOG_DIM)),
                np.concatenate([lib._peak[keep]] + P_l),
                services=np.concatenate([lib.services[keep], np.full(n_new, inc.service, dtype=object)]),
                incident=np.concatenate([np.asarray(lib.incident, dtype=object)[keep], np.full(n_new, inc.id, dtype=object)]),
                zwin=np.concatenate([old_zw[keep], zw.astype(np.float16)]),
                mnorm=np.concatenate([old_mn[keep], mn.astype(np.float16)]),
                second=second,
            )
            return n_new

    def close(self) -> None:
        """Release the segments' memory maps, so the data directory can be moved or deleted
        (Windows refuses while they are open). The store cannot be searched afterwards."""
        with self.lock:
            for segs in self.segments.values():
                for s in segs:
                    s.close()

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
                if s in self.hot and len(self.hot[s]):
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
                "hot_windows": sum(len(h) for h in self.hot.values()),
                "segment_windows": n_seg,
                "segments": len(segs),
                "segment_ram_bytes": ram,
                "segment_ram_bytes_per_window": ram / n_seg if n_seg else None,
                "segment_disk_bytes": sum(s.disk_bytes() for s in segs),
                "library_windows": len(self.library),
                "library_ram_bytes_per_window": self.library.ram_bytes() / len(self.library) if len(self.library) else None,
                "raw_disk_bytes": sum(f.stat().st_size for f in (self.root / "raw").glob("*/*")),
                "zseries_disk_bytes": sum(f.stat().st_size for f in (self.root / "zseries").glob("*/*.npy")),
                "incidents": len(self.incidents),
            }
