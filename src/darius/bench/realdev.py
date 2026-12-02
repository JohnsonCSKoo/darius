"""v0.4: tune on a real system, score on held-out real systems and the synthetic test fleet.

  dev    RE1-OB (Online Boutique, 125 cases). Every v0.4 parameter is chosen here.
  test   RE1-SS and RE2-SS (Sock Shop, a different application) and the synthetic
         test fleet (seed 42). Nothing is tuned on them.

Thresholds are calibrated per deployment (v0.2 finding): RCAEval rows use each
system's own p10 repeat score; synthetic rows use the synthetic dev fleet's p10 for
the same parameters. Thresholds transferred from RE1-OB are reported for reference.

Tuning, in order:
  1. reranker kind, K, alpha, c        -> dev MRR (ties: R@1, then more weight on darius)
  2. penalty, beta, gamma, ratio_max   -> dev objective = open-set AUROC + (1 - look-alike
                                          pass) + MRR, among settings that keep dev
                                          repeat-pass >= 0.88
  3. the product's self-calibrated threshold must still pass >= 85% of repeats on the
     synthetic *dev* fleet (seed 7). RE1-OB has almost no anomalous unlabelled windows,
     so it cannot test the product's threshold mechanism. Added after the first v0.4
     run showed the unconstrained pick passing 46% of synthetic test repeats.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import math
import tempfile
import time
from dataclasses import asdict, replace
from pathlib import Path

from ..config import EngineConfig
from ..rerank import HybridParams
from .rcaeval import discover, featurize_cases, load_case
from .rcaeval_v3 import Pre, evaluate, latency
from .run import log
from .scratch import remove_scratch

K_GRID = (5, 10, 20)
ALPHA_GRID = (0.0, 0.25, 0.5, 0.75, 1.0)
C_GRID = (1.0, 5.0, 20.0)
PENALTY_GRID = (0.0, 0.5, 1.0)
BETA_GRID = (0.0, 0.1, 0.25, 0.5)
GAMMA_GRID = (0.0, 0.25, 0.5, 1.0, 2.0, 4.0)
RATIO_GRID = (math.inf, 2.0, 1.5, 1.25)
MIN_DEV_PASS = 0.88
MIN_SELFCAL_PASS = 0.85
W_METRICS = 0.5


def objective(m: dict) -> float:
    look = m["lookalike_pass@own_tau"]
    look = 0.0 if look != look else look          # nan (no look-alike queries) counts as 0
    return m["open_set_auroc"] + (1.0 - look) + m["mrr"]


def _load(name: str, root: Path):
    t0 = time.perf_counter()
    cases = [c for c in (load_case(p) for p in discover(root)) if c is not None and c.service in c.series]
    F = featurize_cases(cases)
    log(f"[{name}] {len(cases)} cases featurized ({time.perf_counter() - t0:.0f}s)")
    return F


def tune(D: Pre, selfcal=None) -> dict:
    """selfcal: (S_dev, D_dev, SelfCal) on the synthetic dev fleet, or None."""
    rows1 = []
    for kind, k, a, c in itertools.product(("dtw", "euclid"), K_GRID, ALPHA_GRID, C_GRID):
        m = evaluate(D, HybridParams(penalty=1.0, rerank=kind, k=k, alpha=a, c=c), 0.0)
        rows1.append({"kind": kind, "k": k, "alpha": a, "c": c, "mrr": m["mrr"], "recall@1": m["recall@1"],
                      "cross_service_recall@1": m["cross_service_recall@1"]})
    rows1.sort(key=lambda r: (-r["mrr"], -r["recall@1"], -r["alpha"], r["k"], r["kind"] != "dtw"))
    best = rows1[0]
    log(f"  [dev] rerank: {best}")
    base = HybridParams(rerank=best["kind"], k=best["k"], alpha=best["alpha"], c=best["c"])
    rows2 = []
    for pen, beta, g, r in itertools.product(PENALTY_GRID, BETA_GRID, GAMMA_GRID, RATIO_GRID):
        p = replace(base, penalty=pen, novelty_gamma=g, ratio_max=r)
        m = evaluate(D, p, beta)
        rows2.append({"penalty": pen, "beta": beta, "gamma": g, "ratio_max": r, "objective": objective(m),
                      "open_set_auroc": m["open_set_auroc"], "mrr": m["mrr"], "recall@1": m["recall@1"],
                      "lookalike_pass@own_tau": m["lookalike_pass@own_tau"], "repeat_pass@tau": m["repeat_pass@tau"],
                      "novel_pass@own_tau": m["novel_pass@own_tau"]})
    ok = [r for r in rows2 if r["repeat_pass@tau"] >= MIN_DEV_PASS]
    ok.sort(key=lambda r: (-round(r["objective"], 4), r["gamma"], r["beta"], -r["ratio_max"], r["penalty"]))
    unconstrained = ok[0]
    as_params = lambda r: replace(base, penalty=r["penalty"], novelty_gamma=r["gamma"], ratio_max=r["ratio_max"])  # noqa: E731
    pick, checks = unconstrained, []
    if selfcal is not None:
        S_dev, D_dev, SC = selfcal
        pick = None
        for r in ok:
            sc = SC.evaluate(S_dev, D_dev, as_params(r), r["beta"])
            checks.append({**r, **sc})
            if sc["repeat_pass@tau_self"] >= MIN_SELFCAL_PASS:
                pick = r
                break
        if pick is None:
            raise RuntimeError("no RE1-OB setting keeps synthetic-dev self-calibrated repeat-pass >= "
                               f"{MIN_SELFCAL_PASS}")
    log(f"  [dev] decision: {pick} (unconstrained pick: {unconstrained['penalty']}/{unconstrained['beta']}/"
        f"{unconstrained['gamma']}/{unconstrained['ratio_max']}; {len(checks)} self-cal checks)")
    return {"rerank_grid": rows1, "decision_grid": rows2, "params": as_params(pick), "beta": pick["beta"],
            "unconstrained": (as_params(unconstrained), unconstrained["beta"]), "selfcal_checks": checks}


def variants(t: dict, v03: tuple[HybridParams, float]) -> dict:
    p, b = t["params"], t["beta"]
    return {
        "darius v0.2": (HybridParams(penalty=1.0), 0.0),
        "v0.3 default (synthetic-dev tuned)": v03,
        "v0.4 (RE1-OB tuned)": (p, b),
        "v0.4 unconstrained RE1-OB pick": t["unconstrained"],
        "v0.4 without novelty term": (replace(p, novelty_gamma=0.0), b),
        "v0.4 novelty term only": (HybridParams(penalty=p.penalty, novelty_gamma=p.novelty_gamma, k=p.k), 0.0),
        "DTW-kNN": (HybridParams(rr_only=True), 0.0),
    }


def _row(m: dict) -> dict:
    keep = ("recall@1", "recall@5", "mrr", "cross_service_recall@1", "open_set_auroc", "tau_own_p10", "tau",
            "repeat_pass@tau", "lookalike_pass@own_tau", "lookalike_pass@tau", "novel_pass@own_tau",
            "lookalike_queries", "query_ms_p50", "query_ms_p99", "library_bytes_per_window", "cases")
    return {k: m[k] for k in keep if k in m}


def synthetic_fleets(betas, cleanup: contextlib.ExitStack):
    """The scratch folder and its dev store go when `cleanup` unwinds."""
    from .hybrid import Precomputed
    from .run import Split
    from .selfcal_v3 import SelfCal
    tmp = Path(tempfile.mkdtemp(prefix="darius-v04-"))
    cleanup.callback(remove_scratch, tmp)
    cfg = EngineConfig()
    dev = Split("dev", 7, 14, 10, 10, cfg, tmp)
    cleanup.callback(dev.close)                          # unwinds first
    Dd = Precomputed(dev, W_METRICS, betas)
    return {"dev": dev, "Dd": Dd, "SCd": SelfCal(dev, W_METRICS, betas), "tmp": tmp, "cleanup": cleanup}


def synthetic_check(V: dict, out: dict, fleets: dict):
    """Same parameters on the synthetic test fleet: tau from synthetic dev (p10), plus the
    product's self-calibrated tau computed on the test fleet itself."""
    from .hybrid import Precomputed, latency as syn_latency, library_bytes, score_v3
    from .run import Split
    from .selfcal_v3 import SelfCal
    dev, Dd = fleets["dev"], fleets["Dd"]
    test = fleets["cleanup"].enter_context(contextlib.closing(Split("test", 42, 14, 10, 10, EngineConfig(), fleets["tmp"])))
    betas = sorted({b for _, b in V.values()})
    Dt = Precomputed(test, W_METRICS, betas)
    SCt = SelfCal(test, W_METRICS, betas)
    for n, (p, b) in V.items():
        tau = score_v3(Dd, p, b)["tau_own_p10"]
        m = score_v3(Dt, p, b, tau=tau)
        if not p.rr_only:
            m.update(SCt.evaluate(test, Dt, p, b))
        ecfg = EngineConfig(w_metrics=W_METRICS, background_penalty=p.penalty, magnitude_beta=b, rerank=p.rerank,
                            rerank_k=p.k, rerank_alpha=p.alpha, rerank_rrf_c=p.c, rerank_ratio_max=p.ratio_max,
                            novelty_gamma=p.novelty_gamma)
        m.update(syn_latency(test, ecfg, p))
        m["library_bytes_per_window"] = library_bytes(test.lib, p.rerank != "none" or p.rr_only or p.novelty_gamma > 0,
                                                      b > 0)
        out[n] = m
        log(f"  [synthetic test] {n}: R@1={m['recall@1']:.3f} AUROC={m['open_set_auroc']:.3f} "
            f"look={m['false_match_rate@tau']:.3f} novel={m['novel_match_rate@tau']:.2f} pass={m['repeat_pass@tau']:.2f} "
            f"selfcal pass={m.get('repeat_pass@tau_self', float('nan')):.2f} p99={m['query_ms_p99']:.0f}ms")
    dev.close(); test.close()


