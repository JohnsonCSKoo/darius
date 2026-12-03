"""Window containers that share one search/lookup interface.

ExactSegment   float32 vectors, exact scan. Used for the hot tier, the incident
               library and the benchmark's exact reference.
RaBitQSegment  immutable on-disk segment: RaBitQ codes in RAM, float16 vectors
               memory-mapped from disk for rerank and temporal lookups.
FlatView       all flat segments concatenated and scanned with one lookup table.

All rows are kept in time order ("time rows"). The metric IVF index stores its own
list order plus `order` (list row -> time row).
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import numpy as np

from .config import LOG_DIM, METRIC_DIM, STRIDE_S
from .rabitq import distance_estimate, RaBitQIndex, query_lut, random_rotation, scan_ip

_ROT_M = None
_ROT_L = None

TS_EPOCH = 1_577_836_800      # 2020-01-01; uint32 seconds from here last until 2156
IVF_MIN_ROWS = 20_000


def rotations(seed: int = 7):
    global _ROT_M, _ROT_L
    if _ROT_M is None:
        _ROT_M = random_rotation(METRIC_DIM, seed)
        _ROT_L = random_rotation(LOG_DIM, seed + 1)
    return _ROT_M, _ROT_L


def fuse(sm: np.ndarray, sl: np.ndarray, ql: np.ndarray, w: float) -> np.ndarray:
    """Late fusion. A query with no informative log lines is scored on metrics alone."""
    if w >= 1.0:
        return sm
    if w <= 0.0:
        return sl
    if not np.any(ql):
        return sm
    return w * sm + (1.0 - w) * sl


class _Base:
    ts: np.ndarray            # absolute seconds, ascending
    services: np.ndarray      # per-row service name (object array) or None
    service: str | None
    incident: np.ndarray | None = None

    def __len__(self) -> int:
        return len(self.ts)

    def service_of(self, rows: np.ndarray) -> np.ndarray:
        if self.services is not None:
            return self.services[rows]
        return np.full(len(rows), self.service, dtype=object)

    def vectors(self, rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        raise NotImplementedError

    def peak(self, rows: np.ndarray) -> np.ndarray:
        raise NotImplementedError

    def size(self, rows: np.ndarray) -> np.ndarray:
        """Pre-normalisation metric norm per row (v0.6, magnitude term); NaN where unknown."""
        return np.full(len(rows), np.nan, np.float32)

    def ts_mask(self, ts_max: int | None, exclude: tuple[str, int, int] | None = None) -> np.ndarray | None:
        """Rows allowed by a time cutoff and an optional (service, start, end) exclusion."""
        mask = None
        if ts_max is None and exclude is None:
            return None
        ts = self.ts
        if ts_max is not None:
            mask = ts <= ts_max
        if exclude is not None:
            svc, a, b = exclude
            ex = (ts >= a) & (ts <= b)
            if self.services is not None:
                ex &= self.services == svc
            elif self.service != svc:
                ex[:] = False
            mask = ~ex if mask is None else (mask & ~ex)
        return mask

    def chain(self, rows: np.ndarray, qms: list[np.ndarray], qls: list[np.ndarray], w: float, slack: int) -> np.ndarray:
        """Temporal consistency. For each hit row (aligned with query window 0), score
        query window i against the history window i strides earlier (best within
        +-slack strides) and average the available scores."""
        rows = np.asarray(rows, np.int64)
        n = len(self)
        ts = self.ts
        # v0.7: when the hits cover most of an in-RAM segment (the incident library, scored in
        # full on every query), score every row once instead of gathering and de-duplicating
        # the neighbours (same arithmetic per row; it was ~half of GAIA query time)
        dense = getattr(self, "M", None) is not None and 2 * len(rows) >= n
        # Every (query window i, shift d) neighbour of every hit, gathered in one read.
        shifts = [(i, d) for i in range(1, len(qms)) for d in range(-slack, slack + 1)]
        if shifts:
            nb = np.stack([rows - i + d for i, d in shifts])                  # (K, R)
            ok = (nb >= 0) & (nb < n)
            nbc = np.clip(nb, 0, n - 1)
            target = ts[rows][None, :] - np.array([i for i, _ in shifts])[:, None] * STRIDE_S
            ok &= np.abs(ts[nbc] - target) <= slack * STRIDE_S
            if self.services is not None:
                ok &= self.services[nbc] == self.services[rows][None, :]
            if self.incident is not None:
                ok &= self.incident[nbc] == self.incident[rows][None, :]
            uniq = None if dense else np.unique(np.concatenate([rows, nbc[ok]]))
        else:
            uniq = None if dense else np.unique(rows)
        if dense:
            M, L = self.M, self.L
            fused = [fuse(M @ qm, L @ ql, ql, w) for qm, ql in zip(qms, qls)]   # per window, every row
            total = fused[0][rows].astype(np.float64)
        else:
            M, L = self.vectors(uniq)
            fused = [fuse(M @ qm, L @ ql, ql, w) for qm, ql in zip(qms, qls)]   # per window, over uniq
            total = fused[0][np.searchsorted(uniq, rows)].astype(np.float64)
        count = np.ones(len(rows))
        if shifts:
            pos = nbc if dense else np.searchsorted(uniq, nbc)
            top = n - 1 if dense else len(uniq) - 1
            for i in range(1, len(qms)):
                sel = [k for k, (ii, _) in enumerate(shifts) if ii == i]
                cand = np.where(ok[sel], fused[i][np.minimum(pos[sel], top)], -np.inf)
                best = cand.max(axis=0)
                found = np.isfinite(best)
                total[found] += best[found]
                count[found] += 1
        return (total / count).astype(np.float32)


class ExactSegment(_Base):
    """Rows sorted by (service, ts) so one service's windows are contiguous for chain()."""

    def __init__(self, ts, M, L, peak, service=None, services=None, incident=None, zwin=None, mnorm=None,
                 second=None):
        if services is not None and len(services):
            order = np.lexsort((np.asarray(ts), np.asarray(services).astype(str)))
        else:
            order = np.argsort(np.asarray(ts), kind="stable")
        self.ts = np.asarray(ts, np.int64)[order]
        self.M = np.asarray(M, np.float32)[order]
        self.L = np.asarray(L, np.float32)[order]
        self._peak = np.asarray(peak, np.float32)[order]
        self.service = service
        self.services = None if services is None else np.asarray(services, dtype=object)[order]
        self.incident = None if incident is None else np.asarray(incident)[order]
        # v0.3 incident library extras: raw z-score windows (fp16, for the reranker) and the
        # pre-normalisation metric norm (fp16, for the magnitude term)
        self.zwin = None if zwin is None else np.asarray(zwin, np.float16)[order]
        self.mnorm = None if mnorm is None else np.asarray(mnorm, np.float16)[order]
        self.second = None if second is None else {k: v[order] for k, v in second.items()}     # lasthour.library_view

    @classmethod
    def presorted(cls, ts, M, L, peak, service=None, mnorm=None):
        """Wrap arrays already in time order (one service) without copying them."""
        seg = cls.__new__(cls)
        seg.ts, seg.M, seg.L, seg._peak = ts, M, L, peak
        seg.service, seg.services, seg.incident, seg.zwin, seg.mnorm = service, None, None, None, mnorm
        seg.second = None
        return seg

    def vectors(self, rows):
        return self.M[rows], self.L[rows]

    def peak(self, rows):
        return self._peak[rows]

    def size(self, rows):
        if self.mnorm is None:
            return np.full(len(rows), np.nan, np.float32)
        return np.asarray(self.mnorm[rows], np.float32)

    def search(self, qm, ql, w, k, nprobe=None, ts_max=None, exclude=None):
        if len(self) == 0:
            return np.zeros(0, np.int64), np.zeros(0, np.float32)
        s = fuse(self.M @ qm, self.L @ ql, ql, w)
        mask = self.ts_mask(ts_max, exclude)
        if mask is not None:
            s = np.where(mask, s, -np.inf)
        k = min(k, len(s))
        rows = np.argpartition(-s, k - 1)[:k]
        rows = rows[np.isfinite(s[rows])]
        rows = rows[np.argsort(-s[rows])]
        return rows, s[rows].astype(np.float32)

    def ram_bytes(self) -> int:
        extra = sum(a.nbytes for a in (self.zwin, self.mnorm, *(self.second or {}).values()) if a is not None)
        return self.M.nbytes + self.L.nbytes + self.ts.nbytes + self._peak.nbytes + extra


