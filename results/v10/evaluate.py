"""Apply results/v10/protocol.md to the finished replays: tables, paired tests, the pass rule.

    python results/v10/evaluate.py        # prints, and writes results/v10/summary.json
"""
import json
import sys
from math import comb
from pathlib import Path

D = Path(__file__).parent
sys.path.insert(0, str(D.parents[1] / "src"))
from darius.bench.replay import COMMONEST, SLOW_BURN_MIN, _has_signal  # noqa: E402

A, B = "default", "last-hour view"
OPENRCA = ("openrca-bank", "openrca-market-1", "openrca-market-2", "openrca-telecom")
TOL, ALPHA = 0.01, 0.05


def exact_p(w, l):
    """Two-sided exact McNemar (binomial, p = 1/2) on the discordant pairs."""
    n, k = w + l, min(w, l)
    return 1.0 if n == 0 else min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def mean(x):
    x = list(x)
    return sum(x) / len(x) if x else float("nan")


def first(q, n):
    return (q["results"][n].get("types") or q["results"][n]["top"])[:1] == [q["fault_kind"]]


def confident(q, n):
    return first(q, n) and q["results"][n]["badges"][:1] == [True]


def paired(qs, a, b, f=first):
    w = sum(f(q, b) and not f(q, a) for q in qs)
    l = sum(f(q, a) and not f(q, b) for q in qs)
    return {"n": len(qs), "baseline": mean(f(q, a) for q in qs), "view": mean(f(q, b) for q in qs), "wins": w, "losses": l,
            "p": exact_p(w, l)}


def by_type(qs, n):
    kinds = sorted({q["fault_kind"] for q in qs})
    return mean(mean(first(q, n) for q in qs if q["fault_kind"] == k) for k in kinds)


def main(run_dir):
    S = json.loads((run_dir / "replay.json").read_text())
    out, pooled = {"sets": {}}, []
    for k in S:
        Q = json.loads((run_dir / "runs" / f"{k}-all.json").read_text())["queries"]
        rep = [q for q in Q if q["kind"] == "repeat" and _has_signal(q)]
        slow = [q for q in Q if q["kind"] == "slowburn" and q["results"][A]["top"] and f"{B}, 60 min" in q["results"]]
        sc = S[k]["scores"]
        out["sets"][k] = {
            "first": {**paired(rep, A, B), "baseline_by_type": by_type(rep, A), "view_by_type": by_type(rep, B)},
            "first_and_confident": paired(rep, A, B, confident),
            "listed_types": {A: sc[A]["recall@3_types"], B: sc[B]["recall@3_types"], COMMONEST: sc[COMMONEST]["recall@3"]},
            "first_3_incidents": {A: sc[A]["recall@3"], B: sc[B]["recall@3"]},
            "commonest_first": sc[COMMONEST]["recall@1"], "dtw_knn_first": sc["DTW-kNN"]["recall@1"],
            "gate": {x: sc[A][x] for x in ("repeat_pass", "repeat_correct_and_pass", "new_pass", "new", "open_set_auroc", "background_pass", "lookalike_pass")},
            "new_any_listed_confident": sc[A]["new_badge"], "gate_unchanged": all(sc[A][x] == sc[B][x] for x in ("repeat_pass", "new_pass", "open_set_auroc")),
            "second_view": sc[B]["second_view"],
            "slow_burn": {"n": len(slow), "baseline": mean(first(q, A) for q in slow),
                          **{str(m): {"view": mean(first(q, f"{B}, {m} min") for q in slow),
                                      "without_fallback": mean(first(q, f"{B} without fallback, {m} min") for q in slow),
                                      "fell_back": mean(q["results"][f"{B}, {m} min"]["second_view"] != "used" for q in slow)}
                             for m in SLOW_BURN_MIN}},
        }
        if k in OPENRCA:
            pooled += rep
    out["openrca_pooled"] = paired(pooled, A, B)
    g, o = out["sets"].get("gaia"), out["openrca_pooled"]
    if g:
        sb = g["slow_burn"]
        out["rule"] = {
            "gaia_first_holds": g["first"]["view"] >= g["first"]["baseline"] - TOL,
            "gaia_confident_holds": g["first_and_confident"]["view"] >= g["first_and_confident"]["baseline"] - TOL,
            **{f"gaia_slow_burn_{m}_min_holds": sb[str(m)]["view"] >= sb["baseline"] - TOL for m in (20, 30, 40)},
            "openrca_improves": o["wins"] > o["losses"] and o["p"] < ALPHA,
        }
        lat = D / "latency.json"
        if lat.exists():
            out["rule"]["latency_under_100_ms"] = json.loads(lat.read_text())["gaia"][f"{B} p99_ms"] < 100
        out["passes"] = all(out["rule"].values()) if "latency_under_100_ms" in out["rule"] else None
    return out


if __name__ == "__main__":
    run = Path(sys.argv[1]) if len(sys.argv) > 1 else D / "replay"
    out = main(run)
    if len(sys.argv) == 1:
        (D / "summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