def main(dev: tuple[str, Path], tests: dict[str, Path], out: Path, synthetic: bool = True,
         v03_results: Path = Path("results/results.json")):
    with contextlib.ExitStack() as cleanup:
        return _main(dev, tests, out, synthetic, v03_results, cleanup)


def _main(dev, tests, out: Path, synthetic: bool, v03_results: Path, cleanup: contextlib.ExitStack):
    out.mkdir(parents=True, exist_ok=True)
    v03p = json.loads(v03_results.read_text())["v03"]["params"]["everything (hybrid + A + B)"]
    v03p = dict(v03p); v03b = v03p.pop("beta")
    v03 = (HybridParams(**v03p), float(v03b))
    R = {"dev": dev[0], "tests": list(tests), "grids": {}, "systems": {}}

    Fd = _load(*dev)
    betas_all = sorted(set(BETA_GRID) | {v03[1]})
    fleets = synthetic_fleets(betas_all, cleanup) if synthetic else None
    Dd = Pre(Fd, W_METRICS, betas_all)
    t = tune(Dd, (fleets["dev"], fleets["Dd"], fleets["SCd"]) if fleets else None)
    R["grids"] = {"rerank": t["rerank_grid"], "decision": t["decision_grid"], "selfcal_checks": t["selfcal_checks"]}
    R["chosen"] = {**asdict(t["params"]), "beta": t["beta"]}
    V = variants(t, v03)
    R["variants"] = {n: {**asdict(p), "beta": b} for n, (p, b) in V.items()}

    dev_tau = {}
    res = {}
    for n, (p, b) in V.items():
        m = evaluate(Dd, p, b)
        dev_tau[n] = m["tau_own_p10"]
        m.update(latency(Fd, EngineConfig(w_metrics=W_METRICS, magnitude_beta=b), p))
        res[n] = _row(m)
    R["systems"][dev[0]] = {"role": "dev", "cases": len(Fd.cases), "methods": res}
    del Dd

    for name, root in tests.items():
        F = _load(name, root)
        D = Pre(F, W_METRICS, sorted({b for _, b in V.values()}))
        res = {}
        for n, (p, b) in V.items():
            m = evaluate(D, p, b)                                 # own tau
            mt = evaluate(D, p, b, tau=dev_tau[n])                # tau transferred from dev
            m["repeat_pass@dev_tau"] = mt["repeat_pass@tau"]
            m["lookalike_pass@dev_tau"] = mt["lookalike_pass@tau"]
            m.update(latency(F, EngineConfig(w_metrics=W_METRICS, magnitude_beta=b), p))
            lib = F.lib
            base = lib.M.nbytes + lib.L.nbytes + lib.ts.nbytes + lib._peak.nbytes
            m["library_bytes_per_window"] = (base + (lib.zwin.nbytes if (p.rerank != "none" or p.rr_only or p.novelty_gamma > 0)
                                                     else 0) + (lib.mnorm.nbytes if b > 0 else 0)) / len(lib)
            res[n] = {**_row(m), "repeat_pass@dev_tau": m["repeat_pass@dev_tau"],
                      "lookalike_pass@dev_tau": m["lookalike_pass@dev_tau"]}
            log(f"  [{name}] {n}: R@1={m['recall@1']:.3f} R@5={m['recall@5']:.3f} xsvc={m['cross_service_recall@1']:.3f} "
                f"AUROC={m['open_set_auroc']:.3f} look={m['lookalike_pass@own_tau']:.2f} novel={m['novel_pass@own_tau']:.2f} "
                f"p99={m['query_ms_p99']:.0f}ms")
        R["systems"][name] = {"role": "test", "cases": len(F.cases), "has_logs": F.has_logs, "methods": res}
        (out / "v04.json").write_text(json.dumps(R, indent=1, default=float))

    if synthetic:
        R["synthetic"] = {}
        synthetic_check(V, R["synthetic"], fleets)
    (out / "v04.json").write_text(json.dumps(R, indent=1, default=float))
    write_report(R, out / "report.md")
    log(f"wrote {out / 'report.md'}")
    return R