class RaBitQSegment(_Base):
    """Immutable segment directory:
        meta.json, ts.npy (uint32 s since TS_EPOCH), m_*.npy, l_*.npy, [order.npy]  -> RAM
        vec_m.npy, vec_l.npy (float16), peak.npy (float16), [mnorm.npy (float16)]  -> mmap

    mnorm (v0.6) is each window's pre-normalisation metric norm, for the magnitude term
    against history; segments written before v0.6 have none (size() is NaN).

    Segments under IVF_MIN_ROWS rows are flat and zero-centred, which lets a FlatView
    scan many of them as one array with one lookup table per query. Larger segments
    use IVF and keep `order` (list row -> time row).
    """

    services = None

    def __init__(self, path: Path):
        self.path = Path(path)
        meta = json.loads((self.path / "meta.json").read_text())
        self.meta = meta
        self.service = meta["service"]
        self.kind = meta["kind"]
        self.start_ts = int(meta["start_ts"])
        self.end_ts = int(meta["end_ts"])
        rot_m, rot_l = rotations(meta.get("seed", 7))
        load = lambda n: np.load(self.path / f"{n}.npy")       # noqa: E731
        ts = load("ts")
        if meta.get("ts_epoch") == TS_EPOCH:
            self._ts32 = ts
        else:                                                   # v0.1 layout: offsets from start
            self._ts32 = (self.start_ts + ts.astype(np.int64) - TS_EPOCH).astype(np.uint32)
        self.order = load("order") if (self.path / "order.npy").exists() else None
        if self.order is not None and np.array_equal(self.order, np.arange(len(self.order))):
            self.order = None
        self.m_index = RaBitQIndex.from_arrays({k: load(k) for k in
                                                 ("m_centroids", "m_codes", "m_norm", "m_ipxo", "m_offsets")}, "m", rot_m)
        self.l_index = RaBitQIndex.from_arrays({k: load(k) for k in
                                                 ("l_centroids", "l_codes", "l_norm", "l_ipxo", "l_offsets")}, "l", rot_l)
        self.flat = (self.order is None and len(self.m_index.centroids) == 1
                     and not self.m_index.centroids.any() and not self.l_index.centroids.any())
        self.vec_m = np.load(self.path / "vec_m.npy", mmap_mode="r")
        self.vec_l = np.load(self.path / "vec_l.npy", mmap_mode="r")
        self._peak = np.load(self.path / "peak.npy", mmap_mode="r")
        f = self.path / "mnorm.npy"
        self._mnorm = np.load(f, mmap_mode="r") if f.exists() else None

    @property
    def ts(self) -> np.ndarray:
        return self._ts32.astype(np.int64) + TS_EPOCH

    def __len__(self) -> int:
        return len(self._ts32)

    # ---------------------------------------------------------------- build
    @staticmethod
    def build(path: Path, service: str, kind: str, ts, M, L, peak, nlist: int | None = None, seed: int = 7,
              mnorm=None) -> "RaBitQSegment":
        path = Path(path)
        tmp = path.with_name(path.name + ".tmp")
        if tmp.exists():
            shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        order_t = np.argsort(np.asarray(ts), kind="stable")
        ts = np.asarray(ts, np.int64)[order_t]
        M = np.asarray(M, np.float32)[order_t]
        L = np.asarray(L, np.float32)[order_t]
        peak = np.asarray(peak, np.float32)[order_t]
        mnorm = None if mnorm is None else np.asarray(mnorm, np.float32)[order_t]
        rot_m, rot_l = rotations(seed)
        if nlist is None:
            nlist = 1 if len(ts) < IVF_MIN_ROWS else int(round(np.sqrt(len(ts)) / 2))
        m_index, order = RaBitQIndex.build(M, rot_m, nlist=nlist, seed=seed, center="zero")
        l_index, _ = RaBitQIndex.build(L, rot_l, nlist=1, center="zero")      # flat: stays in time order
        arrays = {"ts": (ts - TS_EPOCH).astype(np.uint32),
                  **m_index.to_arrays("m"), **l_index.to_arrays("l"),
                  "vec_m": M.astype(np.float16), "vec_l": L.astype(np.float16), "peak": peak.astype(np.float16)}
        if mnorm is not None:
            arrays["mnorm"] = mnorm.astype(np.float16)
        if nlist > 1:
            arrays["order"] = order.astype(np.uint32)
        for name, arr in arrays.items():
            np.save(tmp / f"{name}.npy", arr)
        meta = {"service": service, "kind": kind, "start_ts": int(ts[0]) if len(ts) else 0,
                "end_ts": int(ts[-1]) if len(ts) else 0, "n": int(len(ts)), "nlist": int(nlist), "seed": seed,
                "ts_epoch": TS_EPOCH, "format": 2}
        (tmp / "meta.json").write_text(json.dumps(meta))
        if path.exists():
            shutil.rmtree(path)
        os.replace(tmp, path)
        return RaBitQSegment(path)

    # ---------------------------------------------------------------- access
    def vectors(self, rows):
        rows = np.asarray(rows)
        return np.asarray(self.vec_m[rows], np.float32), np.asarray(self.vec_l[rows], np.float32)

    def peak(self, rows):
        return np.asarray(self._peak[np.asarray(rows)], np.float32)

    def size(self, rows):
        if self._mnorm is None:
            return np.full(len(rows), np.nan, np.float32)
        return np.asarray(self._mnorm[np.asarray(rows)], np.float32)

    def search(self, qm, ql, w, k, nprobe=8, ts_max=None, exclude=None):
        if len(self) == 0:
            return np.zeros(0, np.int64), np.zeros(0, np.float32)
        mask = self.ts_mask(ts_max, exclude)
        if mask is not None and not mask.any():
            return np.zeros(0, np.int64), np.zeros(0, np.float32)
        lmask = None if mask is None else (mask if self.order is None else mask[self.order])
        lrows, _ = self.m_index.search(qm, k, nprobe, lmask)
        cand_m = (lrows if self.order is None else self.order[lrows]).astype(np.int64)
        if np.any(ql):
            cand_l, _ = self.l_index.search(ql, k, 1, mask)
            cand = np.union1d(cand_m, cand_l)
        else:
            cand = cand_m
        m, l = self.vectors(cand)
        s = fuse(m @ qm, l @ ql, ql, w)
        o = np.argsort(-s)[:k]
        return cand[o], s[o].astype(np.float32)

    def ram_bytes(self) -> int:
        return (self.m_index.ram_bytes() + self.l_index.ram_bytes() + self._ts32.nbytes
                + (self.order.nbytes if self.order is not None else 0))

    def disk_bytes(self) -> int:
        return sum(f.stat().st_size for f in self.path.iterdir())

    def close(self) -> None:
        """Release memory maps (Windows will not delete a mapped file)."""
        for name in ("vec_m", "vec_l", "_peak", "_mnorm"):
            arr = getattr(self, name, None)
            mm = getattr(arr, "_mmap", None)
            if mm is not None:
                mm.close()
            setattr(self, name, None)

    def raw(self):
        """Full-precision copies for merges: (ts, M, L, peak, mnorm); mnorm is NaN when unknown."""
        return (self.ts, np.asarray(self.vec_m, np.float32), np.asarray(self.vec_l, np.float32),
                np.asarray(self._peak, np.float32), self.size(np.arange(len(self))))


