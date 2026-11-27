"""IVF + 1-bit RaBitQ in numpy.

Each vector x is assigned to a centroid c. The unit residual o = (x - c)/|x - c| is
rotated by a fixed random orthogonal matrix P and stored as its sign bits. With
xbar = sign(P o)/sqrt(D), RaBitQ's unbiased estimator of <o, q> for a unit query
direction q is <xbar, P q> / <xbar, P o>. Per vector we keep the packed bits
(D/8 bytes) plus two float16 factors: |x - c| and <xbar, P o>.

Distances to the query are estimated as
    |x - q|^2 = |r|^2 + |q - c|^2 - 2 |r| |q - c| <o, (q - c)/|q - c|>
and the scan uses a (D/8, 256) lookup table per query: one gather per code byte.
"""

from __future__ import annotations

import numpy as np

# _SIGNS[v, i] = +1 if bit i of byte v (np.packbits order: MSB first) is set, else -1
_SIGNS = (np.unpackbits(np.arange(256, dtype=np.uint8)[:, None], axis=1).astype(np.float32) * 2 - 1)

try:                                   # optional compiled scan (pip install numba)
    from numba import njit, prange

    @njit(parallel=True, fastmath=True, cache=True)
    def _scan_numba(codes, lut, out):
        n, nb = codes.shape
        for i in prange(n):
            s = np.float32(0.0)
            for j in range(nb):
                s += lut[j, codes[i, j]]
            out[i] = s

    # No fastmath here: the same float32 rounding as the numpy expression in distance_estimate.
    @njit(parallel=True, cache=True)
    def _distance_numba(ip, norm16, ipxo16, lut16, qq, q, out):
        eps = np.float32(1e-6)
        two = np.float32(2.0)
        for i in prange(len(ip)):
            n = lut16[norm16[i]]
            x = lut16[ipxo16[i]]
            if x < eps:
                x = eps
            out[i] = (n * n + qq) - ((two * n) * q) * (ip[i] / x)

    HAVE_NUMBA = True
    _SCAN_THREADS = None
except Exception:                      # pragma: no cover - numpy fallback
    HAVE_NUMBA = False


def scan_ip(codes: np.ndarray, lut: np.ndarray) -> np.ndarray:
    """sum_j lut[j, codes[i, j]] for every row i: <xbar, P q> for all codes."""
    out = np.empty(len(codes), np.float32)
    if len(codes) == 0:
        return out
    if HAVE_NUMBA:
        global _SCAN_THREADS
        if _SCAN_THREADS is None:      # a few threads beat many: the scan is memory-bound
            import os
            import numba
            _SCAN_THREADS = max(1, min(int(os.environ.get("DARIUS_SCAN_THREADS", "4")), numba.config.NUMBA_NUM_THREADS))
            numba.set_num_threads(_SCAN_THREADS)
        _scan_numba(np.ascontiguousarray(codes), np.ascontiguousarray(lut, dtype=np.float32), out)
        return out
    cols = np.arange(codes.shape[1])[None, :]
    for a in range(0, len(codes), 16384):
        out[a:a + 16384] = lut[cols, codes[a:a + 16384]].sum(1)
    return out


_F16 = np.arange(65536, dtype=np.uint16).view(np.float16).astype(np.float32)   # exact fp16 -> fp32


def distance_estimate(ip: np.ndarray, norm: np.ndarray, ipxo: np.ndarray, qn: float) -> np.ndarray:
    """|x - q|^2 estimates from the scan: n^2 + |q|^2 - 2 n |q| ip / max(ipxo, 1e-6), with the
    fp16 factors widened on the fly (v0.7: one pass, no float32 copies of 1M-row arrays)."""
    if HAVE_NUMBA and norm.dtype == np.float16 and ipxo.dtype == np.float16 and len(ip):
        out = np.empty(len(ip), np.float32)
        _distance_numba(np.ascontiguousarray(ip, np.float32), np.ascontiguousarray(norm).view(np.uint16),
                        np.ascontiguousarray(ipxo).view(np.uint16), _F16, np.float32(qn * qn), np.float32(qn), out)
        return out
    n = norm.astype(np.float32)
    est = ip / np.maximum(ipxo.astype(np.float32), 1e-6)
    return n * n + qn * qn - 2 * n * qn * est


