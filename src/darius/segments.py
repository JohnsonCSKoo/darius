"""Window containers that share one search/lookup interface.

ExactSegment   float32 vectors, exact scan. Used for the hot tier, the incident
               library and the benchmark's exact reference.
RaBitQSegment  immutable on-disk segment: IVF-RaBitQ codes in RAM, float16
               vectors memory-mapped from disk for rerank and temporal lookups.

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
from .rabitq import RaBitQIndex, random_rotation

_ROT_M = None
_ROT_L = None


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

    def ts_mask(self, ts_max: int | None, exclude: tuple[str, int, int] | None = None) -> np.ndarray | None:
        """Rows allowed by a time cutoff and an optional (service, start, end) exclusion."""
        mask = None
        if ts_max is not None:
            mask = self.ts <= ts_max
        if exclude is not None:
            svc, a, b = exclude
            ex = (self.ts >= a) & (self.ts <= b)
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
        rows = np.asarray(rows)
        total = np.zeros(len(rows), np.float64)
        count = np.zeros(len(rows), np.float64)
        m0, l0 = self.vectors(rows)
        total += fuse(m0 @ qms[0], l0 @ qls[0], qls[0], w)
        count += 1
        svc0 = self.service_of(rows) if self.services is not None else None
        inc0 = self.incident[rows] if self.incident is not None else None
        for i in range(1, len(qms)):
            target = self.ts[rows] - i * STRIDE_S
            best = np.full(len(rows), -np.inf)
            for d in range(-slack, slack + 1):
                nb = rows - i + d
                ok = (nb >= 0) & (nb < len(self))
                nbc = np.clip(nb, 0, len(self) - 1)
                ok &= np.abs(self.ts[nbc] - target) <= slack * STRIDE_S
                if svc0 is not None:
                    ok &= self.services[nbc] == svc0
                if inc0 is not None:
                    ok &= self.incident[nbc] == inc0
                if not ok.any():
                    continue
                mm, ll = self.vectors(nbc[ok])
                s = fuse(mm @ qms[i], ll @ qls[i], qls[i], w)
                cur = best[ok]
                best[ok] = np.maximum(cur, s)
            found = np.isfinite(best)
            total[found] += best[found]
            count[found] += 1
        return (total / count).astype(np.float32)


class ExactSegment(_Base):
    """Rows sorted by (service, ts) so one service's windows are contiguous for chain()."""

    def __init__(self, ts, M, L, peak, service=None, services=None, incident=None):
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

    def vectors(self, rows):
        return self.M[rows], self.L[rows]

    def peak(self, rows):
        return self._peak[rows]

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
        return self.M.nbytes + self.L.nbytes + self.ts.nbytes + self._peak.nbytes


class RaBitQSegment(_Base):
    """Immutable segment directory:
        meta.json, ts.npy (uint32 offsets), order.npy (uint32), m_*.npy, l_*.npy  -> RAM
        vec_m.npy, vec_l.npy (float16), peak.npy (float16)                        -> mmap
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
        self._ts_off = load("ts")
        self.ts = self.start_ts + self._ts_off.astype(np.int64)
        self.order = load("order")
        self.m_index = RaBitQIndex.from_arrays({k: load(k) for k in
                                                 ("m_centroids", "m_codes", "m_norm", "m_ipxo", "m_offsets")}, "m", rot_m)
        self.l_index = RaBitQIndex.from_arrays({k: load(k) for k in
                                                 ("l_centroids", "l_codes", "l_norm", "l_ipxo", "l_offsets")}, "l", rot_l)
        self.vec_m = np.load(self.path / "vec_m.npy", mmap_mode="r")
        self.vec_l = np.load(self.path / "vec_l.npy", mmap_mode="r")
        self._peak = np.load(self.path / "peak.npy", mmap_mode="r")

    # ---------------------------------------------------------------- build
    @staticmethod
    def build(path: Path, service: str, kind: str, ts, M, L, peak, nlist: int | None = None, seed: int = 7) -> "RaBitQSegment":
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
        rot_m, rot_l = rotations(seed)
        if nlist is None:
            # Small segments scan flat: one lookup table per query, no per-list loop, and
            # no centroid table (which costs ~9 B/window at 27 lists x 1 KB / 2,880 rows).
            nlist = 1 if len(ts) < 20_000 else int(round(np.sqrt(len(ts)) / 2))
        m_index, order = RaBitQIndex.build(M, rot_m, nlist=nlist, seed=seed)
        l_index, _ = RaBitQIndex.build(L, rot_l, nlist=1)            # flat: stays in time order
        start = int(ts[0]) if len(ts) else 0
        arrays = {"ts": (ts - start).astype(np.uint32), "order": order.astype(np.uint32),
                  **m_index.to_arrays("m"), **l_index.to_arrays("l"),
                  "vec_m": M.astype(np.float16), "vec_l": L.astype(np.float16), "peak": peak.astype(np.float16)}
        for name, arr in arrays.items():
            np.save(tmp / f"{name}.npy", arr)
        meta = {"service": service, "kind": kind, "start_ts": start, "end_ts": int(ts[-1]) if len(ts) else 0,
                "n": int(len(ts)), "nlist": int(nlist), "seed": seed}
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

    def search(self, qm, ql, w, k, nprobe=8, ts_max=None, exclude=None, rerank=True):
        if len(self) == 0:
            return np.zeros(0, np.int64), np.zeros(0, np.float32)
        mask = self.ts_mask(ts_max, exclude)
        if mask is not None and not mask.any():
            return np.zeros(0, np.int64), np.zeros(0, np.float32)
        lrows, d = self.m_index.search(qm, k, nprobe, None if mask is None else mask[self.order])
        cand_m = self.order[lrows].astype(np.int64)
        if np.any(ql):
            cand_l, dl = self.l_index.search(ql, k, 1, mask)
            cand = np.union1d(cand_m, cand_l)
        else:
            cand_l, dl = np.zeros(0, np.int64), np.zeros(0, np.float32)
            cand = cand_m
        if rerank:
            m, l = self.vectors(cand)
            s = fuse(m @ qm, l @ ql, ql, w)
        else:                                          # estimates only (ablation)
            est_m = dict(zip(cand_m.tolist(), (1 - d / 2).tolist()))
            est_l = dict(zip(cand_l.tolist(), (1 - dl / 2).tolist()))
            sm = np.array([est_m.get(int(r), 0.0) for r in cand], np.float32)
            sl = np.array([est_l.get(int(r), 0.0) for r in cand], np.float32)
            s = fuse(sm, sl, ql, w)
        o = np.argsort(-s)[:k]
        return cand[o], s[o].astype(np.float32)

    def ram_bytes(self) -> int:
        return (self.m_index.ram_bytes() + self.l_index.ram_bytes()
                + self._ts_off.nbytes + self.order.nbytes)

    def disk_bytes(self) -> int:
        return sum(f.stat().st_size for f in self.path.iterdir())

    def close(self) -> None:
        """Release memory maps (Windows will not delete a mapped file)."""
        for name in ("vec_m", "vec_l", "_peak"):
            arr = getattr(self, name, None)
            mm = getattr(arr, "_mmap", None)
            if mm is not None:
                mm.close()
            setattr(self, name, None)

    def raw(self):
        """Full-precision copies for merges: (ts, M, L, peak)."""
        return (self.ts.copy(), np.asarray(self.vec_m, np.float32), np.asarray(self.vec_l, np.float32),
                np.asarray(self._peak, np.float32))
