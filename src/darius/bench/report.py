"""Render results.json as markdown."""

from __future__ import annotations

import math
from pathlib import Path


def _f(x, nd=3):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "-"
    return f"{x:.{nd}f}"


def _table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def write_report(R: dict, path: Path) -> None:
    c = R["config"]
    ch = R["chosen"]
    lines = [
        "# darius benchmark report (synthetic fleet)",
        "",
        f"Two independent simulated fleets, each {c['services']} services x {c['days']} days at 10 s resolution "
        f"with {c['per_type']} occurrences of each of 10 fault types: a **dev** fleet (seed {c['dev_seed']}) used "
        f"for every tuning decision and threshold, and a **test** fleet (seed {c['test_seed']}) that is only scored. "
        f"Test has {R['queries']['incident']} incident queries and {R['queries']['confounder']} look-alike queries "
        "(benign deploys, traffic surges, quiet moments).",
        "",
        "Each method scores every labelled incident by its best-matching window (windows ending in "
        "[start, end + 5 min]). Only incidents that ended before the alert count; a hit is relevant when it has "
        "the same fault type. Thresholds (tau) are each method's dev 10th-percentile repeat score, applied "
        "unchanged to test.",
        "",
        f"Chosen on dev: `w_metrics = {ch['w_metrics']}`, `background_mode = {ch.get('background_mode', 'subtract')}`, "
        f"`background_penalty = {ch['background_penalty']}`, threshold `{ch['threshold']:.3f}`.",
        "",
        "## Test results",
        "",
    ]
    rows = []
    for name, m in R["methods"].items():
        rows.append([name, _f(m["recall@1"]), _f(m["recall@5"]), _f(m["mrr"]), _f(m["open_set_auroc"]),
                     _f(m["repeat_pass@tau"], 2), _f(m["false_match_rate@tau"]), _f(m["novel_match_rate@tau"]),
                     _f(m["query_ms_p50"], 1), _f(m["query_ms_p99"], 1)])
    lines.append(_table(["Method", "R@1", "R@5", "MRR", "Open-set AUROC", "Repeats pass tau", "Look-alikes pass tau",
                         "New failures pass tau", "p50 ms", "p99 ms"], rows))
    lines += ["",
              "- **Repeats pass tau** should be near 0.90 if the dev threshold transfers; lower means test repeats "
              "score lower than dev repeats.",
              "- **Look-alikes / new failures pass tau:** share of benign events and of never-labelled fault types "
              "that would be reported as a confident repeat. Lower is better.",
              "- **Open-set AUROC:** two fault types at a time are removed from the labels (5 folds).",
              "- The `darius` row is the full product path (exact incident library + tiered RaBitQ history for the "
              "background term). Ablation rows use exact history to isolate the representation.",
              ""]
    kinds = sorted({k for m in R["methods"].values() for k in m if k.startswith("false_match_rate_")})
    lines += ["### Look-alikes passing tau, by kind", ""]
    rows = [[n] + [_f(m.get(k)) for k in kinds] for n, m in R["methods"].items()]
    lines.append(_table(["Method"] + [k.replace("false_match_rate_", "").replace("@tau", "") for k in kinds], rows))

    sc = R.get("self_calibration")
    if sc:
        lines += ["", "### Self-calibrated threshold (what a deployment does without a dev split)", "",
                  f"The engine sets its own threshold at the {sc['quantile']:.0%} quantile of scores for anomalous "
                  f"(peak |z| >= 3) windows outside labelled incidents: {sc['calibration_samples']} samples from a pool "
                  f"of {sc['pool']}. Half of the look-alike events were kept out of the pool and are the only ones "
                  "scored for false matches.", "",
                  _table(["tau (self)", "Repeats pass", "Held-out look-alikes pass", "New failures pass"],
                         [[_f(sc["tau_self"]), _f(sc["repeat_pass"], 2),
                           f"{_f(sc['heldout_lookalike_pass'], 2)} (n={sc['heldout_lookalikes']})", _f(sc["novel_pass"], 2)]])]
    v3 = R.get("v03")
    if v3:
        ch = v3["chosen"]
        lines += ["", "## v0.3: darius gates, a magnitude-aware reranker orders the shortlist", "",
                  "Every variant keeps the threshold logic of v0.2: tau is the variant's dev 10th-percentile repeat "
                  "score, applied unchanged to test. The reranker only re-orders darius's top K; extra A changes "
                  "darius's scores; extra B can only veto (turn a match into 'looks new').", "",
                  f"Chosen on dev: reranker `{ch['kind']}` (DTW: K={ch['dtw_k']}, alpha={ch['dtw_alpha']}, c={ch['dtw_c']}; "
                  f"Euclidean: K={ch['euclid_k']}, alpha={ch['euclid_alpha']}, c={ch['euclid_c']}), magnitude beta={ch['beta']}, "
                  f"ratio_max={ch['ratio_max']}. Default variant (best dev objective among variants that keep dev repeat-pass "
                  f">= {v3.get('min_dev_pass', 0.88)}): **{v3['chosen_variant']}**. Without that constraint dev would pick "
                  f"`{v3.get('chosen_variant_unconstrained')}` with ratio_max={v3.get('ratio_unconstrained')}.", ""]
        rows = []
        for n, m in v3["test"].items():
            rows.append([n, _f(m["recall@1"]), _f(m["recall@5"]), _f(m["mrr"]), _f(m["cross_service_recall@1"]),
                         _f(m["open_set_auroc"]), _f(m["repeat_pass@tau"], 2), _f(m["false_match_rate@tau"]),
                         _f(m["novel_match_rate@tau"]), _f(m["query_ms_p50"], 1), _f(m["query_ms_p99"], 1),
                         _f(m["library_bytes_per_window"], 0)])
        lines.append(_table(["Variant (test)", "R@1", "R@5", "MRR", "Cross-svc R@1", "Open-set AUROC", "Repeats pass tau",
                             "Look-alikes pass tau", "New failures pass tau", "p50 ms", "p99 ms", "Library B/window"], rows))
        lines += ["", "Latency is the full per-alert path (library scan, history search, shortlist rerank on stored "
                  "z windows, background distances when the veto is on), single thread.", "",
                  "### v0.3 dev grids", ""]
        rows = [[r["beta"], _f(r["objective"]), _f(r["open_set_auroc"]), _f(r["false_match_rate@tau"]), _f(r["mrr"])]
                for r in v3["grid"]["beta"]]
        lines.append(_table(["beta (extra A)", "Objective", "AUROC", "Look-alikes pass", "MRR"], rows))
        lines.append("")
        rows = [[r["ratio_max"], _f(r["objective"]), _f(r["open_set_auroc"]), _f(r["false_match_rate@tau"]),
                 _f(r["repeat_pass@tau"], 2)] for r in v3["grid"]["ratio"]]
        lines.append(_table(["ratio_max (extra B)", "Objective", "AUROC", "Look-alikes pass", "Repeats pass"], rows))
        lines.append("")
        for kind in ("dtw", "euclid"):
            top = v3["grid"][f"rerank_{kind}"][:5]
            rows = [[r["k"], r["alpha"], r["c"], _f(r["mrr"]), _f(r["recall@1"])] for r in top]
            lines.append(f"Top reranker settings on dev ({kind}, of {len(v3['grid'][f'rerank_{kind}'])}):")
            lines.append("")
            lines.append(_table(["K", "alpha", "c", "MRR", "R@1"], rows))
            lines.append("")
        rows = [[n, _f(m["objective"]), _f(m["mrr"]), _f(m["open_set_auroc"]), _f(m["false_match_rate@tau"]),
                 _f(m["repeat_pass@tau"], 2)] for n, m in v3["dev"].items()]
        lines.append(_table(["Variant (dev)", "Objective", "MRR", "AUROC", "Look-alikes pass", "Repeats pass"], rows))

    lines += ["", "## Dev tuning grid", "",
              "Objective = open-set AUROC + (1 - look-alike pass rate at the dev p10 threshold) + MRR.", ""]
    rows = [[g["w_metrics"], g.get("mode", "subtract"), g["penalty"], _f(g["objective"]), _f(g["open_set_auroc"]),
             _f(g["false_match_rate@tau"]), _f(g["mrr"]), _f(g["recall@5"])]
            for g in sorted(R["dev_grid"], key=lambda g: -g["objective"])[:12]]
    lines.append(_table(["w_metrics", "mode", "penalty", "Objective", "AUROC", "Look-alikes pass", "MRR", "R@5"], rows))
    lines.append("")
    lines.append(f"Top 12 of {len(R['dev_grid'])} settings shown; all are in results.json.")

    lines += ["", "## Compression effect: history-only retrieval (test)", "",
              "Incidents found only through the global top-200 history windows, no incident library.", ""]
    rows = [[n, _f(m["recall@1"]), _f(m["recall@5"]), _f(m["mrr"]), _f(m["open_set_auroc"]),
             _f(m["query_ms_p50"], 1), _f(m["query_ms_p99"], 1)] for n, m in R["history_only"].items()]
    lines.append(_table(["History store", "R@1", "R@5", "MRR", "Open-set AUROC", "p50 ms", "p99 ms"], rows))

    s = R["store"]
    a, b = s["after_compaction"], s["before_compaction"]
    lines += ["", "## Storage (test fleet)", "",
              _table(["", "Segments", "Windows", "RAM B/window", "Disk B/window"], [
                  ["Daily only (after seal)", b["segments"], b["segment_windows"],
                   _f(b["segment_ram_bytes_per_window"], 1), _f(b["segment_disk_bytes"] / b["segment_windows"], 0)],
                  ["Tiered (week 1 merged + thinned)", a["segments"], a["segment_windows"],
                   _f(a["segment_ram_bytes_per_window"], 1), _f(a["segment_disk_bytes"] / a["segment_windows"], 0)],
              ]),
              "",
              "RAM is what search keeps resident: 32 B metric code + 16 B log code + 4 x fp16 factors + 4 B uint32 "
              "timestamp (+ IVF order and centroids for segments over 20k windows). Float16 vectors for rerank and "
              "temporal checks are memory-mapped from disk.", ""]

    lines += ["## Fan-out latency (test fleet, daily segments, 3 query windows)", ""]
    rows = [[r["segments"], r["windows_searched"], r["mode"], _f(r["ms_p50"], 1), _f(r["ms_p99"], 1)]
            for r in R["fanout"]]
    lines.append(_table(["Segments", "Windows", "Mode", "p50 ms", "p99 ms"], rows))
    nb = R["fanout"][0].get("numba") if R["fanout"] else None
    lines += ["", f"FlatView scan uses the numba kernel: {nb}.", ""]

    if "index_ablation" in R:
        lines += ["## Index ablation (metric vectors, all test history windows, single thread)", ""]
        rows = [[r["index"], _f(r["recall@10"]), _f(r["ram_bytes_per_vector"], 1), _f(r["query_ms_p50"], 2),
                 _f(r["query_ms_p99"], 2), _f(r["build_s"], 1), r.get("note", "")] for r in R["index_ablation"]]
        lines.append(_table(["Index", "Recall@10 vs exact", "RAM B/vec", "p50 ms", "p99 ms", "Build s", "Note"], rows))
        lines.append("")

    f = R["featurize"]
    st = R["streaming"]
    lines += ["## Ingest throughput", "",
              _table(["Stage", "Rate"], [
                  ["Batch metric featurization", f"{f['windows_per_s_metrics']:,.0f} windows/s"],
                  ["Drain3 templating", f"{f['lines_per_s_drain3']:,.0f} lines/s"],
                  ["Streaming engine (metrics + logs, one service, one core)", f"{st['steps_per_s']:,.0f} steps/s"],
              ]), ""]
    Path(path).write_text("\n".join(lines) + "\n")
