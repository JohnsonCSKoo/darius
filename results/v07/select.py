"""Apply results/v07/dev_protocol.md to the dev replays (or print the test table).

    python results/v07/select.py dev     # prints the table and the choice (saved as dev_scores.txt)
    python results/v07/select.py test    # Telecom, with and without trace roles (test_scores.txt)
"""
import json
import sys
from pathlib import Path

d = Path(__file__).parent
TIE = 0.01
CHANGES = {"v0.6 default": set(), "auto strictness": {"a"}, "gap edges out": {"d"},
           "auto strictness + gap edges out": {"a", "d"}}
SHOW = ["v0.6 default", "novelty in gate", "auto strictness", "gap edges out", "auto strictness + gap edges out"]


def J(m):
    return m["repeat_correct_and_pass"] - (m["new_pass"] or 0)


def load(name):
    f = d / name / "replay.json"
    return json.loads(f.read_text()) if f.exists() else None


def table(S, title):
    print(f"\n== {title}")
    for n in SHOW:
        cells, Js = [], []
        for k, s in S.items():
            m = s["scores"][n]
            Js.append(J(m))
            cells.append(f"{k[:22]:>22s}: R1 {m['recall@1']:.3f} rp {m['repeat_correct_and_pass']:.2f} "
                         f"new {m['new_pass'] or 0:.2f} J {J(m):+.3f}")
        print(f"{n:33s} mean J {sum(Js) / len(Js):+.3f} | " + " | ".join(cells))


def dev():
    base, tr = load("dev-base"), load("dev-traces")
    table(base, "dev, base store")
    if tr:
        table(tr, "dev, trace store (Bank, Market-1, Market-2)")
    meanJ = {n: sum(J(s["scores"][n]) for s in base.values()) / len(base) for n in SHOW}
    qual = [x for x in CHANGES if all(meanJ[x] >= meanJ[y] + TIE for y in CHANGES if CHANGES[y] < CHANGES[x])]
    best = max(meanJ[x] for x in qual)
    near = [x for x in qual if meanJ[x] > best - TIE]
    choice = min(near, key=lambda x: (len(CHANGES[x]), -meanJ[x]))
    out = {"dev_mean_J_base": {n: round(v, 4) for n, v in meanJ.items()}, "qualifying": qual, "variant": choice}
    if tr:
        with_tr = dict(base)
        for k, s in tr.items():
            with_tr[k.replace("+traces", "")] = s
        jt = {n: sum(J(s["scores"][n]) for s in with_tr.values()) / len(with_tr) for n in SHOW}
        out["dev_mean_J_with_traces"] = {n: round(v, 4) for n, v in jt.items()}
        out["traces"] = jt[choice] >= meanJ[choice] + TIE
        out["recall@1"] = {k: {"base": round(base[k]["scores"][choice]["recall@1"], 3),
                               "traces": round(tr[k + "+traces"]["scores"][choice]["recall@1"], 3)}
                           for k in base if k + "+traces" in tr}
    print("\n" + json.dumps(out, indent=1))
    return out


def test():
    S = load("test")
    table(S, "test: OpenRCA Telecom")


if __name__ == "__main__":
    {"dev": dev, "test": test}[sys.argv[1] if len(sys.argv) > 1 else "dev"]()
