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
    f = R["featurize"]
    lines = [
        "# darius benchmark report",
        "",
        f"Synthetic fleet: {c['services']} services x {c['days']} days at 10 s resolution, "
        f"{c['per_type']} occurrences of each of 10 fault types, seed {c['seed']}. "
        f"{R['queries']['incident']} incident queries and {R['queries']['confounder']} look-alike queries "
        f"(benign deploys, traffic surges, quiet moments). Python {c['python']}, single process.",
        "",
        "Each method scores every labelled incident by its best-matching window (windows ending in "
        "[start, end + 5 min]). One shared scorer ranks incidents, counts only incidents that ended before "
        "the alert, and treats an incident as relevant when it has the same fault type as the query. "
        "The query itself is excluded: windows of the same service from incident start to alert time.",
        "",
        "## Retrieval quality",
        "",
    ]
    rows = []
    for name, m in R["methods"].items():
        rows.append([name, _f(m["recall@1"]), _f(m["recall@5"]), _f(m["mrr"]), _f(m["recall@5_same_service"]),
                     _f(m["recall@5_reworded_logs"]), _f(m["open_set_auroc"]), _f(m["false_match_rate@tau"]),
                     _f(m["query_ms_p50"], 1)])
    lines.append(_table(["Method", "R@1", "R@5", "MRR", "R@5 same svc", "R@5 reworded logs", "Open-set AUROC",
                         "False match @tau", "Query p50 ms"], rows))
    lines += ["",
              "- **Open-set AUROC:** two fault types at a time are removed from the labels (5 folds). "
              "Measures whether the best score separates repeats from never-seen failures.",
              "- **False match @tau:** tau is set so 90% of real repeats clear it; the column is the share of "
              "benign deploys, surges and quiet moments that also clear it.",
              "- **R@5 reworded logs:** queries whose log lines use a different wording from most earlier "
              "occurrences (30% of incidents).",
              ""]
    if "history_only" in R:
        lines += ["### Compression effect: history-only retrieval", "",
                  "Same darius vectors, but incidents are found only through the global top-200 history windows "
                  "(no incident library). This isolates what RaBitQ compression costs.", ""]
        rows = [[n, _f(m["recall@1"]), _f(m["recall@5"]), _f(m["mrr"]), _f(m["open_set_auroc"]),
                 _f(m["query_ms_p50"], 1), _f(m["query_ms_p99"], 1)] for n, m in R["history_only"].items()]
        lines.append(_table(["Store", "R@1", "R@5", "MRR", "Open-set AUROC", "Query p50 ms", "Query p99 ms"], rows))
        lines.append("")
    lines += ["### False matches by look-alike kind", ""]
    kinds = sorted({k for m in R["methods"].values() for k in m if k.startswith("false_match_rate_")})
    rows = [[n] + [_f(m.get(k)) for k in kinds] for n, m in R["methods"].items()]
    lines.append(_table(["Method"] + [k.replace("false_match_rate_", "").replace("@tau", "") for k in kinds], rows))

    lines += ["", "## Fusion weight sweep (exact, temporal)", ""]
    rows = [[w, _f(m["recall@5"]), _f(m["mrr"]), _f(m["open_set_auroc"]), _f(m["false_match_rate@tau"])]
            for w, m in R["weight_sweep"].items()]
    lines.append(_table(["w_metrics", "R@5", "MRR", "Open-set AUROC", "False match @tau"], rows))

    s = R["store"]
    a, b = s["after_compaction"], s["before_compaction"]
    lines += ["", "## Storage", "",
              _table(["", "Segments", "Windows", "RAM B/window", "Disk B/window"], [
                  ["Daily only (after seal)", b["segments"], b["segment_windows"],
                   _f(b["segment_ram_bytes_per_window"], 1), _f(b["segment_disk_bytes"] / b["segment_windows"], 0)],
                  ["Tiered (week 1 merged + thinned)", a["segments"], a["segment_windows"],
                   _f(a["segment_ram_bytes_per_window"], 1), _f(a["segment_disk_bytes"] / a["segment_windows"], 0)],
              ]),
              "",
              f"Seal {s['seal_s']:.1f} s, weekly compaction {s['compact_s']:.1f} s. RAM counts what search "
              "needs resident: metric codes (32 B) + log codes (16 B) + float16 factors + time offsets + IVF order "
              "+ centroids. Float16 vectors for rerank stay on disk and are memory-mapped.", ""]

    if "fanout" in R:
        lines += ["## Fan-out latency (daily segments, single thread)", ""]
        rows = [[r["segments"], r["windows_searched"], r["query_windows"], _f(r["ms_p50"], 1), _f(r["ms_p99"], 1)]
                for r in R["fanout"]]
        lines.append(_table(["Segments", "Windows", "Query windows", "p50 ms", "p99 ms"], rows))
        lines.append("")

    if "index_ablation" in R:
        lines += ["## Index ablation (metric vectors, all history windows, single thread)", ""]
        rows = [[r["index"], _f(r["recall@10"]), _f(r["ram_bytes_per_vector"], 1), _f(r["query_ms_p50"], 2),
                 _f(r["query_ms_p99"], 2), _f(r["build_s"], 1), r.get("note", "")] for r in R["index_ablation"]]
        lines.append(_table(["Index", "Recall@10 vs exact", "RAM B/vec", "p50 ms", "p99 ms", "Build s", "Note"], rows))
        lines.append("")

    st = R["streaming"]
    lines += ["## Ingest throughput", "",
              _table(["Stage", "Rate"], [
                  ["Batch metric featurization", f"{f['windows_per_s_metrics']:,.0f} windows/s"],
                  ["Drain3 templating", f"{f['lines_per_s_drain3']:,.0f} lines/s"],
                  ["Streaming engine (metrics + logs, one service)", f"{st['steps_per_s']:,.0f} steps/s "
                   f"(~{st['service_equivalents_realtime']:,.0f} services in real time)"],
              ]), ""]
    Path(path).write_text("\n".join(lines) + "\n")
