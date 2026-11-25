"""Exploratory diagnostics on RCAEval: why does DTW-kNN rank better than darius?

Single-window cosine / distance on the same z-score windows, varying one thing at a
time. Not used to set any default (that would be tuning on the evaluation data).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..config import WINDOW_STEPS
from .rcaeval import _per_case_max, discover, evaluate, featurize_cases, load_case, run_darius
from .run import log
from ..config import V02_SCORING, EngineConfig


def _feat(w: np.ndarray, kind: str) -> np.ndarray:
    """w: (N, 30, R) z windows -> feature rows."""
    lv = w.reshape(len(w), -1)
    if kind == "levels":
        return lv
    d = np.diff(w, axis=1).reshape(len(w), -1)
    if kind == "levels+deltas":
        return np.concatenate([lv, d], axis=1)
    if kind == "levels+0.3 deltas":
        return np.concatenate([lv, 0.3 * d], axis=1)
    if kind == "levels+smoothed deltas":
        k = 5
        sm = np.apply_along_axis(lambda x: np.convolve(x, np.ones(k) / k, mode="same"), 1, w)
        return np.concatenate([lv, np.diff(sm, axis=1).reshape(len(w), -1)], axis=1)
    raise ValueError(kind)


def run_vec(F, kind: str, metric: str):
    lib = _feat(F.z_lib.astype(np.float64), kind)
    ids = np.asarray(F.lib.incident)
    if metric == "cosine":
        lib = lib / np.maximum(np.linalg.norm(lib, axis=1, keepdims=True), 1e-12)

    def fn(c, which):
        q = F.z_q.get((c.id, which))
        if q is None:
            return None, 0.0
        qf = _feat(q[None].astype(np.float64), kind)[0]
        if metric == "cosine":
            s = lib @ (qf / max(np.linalg.norm(qf), 1e-12))
        else:
            s = -np.linalg.norm(lib - qf[None], axis=1)
        return _per_case_max(s, ids, c.id), 0.0
    return fn


def main(systems: dict[str, Path], out: Path):
    res = {}
    for name, root in systems.items():
        cases = [c for c in (load_case(p) for p in discover(root)) if c is not None and c.service in c.series]
        F = featurize_cases(cases)
        rows = {}
        variants = {
            "darius (projection, levels+deltas, cosine, temporal)": run_darius(F, EngineConfig(**V02_SCORING, w_metrics=1.0), 3),
            "levels+deltas, cosine": run_vec(F, "levels+deltas", "cosine"),
            "levels only, cosine": run_vec(F, "levels", "cosine"),
            "levels+0.3 deltas, cosine": run_vec(F, "levels+0.3 deltas", "cosine"),
            "levels+smoothed deltas, cosine": run_vec(F, "levels+smoothed deltas", "cosine"),
            "levels only, euclidean (= DTW with band 0)": run_vec(F, "levels", "euclidean"),
        }
        for v, fn in variants.items():
            r = evaluate(F, fn, 0.0)
            rows[v] = {k: r[k] for k in ("recall@1", "recall@5", "cross_service_recall@1", "open_set_auroc")}
            log(f"[{name}] {v}: R@1={r['recall@1']:.3f} xsvc={r['cross_service_recall@1']:.3f} AUROC={r['open_set_auroc']:.3f}")
        res[name] = rows
    out.mkdir(parents=True, exist_ok=True)
    (out / "rcaeval_explore.json").write_text(json.dumps(res, indent=1))
    from .report import _f, _table
    lines = ["# Exploratory: what separates darius from DTW-kNN on RCAEval", "",
             "Single-window scores on identical z-score windows, changing one thing at a time. These results "
             "were **not** used to change defaults; they point at what to test next on the synthetic dev split.", ""]
    for name, rows in res.items():
        lines += [f"## {name}", "", _table(["Variant", "R@1", "R@5", "Cross-svc R@1", "Open-set AUROC"],
                                           [[v, _f(r["recall@1"]), _f(r["recall@5"]), _f(r["cross_service_recall@1"]),
                                             _f(r["open_set_auroc"])] for v, r in rows.items()]), ""]
    (out / "rcaeval_explore.md").write_text("\n".join(lines) + "\n")
    return res