def write_report(R: dict, path: Path):
    from .report import _f, _table
    ch = R["chosen"]
    lines = ["# darius v0.4: tuned on real data", "",
             f"Every v0.4 parameter was chosen on **{R['dev']}** (leave-one-case-out). "
             f"{', '.join(R['tests'])} (a different application) and the synthetic test fleet were only scored.",
             "",
             f"Chosen on {R['dev']}: reranker `{ch['rerank']}` (K={ch['k']}, alpha={ch['alpha']}, c={ch['c']}), "
             f"background penalty {ch['penalty']}, magnitude beta {ch['beta']}, novelty gamma {ch['novelty_gamma']}, "
             f"ratio_max {ch['ratio_max']}.", "",
             "RCAEval thresholds are each system's own p10 repeat score (deployments self-calibrate). "
             "`(dev tau)` columns transfer RE1-OB's threshold instead, for reference.", ""]
    for name, S in R["systems"].items():
        lines += [f"## {name} ({S['role']}, {S['cases']} cases)", ""]
        rows = [[n, _f(m["recall@1"]), _f(m["recall@5"]), _f(m["mrr"]), _f(m["cross_service_recall@1"]),
                 _f(m["open_set_auroc"]), _f(m["lookalike_pass@own_tau"], 2), _f(m["novel_pass@own_tau"], 2),
                 _f(m.get("repeat_pass@dev_tau"), 2), _f(m["query_ms_p50"], 1), _f(m["query_ms_p99"], 1),
                 _f(m.get("library_bytes_per_window"), 0)] for n, m in S["methods"].items()]
        lines.append(_table(["Variant", "R@1", "R@5", "MRR", "Cross-svc R@1", "Open-set AUROC", "Look-alikes pass",
                             "New faults pass", "Repeats pass (dev tau)", "p50 ms", "p99 ms", "Library B/window"], rows))
        lines.append("")
    if R.get("synthetic"):
        lines += ["## Synthetic test fleet (regression check; tau from the synthetic dev fleet)", ""]
        rows = [[n, _f(m["recall@1"]), _f(m["recall@5"]), _f(m["mrr"]), _f(m["cross_service_recall@1"]),
                 _f(m["open_set_auroc"]), _f(m["repeat_pass@tau"], 2), _f(m["false_match_rate@tau"]),
                 _f(m["novel_match_rate@tau"]), _f(m.get("repeat_pass@tau_self"), 2),
                 _f(m.get("heldout_lookalike_pass@tau_self"), 3), _f(m["query_ms_p50"], 1), _f(m["query_ms_p99"], 1)]
                for n, m in R["synthetic"].items()]
        lines.append(_table(["Variant", "R@1", "R@5", "MRR", "Cross-svc R@1", "Open-set AUROC", "Repeats pass",
                             "Look-alikes pass", "New failures pass", "Repeats pass (self-cal tau)",
                             "Held-out look-alikes pass (self-cal tau)", "p50 ms", "p99 ms"], rows))
        lines += ["", "Self-cal tau = what the product does: the 95th percentile of decision scores for ~200 anomalous "
                  "(peak |z| >= 3) unlabelled windows of the same fleet; half of the look-alike events are kept out of "
                  "that sample and are the only ones counted."]
        lines.append("")
    chk = R["grids"].get("selfcal_checks") or []
    if chk:
        lines += ["## Self-calibration constraint (synthetic dev fleet)", "",
                  f"RE1-OB settings in objective order, checked until one keeps the product's self-calibrated "
                  f"repeat-pass >= {MIN_SELFCAL_PASS} on the synthetic dev fleet (seed 7):", ""]
        lines.append(_table(["penalty", "beta", "gamma", "ratio_max", "RE1-OB objective", "Synthetic-dev self-cal repeat pass"],
                            [[r["penalty"], r["beta"], r["gamma"], r["ratio_max"], _f(r["objective"]),
                              _f(r["repeat_pass@tau_self"], 2)] for r in chk[:15]]))
        if len(chk) > 15:
            lines.append(f"... {len(chk) - 15} more rows in v04.json.")
        lines.append("")
    lines += ["## Dev grids", "", f"Reranker (top 8 of {len(R['grids']['rerank'])}, by MRR):", ""]
    lines.append(_table(["kind", "K", "alpha", "c", "MRR", "R@1", "Cross-svc R@1"],
                        [[r["kind"], r["k"], r["alpha"], r["c"], _f(r["mrr"]), _f(r["recall@1"]),
                          _f(r["cross_service_recall@1"])] for r in R["grids"]["rerank"][:8]]))
    dg = sorted(R["grids"]["decision"], key=lambda r: -r["objective"])
    lines += ["", f"Decision settings (top 10 of {len(dg)} by objective; the pick also needs repeat-pass >= {MIN_DEV_PASS}):", ""]
    lines.append(_table(["penalty", "beta", "gamma", "ratio_max", "Objective", "AUROC", "Look-alikes", "New faults",
                         "Repeats pass", "MRR"],
                        [[r["penalty"], r["beta"], r["gamma"], r["ratio_max"], _f(r["objective"]), _f(r["open_set_auroc"]),
                          _f(r["lookalike_pass@own_tau"], 2), _f(r["novel_pass@own_tau"], 2), _f(r["repeat_pass@tau"], 2),
                          _f(r["mrr"])] for r in dg[:10]]))
    gam = {}
    for r in R["grids"]["decision"]:
        if r["penalty"] == ch["penalty"] and r["beta"] == ch["beta"] and r["ratio_max"] == ch["ratio_max"]:
            gam[r["gamma"]] = r
    lines += ["", "Effect of the novelty term on dev (other decision settings at their chosen values):", ""]
    lines.append(_table(["gamma", "AUROC", "New faults pass", "Look-alikes", "MRR"],
                        [[g, _f(r["open_set_auroc"]), _f(r["novel_pass@own_tau"], 2), _f(r["lookalike_pass@own_tau"], 2),
                          _f(r["mrr"])] for g, r in sorted(gam.items())]))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
