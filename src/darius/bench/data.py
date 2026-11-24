"""Batch featurization of a simulated dataset into history windows."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from ..config import STEP_S, STRIDE_STEPS, WINDOW_STEPS
from ..featurize import (LogTemplater, hash_matrix, idf_from_df, log_vectors, metric_vectors,
                         robust_z_batch, window_counts)
from ..sim import Dataset


@dataclass
class Prepared:
    ds: Dataset
    end_idx: np.ndarray                          # window end steps (shared by all services)
    ts: dict[str, np.ndarray]
    M: dict[str, np.ndarray]
    L: dict[str, np.ndarray]
    M_norm: dict[str, np.ndarray]                # pre-normalisation norms (soft-floor ablation)
    L_norm: dict[str, np.ndarray]
    peak: dict[str, np.ndarray]
    z: dict[str, np.ndarray]
    step_counts: dict[str, np.ndarray]           # (T, C) per-step template counts
    templates: dict[int, str]
    timings: dict = field(default_factory=dict)

    def row_of(self, ts: int) -> int:
        """Stored window at or before ts."""
        step = (ts - self.ds.ts0) // STEP_S
        step -= (step - (WINDOW_STEPS - 1)) % STRIDE_STEPS
        return int((step - (WINDOW_STEPS - 1)) // STRIDE_STEPS)

    @property
    def n_windows(self) -> int:
        return sum(len(v) for v in self.ts.values())


def prepare(ds: Dataset) -> Prepared:
    T = ds.steps
    end_idx = np.arange(WINDOW_STEPS - 1, T, STRIDE_STEPS)
    timings = {}

    t0 = time.perf_counter()
    z = {svc: robust_z_batch(ds.ts0, ds.metrics[svc]) for svc in ds.services}
    timings["baseline_z_s"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    M, peak, M_norm = {}, {}, {}
    for svc in ds.services:
        M[svc], peak[svc], M_norm[svc] = metric_vectors(z[svc], end_idx, return_norm=True)
    timings["metric_vectors_s"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    templater = LogTemplater()
    ids = {}
    n_lines = 0
    for svc in ds.services:
        steps = np.fromiter((s for s, _ in ds.logs[svc]), dtype=np.int64, count=len(ds.logs[svc]))
        cids = np.fromiter((templater.template_id(line) for _, line in ds.logs[svc]), dtype=np.int64,
                           count=len(ds.logs[svc]))
        ids[svc] = (steps, cids)
        n_lines += len(steps)
    timings["drain3_s"] = time.perf_counter() - t0
    timings["log_lines"] = n_lines
    n_templates = len(templater.miner.drain.clusters)
    templates = {c.cluster_id: c.get_template() for c in templater.miner.drain.clusters}

    t0 = time.perf_counter()
    step_counts, wcounts = {}, {}
    df = np.zeros(n_templates + 1)
    for svc in ds.services:
        steps, cids = ids[svc]
        sc = np.zeros((T, n_templates + 1), np.float32)
        np.add.at(sc, (steps, cids), 1)
        step_counts[svc] = sc
        wcounts[svc] = window_counts(sc, end_idx)
        df += (wcounts[svc] > 0).sum(0)
    idf = idf_from_df(df, len(end_idx) * len(ds.services))
    hmat = hash_matrix(n_templates)
    L, L_norm = {}, {}
    for svc in ds.services:
        L[svc], L_norm[svc] = log_vectors(wcounts[svc], idf, hmat, return_norm=True)
    timings["log_vectors_s"] = time.perf_counter() - t0

    ts = {svc: ds.ts0 + end_idx * STEP_S for svc in ds.services}
    return Prepared(ds, end_idx, ts, M, L, M_norm, L_norm, peak, z, step_counts, templates, timings)
