"""Exploratory, untuned: what the v0.3 reranker does on RCAEval if it is allowed to
fully order darius's shortlist (alpha = 0). The synthetic dev split chose alpha = 0.75,
which never displaces darius's top-1; this shows what that choice leaves on the table.
Not used to set any default."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from ..rerank import HybridParams
from .rcaeval import discover, featurize_cases, load_case
from .rcaeval_v3 import run_systems
from .run import log


def main(systems: dict[str, Path], out: Path, w_metrics: float = 0.5, penalty: float = 1.0):
    base = dict(penalty=penalty, mode="subtract")
    variants = {
        "darius v0.2": (HybridParams(**base), 0.0),
        "dev-chosen hybrid (euclid, K=5, alpha=0.75, c=1)": (HybridParams(**base, rerank="euclid", k=5, alpha=0.75, c=1.0), 0.0),
    }
    for kind in ("euclid", "dtw"):
        for k in (5, 10):
            variants[f"reranker orders top {k} ({kind}, alpha=0)"] = (HybridParams(**base, rerank=kind, k=k, alpha=0.0), 0.0)
    variants["reranker orders top 5 (euclid, alpha=0) + A (beta=0.1)"] = (HybridParams(**base, rerank="euclid", k=5, alpha=0.0), 0.1)
    res = {}
    for name, root in systems.items():
        cases = [c for c in (load_case(p) for p in discover(root)) if c is not None and c.service in c.series]
        F = featurize_cases(cases)
        res[name] = run_systems({name: F}, variants, w_metrics)[name]
        for v, m in res[name].items():
            log(f"[{name}] {v}: R@1={m['recall@1']:.3f} R@5={m['recall@5']:.3f} xsvc={m['cross_service_recall@1']:.3f}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "rcaeval_v3_explore.json").write_text(json.dumps(res, indent=1, default=float))
    from .report import _f, _table
    lines = ["# Exploratory (untuned): letting the reranker order darius's shortlist on RCAEval", "",
             "The synthetic dev split chose alpha = 0.75, c = 1, which can never move a candidate above darius's "
             "top-1 (0.75/3 + 0.25/2 < 0.75/2), so the dev-chosen hybrid cannot change R@1. These rows set alpha = 0 "
             "(the reranker fully orders darius's top K). They were run after seeing RCAEval and are **not** used "
             "for defaults; the gate (repeat vs new) is unchanged in every row.", ""]
    for name, rows in res.items():
        lines += [f"## {name}", "", _table(["Variant", "R@1", "R@5", "MRR", "Cross-svc R@1"],
                                           [[v, _f(m["recall@1"]), _f(m["recall@5"]), _f(m["mrr"]),
                                             _f(m["cross_service_recall@1"])] for v, m in rows.items()]), ""]
    (out / "rcaeval_v3_explore.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    out = Path(sys.argv[1])
    main({a.split("=")[0]: Path(a.split("=")[1]) for a in sys.argv[2:]}, out)
