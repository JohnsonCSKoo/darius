"""Apply results/v08/dev_protocol.md to the dev replays.

    python results/v08/select.py      # prints the tables and the choice (saved as dev_scores.txt)
"""
import json
from pathlib import Path

d = Path(__file__).parent
TIE = 0.01
CHANGES = {
    "v0.7 default": set(),
    "veto own service": {"a1"},
    "veto margin by live roles": {"a2"},
    "veto off below 4 live roles": {"a3"},
    "hysteresis": {"c"},
    "veto own service + hysteresis": {"a1", "c"},
    "veto margin + hysteresis": {"a2", "c"},
    "veto off below 4 + hysteresis": {"a3", "c"},
}
OPENRCA = ("openrca-bank", "openrca-market-1", "openrca-market-2", "openrca-telecom")


def J(m):
    return m["repeat_correct_and_pass"] - (m["new_pass"] or 0)


def load(name):
    f = d / name / "replay.json"
    return json.loads(f.read_text()) if f.exists() else None


def table(S, title):
    print(f"\n== {title}")
    for n in CHANGES:
        cells, Js = [], []
        for k, s in S.items():
            m = s["scores"][n]
            Js.append(J(m))
            cells.append(f"{k[:24]:>24s}: R1 {m['recall@1']:.3f} rp {m['repeat_correct_and_pass']:.2f} "
                         f"new {m['new_pass'] or 0:.2f} J {J(m):+.3f} AUROC {m['open_set_auroc']:.3f}")
        print(f"{n:31s} mean J {sum(Js) / len(Js):+.3f} | " + " | ".join(cells))


def choose(meanJ):
    qual = [x for x in CHANGES if all(meanJ[x] >= meanJ[y] + TIE for y in CHANGES if CHANGES[y] < CHANGES[x])]
    best = max(meanJ[x] for x in qual)
    near = [x for x in qual if meanJ[x] > best - TIE]
    return qual, min(near, key=lambda x: (len(CHANGES[x]), -meanJ[x]))


def store(base, tr, suffix):
    """Five dev recordings: GAIA from base, the OpenRCA ones from the trace store."""
    out = {"gaia": base["gaia"]}
    for k in OPENRCA:
        s = tr.get(k + suffix)
        if s is None and suffix == "+deadtraces":
            s = traces.get(k + "+traces")          # identical recording (see v08_replay.same_as_all)
        out[k] = s
    return out


def dev():
    global traces
    base, traces, dead = load("dev-base"), load("dev-traces") or {}, load("dev-deadtraces") or {}
    table(base, "dev, base recordings")
    if traces:
        table(traces, "dev, trace roles in every latency/error slot (v0.7 rule)")
    if dead:
        table(dead, "dev, trace roles in dead slots only (v0.8 rule; Telecom = the v0.7 rule)")
    mean = lambda S, n: sum(J(s["scores"][n]) for s in S.values()) / len(S)  # noqa: E731
    meanJ = {n: mean(base, n) for n in CHANGES}
    auroc = {n: sum(s["scores"][n]["open_set_auroc"] for s in base.values()) / len(base) for n in CHANGES}
    qual, choice = choose(meanJ)
    out = {"dev_mean_J_base": {n: round(v, 4) for n, v in meanJ.items()},
           "dev_mean_auroc_base": {n: round(v, 4) for n, v in auroc.items()},
           "qualifying": qual, "variant": choice}
    if traces and dead:
        S = {"none": base, "all": store(base, traces, "+traces"), "dead": store(base, dead, "+deadtraces")}
        jt = {r: {n: mean(S[r], n) for n in CHANGES} for r in S}
        out["dev_mean_J_by_trace_rule"] = {r: {n: round(v, 4) for n, v in jt[r].items()} for r in S}
        c = {r: jt[r][choice] for r in S}
        rule = "none"
        cands = [r for r in ("dead", "all") if c[r] >= c["none"] + TIE]
        if cands:
            best = max(c[r] for r in cands)
            rule = "dead" if "dead" in cands and c["dead"] > best - TIE else "all"
        out["trace_rule"] = rule
        out["trace_rule_J"] = {r: round(v, 4) for r, v in c.items()}
        out["recall@1"] = {k: {r: round(S[r][k]["scores"][choice]["recall@1"], 3) for r in S} for k in OPENRCA}
    print("\n" + json.dumps(out, indent=1))
    return out


traces = {}
if __name__ == "__main__":
    dev()
