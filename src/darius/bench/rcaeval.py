"""Benchmark on RCAEval (real microservice fault-injection recordings).

Dataset: https://zenodo.org/records/14590730 (Pham et al., "RCAEval", WWW'25 companion).
Expected layout after unzipping, e.g. RE1-OB/<service>_<fault>/<rep>/{data.csv, inject_time.txt};
RE2 cases may also carry logs.csv.

Protocol (leave one case out):
  incident   each fault case = one labelled incident: windows of the root-cause service
             ending after injection (faults persist to the end of the recording)
  query      the root-cause service's windows at injection + 4 min (t, t-30 s, t-60 s)
  relevant   another case with the same fault type
  cross-svc  same, but cases on the query's own service are removed from the ranking
             (the "hostnames shifted" question)
  look-alike each case's root-cause service, window ending 1 min before injection
  background pre-injection windows of every service in every case (unlabelled history)
  baseline   z-scores use the case's own pre-injection period (recordings are 70 min,
             too short for the seasonal baseline)
  thresholds each system's p10 repeat score, applied to the *other* system
"""

from __future__ import annotations

import json
import time
import warnings
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from ..config import LOG_DIM, N_ROLES, ROLES, STEP_S, STRIDE_STEPS, V02_SCORING, WINDOW_STEPS, Z_CLIP, EngineConfig
from ..featurize import (LogTemplater, _scale, hash_matrix, idf_from_df, log_vectors, metric_vectors,
                         window_counts)
from ..query import QueryWindow, contrast, score_library, search_windows
from ..segments import ExactSegment
from .run import auroc, log

R = {r: i for i, r in enumerate(ROLES)}
# column suffix -> (role, cumulative counter?). RE1-OB/TT ship derived columns; RE1-SS/RE2 ship
# raw cAdvisor/Istio names whose *-total columns are counters and become per-second rates.
SUFFIX_ROLE = {"cpu": ("cpu", False), "mem": ("mem", False), "load": ("rps", False),
               "latency": ("p95", False), "latency-50": ("p50", False), "latency-90": ("p95", False),
               "latency-95": ("p95", False), "latency-99": ("p99", False), "error": ("error_rate", False),
               "container-cpu-usage-seconds-total": ("cpu", True),
               "container-memory-working-set-bytes": ("mem", False),
               "istio-request-total": ("rps", True),
               "istio-latency-50": ("p50", False), "istio-latency-95": ("p95", False),
               "istio-latency-99": ("p99", False),
               "container-fs-writes-bytes-total": ("saturation", True)}
NOT_SERVICES = {"time", "main", "PassthroughCluster", "frontend-external", "istio", "unknown"}
ALERT_DELAY_S = 240
LOG_MAX_CHARS = 200            # templates come from the start of a message; JSON payloads after it explode Drain3
LOG_MAX_PER_STEP = 20          # lines per service per 10 s step (TF-IDF uses log1p counts, so a cap changes little)
LOOKALIKE_OFFSET_S = -60        # the last window that ends before injection


@dataclass
class Case:
    system: str
    service: str
    fault: str
    rep: str
    t0: int
    inject: int
    steps: int
    series: dict = field(default_factory=dict)          # service -> (T, R) raw, NaN = missing
    logs: dict = field(default_factory=dict)            # service -> [(step, line)]

    @property
    def id(self):
        return f"{self.system}/{self.service}_{self.fault}/{self.rep}"

    @property
    def end(self):
        return self.t0 + self.steps * STEP_S


def discover(root: Path) -> list[Path]:
    return sorted(p.parent for p in Path(root).rglob("inject_time.txt"))


def _read_csv(path: Path):
    with open(path, encoding="utf-8", errors="replace") as f:
        header = f.readline().strip().split(",")
    data = np.genfromtxt(path, delimiter=",", skip_header=1, invalid_raise=False)
    return header, np.atleast_2d(data)