def query_lut(qp: np.ndarray, dim: int) -> np.ndarray:
    """(dim/8, 256) table for a rotated unit query direction qp."""
    return (qp.reshape(dim // 8, 8) @ _SIGNS.T / np.sqrt(dim)).astype(np.float32)


def random_rotation(dim: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    q, r = np.linalg.qr(rng.standard_normal((dim, dim)))
    return (q * np.sign(np.diag(r))).astype(np.float32)


def kmeans(x: np.ndarray, k: int, iters: int = 12, seed: int = 0, sample: int = 20_000) -> np.ndarray:
    rng = np.random.default_rng(seed)
    if len(x) > sample:
        x = x[rng.choice(len(x), sample, replace=False)]
    k = max(1, min(k, len(x)))
    cent = x[rng.choice(len(x), k, replace=False)].astype(np.float32).copy()
    for _ in range(iters):
        assign = _nearest(x, cent)
        for j in range(k):
            members = x[assign == j]
            if len(members):
                cent[j] = members.mean(axis=0)
            else:                                   # re-seed empty cluster
                cent[j] = x[rng.integers(len(x))]
    return cent


def _nearest(x: np.ndarray, cent: np.ndarray) -> np.ndarray:
    d = (x * x).sum(1)[:, None] - 2 * x @ cent.T + (cent * cent).sum(1)[None, :]
    return d.argmin(axis=1)


class RaBitQIndex:
    """Immutable IVF-RaBitQ index. Rows are stored grouped by list; `order` maps
    stored row -> caller's original row so callers can reorder their metadata."""

    def __init__(self, dim: int, rotation: np.ndarray):
        self.dim = dim
        self.P = rotation
        self.centroids = np.zeros((1, dim), np.float32)
        self.codes = np.zeros((0, dim // 8), np.uint8)
        self.norm = np.zeros(0, np.float16)       # |x - c|
        self.ipxo = np.zeros(0, np.float16)       # <xbar, P o>
        self.offsets = np.zeros(2, np.int64)      # list j owns rows offsets[j]:offsets[j+1]

    # ------------------------------------------------------------------ build
    @classmethod
    def build(cls, x: np.ndarray, rotation: np.ndarray, nlist: int = 1, seed: int = 0, center: str = "mean"):
        """center="zero" (flat only) quantises x itself, so codes from different
        segments share one query lookup table and can be scanned as one array."""
        x = np.asarray(x, np.float32)
        idx = cls(x.shape[1], rotation)
        if len(x) == 0:
            return idx, np.zeros(0, np.int64)
        if nlist > 1:
            idx.centroids = kmeans(x, nlist, seed=seed)
        elif center == "zero":
            idx.centroids = np.zeros((1, x.shape[1]), np.float32)
        else:
            idx.centroids = x.mean(0, keepdims=True)
        assign = _nearest(x, idx.centroids) if len(idx.centroids) > 1 else np.zeros(len(x), np.int64)
        order = np.argsort(assign, kind="stable")
        counts = np.bincount(assign, minlength=len(idx.centroids))
        idx.offsets = np.r_[0, np.cumsum(counts)].astype(np.int64)
        idx._encode(x[order], assign[order])
        return idx, order

    def _encode(self, x: np.ndarray, assign: np.ndarray) -> None:
        r = x - self.centroids[assign]
        norm = np.linalg.norm(r, axis=1)
        o = r / np.maximum(norm, 1e-12)[:, None]
        po = o @ self.P.T
        bits = po > 0
        self.codes = np.packbits(bits, axis=1)
        self.ipxo = (np.abs(po).sum(1) / np.sqrt(self.dim)).astype(np.float16)
        self.norm = norm.astype(np.float16)

    # ------------------------------------------------------------------ search
    def __len__(self) -> int:
        return len(self.codes)

    def lists_for(self, q: np.ndarray, nprobe: int) -> np.ndarray:
        d = ((self.centroids - q[None]) ** 2).sum(1)
        return np.argsort(d)[: max(1, nprobe)]

    def estimate(self, q: np.ndarray, nprobe: int = 8, row_mask: np.ndarray | None = None):
        """Estimated squared distances for rows in the probed lists.
        Returns (row ids in stored order, estimated d^2)."""
        rows_out, dist_out = [], []
        for j in self.lists_for(q, nprobe):
            s, e = self.offsets[j], self.offsets[j + 1]
            if e <= s:
                continue
            rows = np.arange(s, e)
            if row_mask is not None:
                rows = rows[row_mask[s:e]]
                if len(rows) == 0:
                    continue
            qr = q - self.centroids[j]
            qn = float(np.linalg.norm(qr))
            qp = (self.P @ (qr / max(qn, 1e-12))).astype(np.float32)
            ip = scan_ip(self.codes[rows], query_lut(qp, self.dim))     # <xbar, P q>
            est = ip / np.maximum(self.ipxo[rows].astype(np.float32), 1e-6)
            n = self.norm[rows].astype(np.float32)
            rows_out.append(rows)
            dist_out.append(n * n + qn * qn - 2 * n * qn * est)
        if not rows_out:
            return np.zeros(0, np.int64), np.zeros(0, np.float32)
        return np.concatenate(rows_out), np.concatenate(dist_out)

    def search(self, q: np.ndarray, k: int, nprobe: int = 8, row_mask: np.ndarray | None = None):
        rows, d = self.estimate(q, nprobe, row_mask)
        if len(rows) > k:
            sel = np.argpartition(d, k)[:k]
            rows, d = rows[sel], d[sel]
        o = np.argsort(d)
        return rows[o], d[o]

    # ------------------------------------------------------------------ io
    def ram_bytes(self) -> int:
        return self.codes.nbytes + self.norm.nbytes + self.ipxo.nbytes + self.centroids.nbytes + self.offsets.nbytes

    def to_arrays(self, prefix: str) -> dict[str, np.ndarray]:
        return {f"{prefix}_centroids": self.centroids, f"{prefix}_codes": self.codes,
                f"{prefix}_norm": self.norm, f"{prefix}_ipxo": self.ipxo, f"{prefix}_offsets": self.offsets}

    @classmethod
    def from_arrays(cls, arrays, prefix: str, rotation: np.ndarray):
        idx = cls(rotation.shape[0], rotation)
        idx.centroids = arrays[f"{prefix}_centroids"]
        idx.codes = arrays[f"{prefix}_codes"]
        idx.norm = arrays[f"{prefix}_norm"]
        idx.ipxo = arrays[f"{prefix}_ipxo"]
        idx.offsets = arrays[f"{prefix}_offsets"]
        return idx