class FlatView:
    """Every flat RaBitQ segment scanned as one array.

    One lookup table per query modality covers all rows (segments are zero-centred
    and share the rotation). The segments' code arrays are rebound to slices of the
    concatenated arrays, so RAM is not duplicated.
    """

    def __init__(self, segments: list[RaBitQSegment]):
        self.segs = [s for s in segments if s.flat and len(s)]
        sizes = [len(s) for s in self.segs]
        self.offsets = np.r_[0, np.cumsum(sizes)].astype(np.int64)
        cat = lambda xs, dt, w=None: (np.concatenate(xs) if xs else np.zeros((0,) if w is None else (0, w), dt))  # noqa: E731
        self.m_codes = cat([s.m_index.codes for s in self.segs], np.uint8, METRIC_DIM // 8)
        self.m_norm = cat([s.m_index.norm for s in self.segs], np.float16)
        self.m_ipxo = cat([s.m_index.ipxo for s in self.segs], np.float16)
        self.l_codes = cat([s.l_index.codes for s in self.segs], np.uint8, LOG_DIM // 8)
        self.l_norm = cat([s.l_index.norm for s in self.segs], np.float16)
        self.l_ipxo = cat([s.l_index.ipxo for s in self.segs], np.float16)
        self.ts32 = cat([s._ts32 for s in self.segs], np.uint32)
        for s, a, b in zip(self.segs, self.offsets[:-1], self.offsets[1:]):
            s.m_index.codes, s.m_index.norm, s.m_index.ipxo = self.m_codes[a:b], self.m_norm[a:b], self.m_ipxo[a:b]
            s.l_index.codes, s.l_index.norm, s.l_index.ipxo = self.l_codes[a:b], self.l_norm[a:b], self.l_ipxo[a:b]
            s._ts32 = self.ts32[a:b]
        self.service_names = [s.service for s in self.segs]
        rot_m, rot_l = rotations()
        self.P_m, self.P_l = rot_m, rot_l

    def __len__(self) -> int:
        return int(self.offsets[-1])

    def _mask(self, ts_max, exclude, services):
        mask = None
        if ts_max is not None:
            mask = self.ts32 <= np.uint32(max(0, ts_max - TS_EPOCH))
        if exclude is not None or services is not None:
            mask = np.ones(len(self), bool) if mask is None else mask
            for i, (s, a, b) in enumerate(zip(self.segs, self.offsets[:-1], self.offsets[1:])):
                if services is not None and s.service not in services:
                    mask[a:b] = False
                elif exclude is not None and s.service == exclude[0] and s.end_ts >= exclude[1] and s.start_ts <= exclude[2]:
                    t = self.ts32[a:b]
                    mask[a:b] &= ~((t >= exclude[1] - TS_EPOCH) & (t <= exclude[2] - TS_EPOCH))
        return mask

    @staticmethod
    def _estimate(q, P, codes, norm, ipxo):
        qn = float(np.linalg.norm(q))
        qp = (P @ (q / max(qn, 1e-12))).astype(np.float32)
        ip = scan_ip(codes, query_lut(qp, len(q)))
        return distance_estimate(ip, norm, ipxo, qn)

    @staticmethod
    def _top(d, mask, k):
        if mask is not None:
            d = np.where(mask, d, np.inf)
        k = min(k, len(d))
        rows = np.argpartition(d, k - 1)[:k] if k else np.zeros(0, np.int64)
        return rows[np.isfinite(d[rows])]

    def search_parts(self, qm, ql, w, k, ts_max=None, exclude=None, services=None):
        """Global top-k candidates per modality by RaBitQ estimate, reranked exactly.
        Returns [(segment, local time rows, fused scores)]."""
        if len(self) == 0:
            return []
        mask = self._mask(ts_max, exclude, services)
        if mask is not None and not mask.any():
            return []
        cand = self._top(self._estimate(qm, self.P_m, self.m_codes, self.m_norm, self.m_ipxo), mask, k)
        if np.any(ql) and w < 1.0:
            cl = self._top(self._estimate(ql, self.P_l, self.l_codes, self.l_norm, self.l_ipxo), mask, k)
            cand = np.union1d(cand, cl)
        seg_of = np.searchsorted(self.offsets, cand, side="right") - 1
        parts = []
        for si in np.unique(seg_of):
            seg = self.segs[si]
            rows = cand[seg_of == si] - self.offsets[si]
            m, l = seg.vectors(rows)
            parts.append((seg, rows, fuse(m @ qm, l @ ql, ql, w).astype(np.float32)))
        return parts

    def ram_bytes(self) -> int:
        return sum(a.nbytes for a in (self.m_codes, self.m_norm, self.m_ipxo, self.l_codes, self.l_norm,
                                      self.l_ipxo, self.ts32))