def load_case(path: Path) -> Case | None:
    path = Path(path)
    svc_fault, rep = path.parent.name, path.name
    service, fault = svc_fault.rsplit("_", 1)
    system = next((p.name for p in path.parents if p.name.startswith("RE")), "RCAEval")
    metrics_file = next((path / n for n in ("data.csv", "metrics.csv", "simple_metrics.csv") if (path / n).exists()), None)
    if metrics_file is None:
        return None
    header, d = _read_csv(metrics_file)
    if "time" not in header or d.size == 0:
        return None
    t = d[:, header.index("time")]
    ok = np.isfinite(t)
    d, t = d[ok], t[ok]
    if t.max() > 1e12:                                    # milliseconds
        t = t / 1000.0
    t0 = int(t.min() // STEP_S * STEP_S)
    step = ((t - t0) // STEP_S).astype(int)
    T = int(step.max()) + 1
    inject = int(float((path / "inject_time.txt").read_text().strip()))
    case = Case(system, service, fault, rep, t0, inject, T)
    sums: dict[str, np.ndarray] = {}
    cnts: dict[str, np.ndarray] = {}
    for j, col in enumerate(header):
        if col == "time" or "_" not in col:
            continue
        svc, suffix = col.rsplit("_", 1)
        spec = SUFFIX_ROLE.get(suffix)
        if spec is None or svc in NOT_SERVICES:
            continue
        role, counter = spec
        x = d[:, j]
        if counter:                                   # cumulative -> per-second rate, resets dropped
            rate = np.full_like(x, np.nan)
            dt_ = np.diff(t)
            dx = np.diff(x)
            ok_r = (dt_ > 0) & (dx >= 0)
            rate[1:][ok_r] = dx[ok_r] / dt_[ok_r]
            x = rate
        good = np.isfinite(x)
        if not good.any():
            continue
        if svc not in sums:
            sums[svc] = np.zeros((T, N_ROLES)); cnts[svc] = np.zeros((T, N_ROLES))
        sums[svc][:, R[role]] += np.bincount(step[good], weights=x[good], minlength=T)
        cnts[svc][:, R[role]] += np.bincount(step[good], minlength=T)
    for svc in sums:
        with np.errstate(invalid="ignore", divide="ignore"):
            case.series[svc] = np.where(cnts[svc] > 0, sums[svc] / np.maximum(cnts[svc], 1), np.nan)
    logs_file = path / "logs.csv"
    if logs_file.exists():
        case.logs = _read_logs(logs_file, t0, T)
    return case


def _read_logs(path: Path, t0: int, T: int) -> dict:
    import csv
    out = defaultdict(list)
    seen: dict = {}
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        rd = csv.reader(f)
        header = next(rd)
        low = [h.lower() for h in header]
        ti = next((low.index(h) for h in ("timestamp", "ts", "time") if h in low), None)   # RE2 "time" is HH:MM
        si = next((i for i, h in enumerate(low) if h in ("container_name", "service", "container", "pod_name")), None)
        mi = next((i for i, h in enumerate(low) if h in ("message", "log", "msg", "body")), None)
        if ti is None or si is None or mi is None:
            return {}
        for row in rd:
            if len(row) <= max(ti, si, mi):
                continue
            try:
                ts = float(row[ti])
            except ValueError:
                continue
            if ts > 1e15:
                ts /= 1e9
            elif ts > 1e12:
                ts /= 1e3
            st = int((ts - t0) // STEP_S)
            if 0 <= st < T:
                key = (row[si], st)
                seen[key] = seen.get(key, 0) + 1
                if seen[key] <= LOG_MAX_PER_STEP:
                    out[row[si]].append((st, row[mi][:LOG_MAX_CHARS]))
    return dict(out)


# ---------------------------------------------------------------------------- featurize

def case_z(case: Case, svc: str) -> np.ndarray:
    x = case.series[svc]
    ts = case.t0 + np.arange(case.steps) * STEP_S
    pre = (ts < case.inject - 60)
    filled = np.where(np.isnan(x), np.nan, x)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)        # all-NaN roles stay missing
        med = np.nanmedian(filled[pre], axis=0)
        mad = np.nanmedian(np.abs(filled[pre] - med), axis=0)
    med = np.where(np.isnan(med), 0, med); mad = np.where(np.isnan(mad), 0, mad)
    z = (np.where(np.isnan(x), med, x) - med) / _scale(med, mad)
    z[:, np.all(np.isnan(x), axis=0)] = 0
    return np.clip(z, -Z_CLIP, Z_CLIP).astype(np.float32)


@dataclass
class Featurized:
    cases: list[Case]
    lib: ExactSegment                     # root-cause service, post-injection
    bg: ExactSegment                      # every service, pre-injection
    query: dict                           # case id -> {"alert": [QueryWindow x3], "normal": [...]}
    raw_lib: np.ndarray                   # (N, 30, R) raw windows (MASS)
    z_lib: np.ndarray                     # (N, 30, R) z windows (DTW)
    raw_q: dict
    z_q: dict
    has_logs: bool
    step_cids: dict | None = None         # (case id, service) -> [(step, template id)], reusable


def featurize_cases(cases: list[Case], step_cids: dict | None = None) -> Featurized:
    """step_cids: template ids from an earlier call on the same cases (log vectors do
    not depend on metric settings, so a second featurization can skip Drain3)."""
    end_idx_of = {}
    per = {}                              # (case id, svc) -> (ts, M, L, peak, z, raw)
    reuse = step_cids is not None
    templater = LogTemplater() if (any(c.logs for c in cases) and not reuse) else None
    step_cids = dict(step_cids or {})
    n_templates = max((cid for v in step_cids.values() for _, cid in v), default=0)
    for c in cases:
        end_idx = np.arange(WINDOW_STEPS - 1, c.steps, STRIDE_STEPS)
        end_idx_of[c.id] = end_idx
        for svc in c.series:
            z = case_z(c, svc)
            M, peak = metric_vectors(z, end_idx)
            per[(c.id, svc)] = [c.t0 + end_idx * STEP_S, M, None, peak, z, c.series[svc]]
            if templater is not None:
                lines = c.logs.get(svc) or next((v for k, v in c.logs.items() if svc in k), [])
                step_cids[(c.id, svc)] = [(st, templater.template_id(line)) for st, line in lines]
    has_logs = bool(step_cids)
    if has_logs:
        n_t = len(templater.miner.drain.clusters) if templater is not None else n_templates
        case_by_id = {c.id: c for c in cases}
        counts = {}
        df = np.zeros(n_t + 1); nwin = 0
        for key, pairs in step_cids.items():
            c = case_by_id[key[0]]
            sc = np.zeros((c.steps, n_t + 1), np.float32)
            for st, cid in pairs:
                sc[st, cid] += 1
            wc = window_counts(sc, end_idx_of[key[0]])
            counts[key] = wc
            df += (wc > 0).sum(0); nwin += len(wc)
        idf = idf_from_df(df, nwin); hm = hash_matrix(n_t)
        for key in per:
            per[key][2] = log_vectors(counts[key], idf, hm) if key in counts else \
                np.zeros((len(per[key][0]), LOG_DIM), np.float32)
    else:
        for key in per:
            per[key][2] = np.zeros((len(per[key][0]), LOG_DIM), np.float32)

    lib_parts, bg_parts, raw_lib, z_lib, queries, raw_q, z_q, z_bg = [], [], [], [], {}, {}, {}, []
    for c in cases:
        end_idx = end_idx_of[c.id]
        for svc, (ts, M, L, peak, z, raw) in ((s, per[(c.id, s)]) for s in c.series):
            pre = ts < c.inject - 60
            zv = sliding_window_view(z, (WINDOW_STEPS, N_ROLES))[:, 0]
            bg_parts.append((ts[pre], M[pre], L[pre], peak[pre], np.full(pre.sum(), svc, dtype=object)))
            z_bg.append(zv[end_idx[pre] - (WINDOW_STEPS - 1)])
            if svc != c.service:
                continue
            post = ts >= c.inject + 60
            lib_parts.append((ts[post], M[post], L[post], peak[post], np.full(post.sum(), svc, dtype=object),
                              np.full(post.sum(), c.id, dtype=object)))
            rv = sliding_window_view(np.nan_to_num(raw), (WINDOW_STEPS, N_ROLES))[:, 0]
            raw_lib.append(rv[end_idx[post] - (WINDOW_STEPS - 1)]); z_lib.append(zv[end_idx[post] - (WINDOW_STEPS - 1)])
            q = {}
            for kind, at in (("alert", c.inject + ALERT_DELAY_S), ("normal", c.inject + LOOKALIKE_OFFSET_S)):
                row = int(np.searchsorted(ts, at, "right") - 1)
                if row < 2:
                    continue
                q[kind] = [QueryWindow(int(ts[row - i]), M[row - i], L[row - i]) for i in range(3)]
                raw_q[(c.id, kind)] = rv[end_idx[row] - (WINDOW_STEPS - 1)]
                z_q[(c.id, kind)] = zv[end_idx[row] - (WINDOW_STEPS - 1)]
            queries[c.id] = q
    cat = lambda parts, i: np.concatenate([p[i] for p in parts])        # noqa: E731
    lib = ExactSegment(cat(lib_parts, 0), cat(lib_parts, 1), cat(lib_parts, 2), cat(lib_parts, 3),
                       services=cat(lib_parts, 4), incident=cat(lib_parts, 5))
    order = np.lexsort((cat(lib_parts, 0), cat(lib_parts, 4).astype(str)))
    raw_lib = np.concatenate(raw_lib)[order]; z_lib = np.concatenate(z_lib)[order]
    bg = ExactSegment(cat(bg_parts, 0), cat(bg_parts, 1), cat(bg_parts, 2), cat(bg_parts, 3), services=cat(bg_parts, 4))
    border = np.lexsort((cat(bg_parts, 0), cat(bg_parts, 4).astype(str)))
    F = Featurized(cases, lib, bg, queries, raw_lib, z_lib, raw_q, z_q, has_logs, step_cids)
    F.z_bg = np.concatenate(z_bg)[border].astype(np.float32)       # aligned with bg rows
    return F


# ---------------------------------------------------------------------------- methods

def _per_case_max(scores, ids, skip):
    out = {}
    order = np.argsort(-scores)
    for j in order:
        k = ids[j]
        if k != skip and k not in out:
            out[k] = float(scores[j])
    return out


def run_darius(F: Featurized, cfg: EngineConfig, n_windows: int):
    def fn(c: Case, kind: str):
        wins = F.query[c.id].get(kind)
        if wins is None:
            return None, 0.0
        wins = wins[:n_windows]
        ex = (c.service, c.t0, c.end)
        inc = {k: v[0] for k, v in score_library(F.lib, wins, cfg, None, ex).items() if k != c.id}
        hits = search_windows([F.bg], wins, cfg, None, (c.service, c.t0, c.end))
        bg = float(max(0.0, hits.score.max())) if len(hits.score) else 0.0
        return inc, bg
    return fn


def run_mass(F: Featurized):
    lib = F.raw_lib.astype(np.float64)
    mu = lib.mean(1, keepdims=True); sd = lib.std(1, keepdims=True)
    zl = np.where(sd > 1e-12, (lib - mu) / np.maximum(sd, 1e-12), 0)
    valid_l = sd[:, 0, :] > 1e-12
    ids = np.asarray(F.lib.incident)

    def fn(c: Case, kind: str):
        q = F.raw_q.get((c.id, kind))
        if q is None:
            return None, 0.0
        qs = q.std(0)
        ok = qs > 1e-12
        zq = np.where(ok, (q - q.mean(0)) / np.where(ok, qs, 1), 0)
        corr = np.einsum("ntr,tr->nr", zl, zq) / WINDOW_STEPS
        both = valid_l & ok[None, :]
        s = np.where(both, corr, 0).sum(1) / np.maximum(both.sum(1), 1)
        return _per_case_max(s, ids, c.id), 0.0
    return fn


def run_dtw(F: Featurized, band: int = 3):
    lib = F.z_lib.astype(np.float32)
    ids = np.asarray(F.lib.incident)

    def fn(c: Case, kind: str):
        q = F.z_q.get((c.id, kind))
        if q is None:
            return None, 0.0
        n = WINDOW_STEPS
        D = np.full((len(lib), n + 1, n + 1), np.inf, np.float32); D[:, 0, 0] = 0
        for i in range(1, n + 1):
            for j in range(max(1, i - band), min(n, i + band) + 1):
                cost = ((lib[:, j - 1] - q[i - 1]) ** 2).sum(1)
                D[:, i, j] = cost + np.minimum(np.minimum(D[:, i - 1, j], D[:, i, j - 1]), D[:, i - 1, j - 1])
        return _per_case_max(-np.sqrt(D[:, n, n]), ids, c.id), 0.0
    return fn


# ---------------------------------------------------------------------------- scoring

def evaluate(F: Featurized, fn, penalty: float = 0.0, tau: float | None = None, mode: str = "subtract") -> dict:
    fault_of = {c.id: c.fault for c in F.cases}
    svc_of = {c.id: c.service for c in F.cases}
    faults = sorted({c.fault for c in F.cases})
    rec1, rec5, mrr, x1, x5, known_best, normal_best, lat = [], [], [], [], [], [], [], []
    per_case = {}
    for c in F.cases:
        a = time.perf_counter()
        inc, bg = fn(c, "alert")
        lat.append(time.perf_counter() - a)
        nrm, bgn = fn(c, "normal")
        if inc is None:
            continue
        adj = {k: contrast(v, bg, penalty, mode) for k, v in inc.items()}
        per_case[c.id] = (adj, {k: contrast(v, bgn, penalty, mode) for k, v in (nrm or {}).items()})
        r = sorted(adj.items(), key=lambda kv: -kv[1])
        rel = [fault_of[k] == c.fault for k, _ in r]
        first = next((i for i, v in enumerate(rel) if v), None)
        rec1.append(first == 0); rec5.append(first is not None and first < 5)
        mrr.append(0 if first is None else 1 / (first + 1))
        rx = [k for k, _ in r if svc_of[k] != c.service]
        fx = next((i for i, k in enumerate(rx) if fault_of[k] == c.fault), None)
        x1.append(fx == 0); x5.append(fx is not None and fx < 5)
        known_best.append(r[0][1] if r else -1e9)
        if nrm is not None:
            rn = sorted(per_case[c.id][1].values(), reverse=True)
            normal_best.append(rn[0] if rn else -1e9)
    known_s, novel_s = [], []
    for held in faults:                                   # open set: one fault type held out
        for c in F.cases:
            if c.id not in per_case:
                continue
            adj = per_case[c.id][0]
            best = max((v for k, v in adj.items() if fault_of[k] != held), default=-1e9)
            (novel_s if c.fault == held else known_s).append(best)
    tau_own = float(np.percentile(known_best, 10)) if known_best else float("nan")
    t = tau if tau is not None else tau_own
    return {
        "cases": len(rec1), "recall@1": float(np.mean(rec1)), "recall@5": float(np.mean(rec5)),
        "mrr": float(np.mean(mrr)), "cross_service_recall@1": float(np.mean(x1)),
        "cross_service_recall@5": float(np.mean(x5)), "open_set_auroc": auroc(known_s, novel_s),
        "tau_own_p10": tau_own, "tau": t,
        "repeat_pass@tau": float(np.mean(np.array(known_best) >= t)),
        "lookalike_pass@tau": float(np.mean(np.array(normal_best) >= t)) if normal_best else float("nan"),
        "lookalike_pass@own_tau": float(np.mean(np.array(normal_best) >= tau_own)) if normal_best else float("nan"),
        "lookalike_queries": len(normal_best),
        "novel_pass@tau": float(np.mean(np.array(novel_s) >= t)) if novel_s else float("nan"),
        "query_ms_p50": float(np.percentile(lat, 50) * 1000),
    }


def methods_for(F: Featurized, penalty: float, w_metrics: float, F_v01: Featurized | None = None) -> dict:
    cfg = EngineConfig(**V02_SCORING, w_metrics=w_metrics)
    m = {
        "darius": (run_darius(F, cfg, 3), penalty),
        "darius, no background contrast": (run_darius(F, cfg, 3), 0.0),
        "darius, single window": (run_darius(F, cfg, 1), penalty),
    }
    if F.has_logs:
        m["darius, metrics only"] = (run_darius(F, EngineConfig(**V02_SCORING, w_metrics=1.0), 3), penalty)
        m["darius, logs only"] = (run_darius(F, EngineConfig(**V02_SCORING, w_metrics=0.0), 3), penalty)
    if F_v01 is not None:
        m["darius, delta weight 1.0 (v0.1 features)"] = (run_darius(F_v01, cfg, 3), penalty)
    m["MASS (matrix profile)"] = (run_mass(F), 0.0)
    m["DTW-kNN"] = (run_dtw(F), 0.0)
    return m


def run(systems: dict[str, Path], out: Path, penalty: float, w_metrics: float, mode: str = "subtract",
        v03_params: dict | None = None) -> dict:
    """systems: name -> directory. Thresholds transfer pairwise (each system's tau comes
    from the next system in the list)."""
    feats, F_v01 = {}, {}
    for name, root in systems.items():
        t0 = time.perf_counter()
        cases = [c for c in (load_case(p) for p in discover(root)) if c is not None and c.service in c.series]
        F = featurize_cases(cases)
        from .. import config as _config
        keep, _config.DELTA_WEIGHT = _config.DELTA_WEIGHT, 1.0
        try:
            F_v01[name] = featurize_cases(cases, F.step_cids if F.has_logs else None)
        finally:
            _config.DELTA_WEIGHT = keep
        log(f"[{name}] {len(cases)} cases, {len(F.lib)} incident windows, {len(F.bg)} background windows, "
            f"logs={F.has_logs} ({time.perf_counter() - t0:.0f}s)")
        feats[name] = F
    own = {name: {} for name in feats}
    for name, F in feats.items():
        for mname, (fn, pen) in methods_for(F, penalty, w_metrics, F_v01[name]).items():
            own[name][mname] = evaluate(F, fn, pen, mode=mode)
    names = list(feats)
    results = {"penalty": penalty, "w_metrics": w_metrics, "mode": mode, "systems": {}}
    for i, name in enumerate(names):
        donor = names[(i + 1) % len(names)] if len(names) > 1 else name
        F = feats[name]
        res = {}
        for mname, (fn, pen) in methods_for(F, penalty, w_metrics, F_v01[name]).items():
            tau = own[donor].get(mname, {}).get("tau_own_p10")
            r = evaluate(F, fn, pen, tau=tau, mode=mode)
            r["tau_from"] = donor
            res[mname] = r
            log(f"[{name}] {mname}: R@1={r['recall@1']:.3f} R@5={r['recall@5']:.3f} xsvc R@1={r['cross_service_recall@1']:.3f} "
                f"AUROC={r['open_set_auroc']:.3f} pass={r['repeat_pass@tau']:.2f} lookalike={r['lookalike_pass@tau']:.2f}")
        results["systems"][name] = {"cases": len(F.cases), "has_logs": F.has_logs, "tau_from": donor,
                                    "faults": sorted({c.fault for c in F.cases}),
                                    "services": sorted({c.service for c in F.cases}), "methods": res}
    if v03_params:
        from .rcaeval_v3 import run_systems, variants_from
        log("v0.3 variants")
        v3 = run_systems(feats, variants_from(v03_params), w_metrics)
        for name, res in v3.items():
            results["systems"][name]["v03"] = res
            for v, r in res.items():
                log(f"[{name}] v0.3 {v}: R@1={r['recall@1']:.3f} R@5={r['recall@5']:.3f} xsvc={r['cross_service_recall@1']:.3f} "
                    f"AUROC={r['open_set_auroc']:.3f} look(own)={r['lookalike_pass@own_tau']:.2f} p99={r['query_ms_p99']:.0f}ms")
    out.mkdir(parents=True, exist_ok=True)
    (out / "rcaeval.json").write_text(json.dumps(results, indent=1, default=float))
    write_report(results, out / "rcaeval.md")
    log(f"wrote {out / 'rcaeval.md'}")
    return results


def write_report(R: dict, path: Path):
    from .report import _f, _table
    lines = ["# darius on RCAEval (real fault-injection recordings)", "",
             "Leave-one-case-out retrieval: each fault case is a labelled incident on its root-cause service; "
             "the query is that service 4 minutes after injection; a hit is relevant when the fault type matches. "
             "**Cross-service** removes cases on the query's own service from the ranking. Look-alikes are the same "
             "service's last window ending 1 minute before injection (normal traffic). Thresholds come from the "
             "other system (`tau from`).",
             "", f"Settings carried over from the synthetic dev split: `background_mode = {R.get('mode', 'subtract')}`, "
             f"`background_penalty = {R['penalty']}`, `w_metrics = {R['w_metrics']}`. Nothing was tuned on RCAEval.", ""]
    for name, S in R["systems"].items():
        lines += [f"## {name}", "",
                  f"{S['cases']} cases; faults: {', '.join(S['faults'])}; root-cause services: {', '.join(S['services'])}; "
                  f"logs: {'yes' if S['has_logs'] else 'no (metrics only)'}; tau from {S['tau_from']}.", ""]
        rows = [[n, _f(m["recall@1"]), _f(m["recall@5"]), _f(m["mrr"]), _f(m["cross_service_recall@1"]),
                 _f(m["cross_service_recall@5"]), _f(m["open_set_auroc"]), _f(m.get("lookalike_pass@own_tau"), 2),
                 _f(m["repeat_pass@tau"], 2), _f(m["lookalike_pass@tau"], 2), _f(m["query_ms_p50"], 1)]
                for n, m in S["methods"].items()]
        lines.append(_table(["Method", "R@1", "R@5", "MRR", "Cross-svc R@1", "Cross-svc R@5", "Open-set AUROC",
                             "Look-alikes pass (own tau)", "Repeats pass (transferred tau)",
                             "Look-alikes pass (transferred tau)", "p50 ms"], rows))
        if S.get("v03"):
            lines += ["", f"### {name}: v0.3 variants (parameters from the synthetic dev split)", ""]
            rows = [[n, _f(m["recall@1"]), _f(m["recall@5"]), _f(m["mrr"]), _f(m["cross_service_recall@1"]),
                     _f(m["open_set_auroc"]), _f(m["lookalike_pass@own_tau"], 2), _f(m["novel_pass@own_tau"], 2),
                     _f(m["repeat_pass@tau"], 2), _f(m["lookalike_pass@tau"], 2), _f(m["query_ms_p50"], 1),
                     _f(m["query_ms_p99"], 1), _f(m["library_bytes_per_window"], 0)] for n, m in S["v03"].items()]
            lines.append(_table(["Variant", "R@1", "R@5", "MRR", "Cross-svc R@1", "Open-set AUROC",
                                 "Look-alikes pass (own tau)", "New faults pass (own tau)",
                                 "Repeats pass (transferred tau)", "Look-alikes pass (transferred tau)",
                                 "p50 ms", "p99 ms", "Library B/window"], rows))
        lines += ["", "Own tau = this system's p10 repeat score (90% of repeats pass by construction). Transferred "
                  "tau = the other system's; it shows whether one threshold works across deployments.",
                  "Look-alike queries need 6 minutes of pre-injection data (three 5-minute windows 30 s apart); "
                  "RE1-SS recordings start about 6 minutes before injection, so it has none."]
        lines.append("")
    Path(path).write_text("\n".join(lines) + "\n")
