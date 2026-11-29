"""Apply results/v09/dev_protocol.md to the dev replays, or print the test table.

    python results/v09/select.py dev     # tables and the choice (saved as dev_scores.txt)
    python results/v09/select.py test    # the AIOps 2025 test recording (test_scores.txt)
"""
import json
import sys
from pathlib import Path

d = Path(__file__).parent
TIE = 0.01
CHANGES = {
    "v0.8 default": set(),
    "background own service": {"A1"},
    "DTW on live roles": {"A2"},
    "background own + DTW live": {"A1", "A2"},
    "veto own service": {"B1"},
    "veto margin by live roles": {"B2"},
    "background own + veto own": {"A1", "B1"},
    "DTW live + veto margin": {"A2", "B2"},
}
OPENRCA = ("openrca-bank", "openrca-market-1", "openrca-market-2", "openrca-telecom")
RULES = {"none": ("dev-base", ""), "all": ("dev-traces", "+traces"), "dead": ("dev-deadtraces", "+deadtraces"),
         "aon": ("dev-aontraces", "+aontraces")}
PREFER = ["none", "aon", "all"]          # among rules within TIE of the best, after the incumbent


def J(m):
    return m["repeat_correct_and_pass"] - (m["new_pass"] or 0)


def load(name):
    f = d / name / "replay.json"
    return json.loads(f.read_text()) if f.exists() else {}


def stores():
    """{rule: {recording: summary}} for the five dev recordings, resolving identical recordings."""
    raw = {split: load(split) for split, _ in RULES.values()}
    dups = {}
    for split, _ in RULES.values():
        f = d / split / "duplicates.json"
        if f.exists():
            dups.update(json.loads(f.read_text()))
    every = {k: v for s in raw.values() for k, v in s.items()}
    out = {}
    for rule, (split, suf) in RULES.items():
        S = {"gaia": raw["dev-base"]["gaia"]}
        for k in OPENRCA:
            name = k + suf
            S[k] = every.get(name) or every.get(dups.get(name, ""))
        out[rule] = S
    return out


def table(S, title):
    print(f"\n== {title}")
    for n in CHANGES:
        cells, Js = [], []
        for k, s in S.items():
            m = s["scores"][n]
            Js.append(J(m))
            cells.append(f"{k[:16]:>16s}: R1 {m['recall@1']:.3f} rp {m['repeat_correct_and_pass']:.2f} "
                         f"new {m['new_pass'] or 0:.2f} J {J(m):+.3f} AUROC {m['open_set_auroc']:.3f}")
        print(f"{n:27s} mean J {sum(Js) / len(Js):+.3f} | " + " | ".join(cells))


def mean(S, n):
    return sum(J(s["scores"][n]) for s in S.values()) / len(S)


def dev():
    S = stores()
    for rule in RULES:
        table(S[rule], f"dev, trace rule '{rule}' (GAIA from base)")
    v0 = "v0.8 default"
    jr = {r: mean(S[r], v0) for r in RULES}
    rule = "dead"
    better = [r for r in RULES if r != "dead" and jr[r] >= jr["dead"] + TIE]
    if better:
        best = max(jr[r] for r in better)
        near = [r for r in better if jr[r] > best - TIE]
        rule = min(near, key=PREFER.index)
    meanJ = {n: mean(S[rule], n) for n in CHANGES}
    qual = [x for x in CHANGES if all(meanJ[x] >= meanJ[y] + TIE for y in CHANGES if CHANGES[y] < CHANGES[x])]
    top = max(meanJ[x] for x in qual)
    near = [x for x in qual if meanJ[x] > top - TIE]
    choice = min(near, key=lambda x: (len(CHANGES[x]), -meanJ[x]))
    out = {"trace_rule_J_v08_default": {r: round(v, 4) for r, v in jr.items()}, "trace_rule": rule,
           "dev_mean_J": {r: {n: round(mean(S[r], n), 4) for n in CHANGES} for r in RULES},
           "dev_mean_auroc": {r: {n: round(sum(s["scores"][n]["open_set_auroc"] for s in S[r].values()) / 5, 4)
                                  for n in CHANGES} for r in RULES},
           "qualifying": qual, "variant": choice,
           "recall@1_v08_default": {k: {r: round(S[r][k]["scores"][v0]["recall@1"], 3) for r in RULES} for k in OPENRCA}}
    print("\n" + json.dumps(out, indent=1))
    return out


def test():
    S = load("test")
    table(S, "test: 2025 CCF AIOps Challenge")


if __name__ == "__main__":
    {"dev": dev, "test": test}[sys.argv[1] if len(sys.argv) > 1 else "dev"]()
