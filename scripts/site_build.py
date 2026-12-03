"""Fill the generated parts of docs/index.html (GitHub Pages) from recorded results.

    python scripts/site_build.py [capture.json]

Between `<!-- gen:NAME -->` and `<!-- /gen:NAME -->` markers it writes
  alerts   six real GAIA alerts with darius's answer   (results/site/alerts.json)
  code     the 256 metric bits stored for the first of them
  results  the replay table                            (results/v10/replay/replay.json, results/aiops2025/replay.json)
  gaia     GAIA's repeats per fault type               (results/v10/replay/runs/gaia-all.json)
Pass a file written by scripts/site_capture.py to re-pick the alerts; without it the
committed results/site/alerts.json is used.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "index.html"
DATA = ROOT / "results" / "site" / "alerts.json"
REPLAY = ROOT / "results" / "v10" / "replay" / "replay.json"
UNSEEN = ROOT / "results" / "aiops2025" / "replay.json"     # no setting was chosen on it
VARIANT, COMMONEST = "default", "3 commonest types so far"
TZ = dt.timezone(dt.timedelta(hours=8))                     # the recording's local time

# (tab label, kind, fault, service, alert time) of the alerts shown; two are mistakes on purpose
PICKS = [
    ("Repeat on another service", "repeat", "memory", "logservice2", "2021-07-12 00:33"),
    ("Faint repeat", "repeat", "file moving", "webservice2", "2021-07-06 08:04"),
    ("First of its kind", "new", "access denied", "dbservice1", "2021-07-13 10:50"),
    ("Harmless change", "lookalike", "normal memory freed", "webservice1", "2021-07-12 02:28"),
    ("False match", "lookalike", "normal memory freed", "mobservice2", "2021-07-07 03:51"),
    ("Unsure repeat", "repeat", "memory", "webservice1", "2021-07-16 11:10"),
]
NAMES = {"memory": "memory fault", "file moving": "file-moving fault", "access denied": "access-denied fault",
         "normal memory freed": "normal memory release"}
PANELS = [("mem", "Memory"), ("cpu", "CPU"), ("rps", "Packets in"), ("p50", "Packets out"),
          ("p95", "Disk traffic"), ("p99", "Disk wait")]
RECORDINGS = [("gaia", "GAIA MicroSS", "62 days"), ("openrca-telecom", "OpenRCA Telecom", "51 days"),
              ("openrca-bank", "OpenRCA Bank", "22 days"),
              ("openrca-market-1", "OpenRCA Market 1", "2 days"),
              ("openrca-market-2", "OpenRCA Market 2", "2 days"),
              ("aiops2025", "AIOps 2025", "Not tuned on, 18 days")]


def when(ts: float) -> str:
    d = dt.datetime.fromtimestamp(ts, TZ)
    return f"{d.day} {d:%b}, {d:%H:%M}"


def pick(capture: Path) -> dict:
    C = json.loads(capture.read_text())
    out = []
    for label, kind, fault, svc, at in PICKS:
        hit = [a for a in C["alerts"] if a["kind"] == kind and a["fault"] == fault and a["service"] == svc
               and dt.datetime.fromtimestamp(a["alert_at"], TZ).strftime("%Y-%m-%d %H:%M") == at]
        assert len(hit) == 1, (label, len(hit))
        a, r = hit[0], hit[0]["answer"]
        assert r["novelty_mode"] == "rank", "the score shown must be best incident - normal history"
        out.append({"label": label, "kind": kind, "fault": fault, "service": svc, "at": a["alert_at"],
                    "match": r["matches"][0], "background": r["background_score"], "score": r["best_score"],
                    "threshold": r["threshold"], "vetoed": r["vetoed"], "known": r["matches"][0]["confident"],
                    "library": r["library"], "z": r["z"], "z_match": r["z_match"]})
    rep = [a for a in C["alerts"] if a["kind"] == "repeat"]
    look = [a for a in C["alerts"] if a["kind"] == "lookalike"]
    known = lambda a: bool(a["answer"]) and a["answer"]["matches"][0]["confident"]          # noqa: E731
    right = [a for a in rep if known(a) and a["answer"]["matches"][0]["title"] == a["fault"]]
    return {"source": "scripts/site_capture.py on GAIA, first %g days, shipped defaults" % C["days"],
            "roles": C["roles"], "repeats": len(rep), "repeats_right": len(right),
            "repeats_called_known": sum(map(known, rep)), "lookalikes": len(look),
            "lookalikes_called_known": sum(map(known, look)), "alerts": out}


# ------------------------------------------------------------------ markup
def spark(z, z_match, role: int, name: str) -> str:
    def line(row):
        n = len(row) - 1
        return " ".join(f"{i * 120 / n:.1f},{30 - 3.25 * max(-8, min(8, v)):.1f}" for i, v in enumerate(row))
    return (f'<div class="spark"><svg viewBox="0 0 120 60" preserveAspectRatio="none" aria-hidden="true">'
            f'<path class="zero" d="M0 30H120"/><polyline class="past" points="{line(z_match[role])}"/>'
            f'<polyline class="now" points="{line(z[role])}"/></svg><span>{name}</span></div>')


def signed(x: float, nd: int = 3) -> str:
    return f"{x:+.{nd}f}".replace("-", "−")


def alerts_html(D: dict) -> str:
    idx = {r: i for i, r in enumerate(D["roles"])}
    tabs, panels = [], []
    for k, a in enumerate(D["alerts"], 1):
        tabs.append(f'          <input type="radio" name="alert" id="a{k}"{" checked" if k == 1 else ""}>'
                    f'<label for="a{k}">{html.escape(a["label"])}</label>')
        m = a["match"]
        truth = NAMES[a["fault"]]
        same = a["kind"] == "repeat" and a["fault"] == m["title"]
        said = f'Most similar: {NAMES[m["title"]]}'
        detail = f'{m["service"]}, {when(m["matched_at"])}, {"confident" if a["known"] else "not confident"}'
        # listing an incident is never a claim; the badge is
        right = same or (a["kind"] != "repeat" and not a["known"])
        verdict = ("Right" if a["known"] else "Right incident, but unsure") if same else             ("Right to be unsure" if right else "Wrong")
        note = {"repeat": f"A repeated {truth}", "new": f"The first {truth}",
                "lookalike": "A harmless memory release"}[a["kind"]]
        best = a["score"] + a["background"]
        past = f'{NAMES[m["title"]]} on {m["service"]}, {when(m["matched_at"])}'
        icon = ('<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3.2 3.2L13 5"/></svg>' if right else
                '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg>')
        sparks = "".join(spark(a["z"], a["z_match"], idx[r], n) for r, n in PANELS)
        panels.append(f'''        <div class="alert" data-a="{k}">
          <p class="alert-head"><span>{a["service"]}, {when(a["at"])}</span></p>
          <div class="sparks" role="img" aria-label="Six metrics over the five minutes before the alert on {a["service"]}, drawn over the first match, a {past}">{sparks}</div>
          <p class="answer"><strong>{said}</strong><span>{detail}</span></p>
          <dl class="readout">
            <div><dt>Best incident</dt><dd class="measure">{best:.3f}</dd></div>
            <div><dt>Normal history</dt><dd class="measure">{a["background"]:.3f}</dd></div>
            <div><dt>Score</dt><dd class="measure">{signed(a["score"])}</dd></div>
            <div><dt>Threshold</dt><dd class="measure">{signed(a["threshold"])}</dd></div>
          </dl>
          <p class="truth truth--{"right" if right else "wrong"}">{icon}<span><strong>{verdict}.</strong> {note}.</span></p>
        </div>''')
    return "\n".join(['        <fieldset class="seg">', '          <legend class="visually-hidden">Alert</legend>', *tabs,
                      "        </fieldset>", *panels])


def code_html(D: dict) -> str:
    """The sign bits darius stores for the first alert's metric vector, as 16 x 16 cells."""
    from darius.config import METRIC_DIM, EngineConfig
    from darius.featurize import metric_vector
    from darius.rabitq import random_rotation
    v, _ = metric_vector(np.asarray(D["alerts"][0]["z"], np.float32).T)
    bits = (random_rotation(METRIC_DIM, EngineConfig().seed) @ v) > 0
    d = "".join(f"M{(i % 32) * 6} {(i // 32) * 6}h5v5h-5z" for i in np.flatnonzero(bits))
    off = "".join(f"M{(i % 32) * 6} {(i // 32) * 6}h5v5h-5z" for i in np.flatnonzero(~bits))
    return f'            <path class="bit-off" d="{off}"/><path class="bit-on" d="{d}"/>'


def results_html() -> str:
    S = {**json.loads(REPLAY.read_text()), **json.loads(UNSEEN.read_text())}
    rows = []
    for key, name, span in RECORDINGS:
        s = S[key]
        m = s["scores"][VARIANT]
        kinds = {k for k in s["faults"] if k != "normal memory freed"}
        count = lambda v, n: f"{round(v * n):,} of {n:,}"                                    # noqa: E731
        common = s["scores"][COMMONEST]["recall@3"]
        cells = [("First match is the right type", m["recall@1"], count(m["recall@1"], m["repeats"]), "ok"),
                 ("Right type is in the list of three", m["recall@3_types"], f"3 commonest: {100 * common:.0f}%", "ok"),
                 ("First match is right and confident", m["badge_right"], count(m["badge_right"], m["repeats"]), "ok"),
                 ("New faults marked confident", m["new_badge"], count(m["new_badge"], m["new"]), "bad")]
        tds = "".join(f'<td data-label="{lab}"><span class="bar bar--{c}" style="--v:{v:.4f}"></span>'
                      f'<span class="measure">{100 * v:.0f}<small>%</small></span>'
                      f'<span class="of">{of}</span></td>' for lab, v, of, c in cells)
        rows.append(f'            <tr><th scope="row">{name}<span>{span}, {len(kinds)} fault types</span></th>{tds}</tr>')
    return "\n".join(rows)


def gaia_html() -> str:
    """GAIA is mostly one fault type; say how each type does."""
    R = json.loads((REPLAY.parent / "runs" / "gaia-all.json").read_text())
    got = {}
    for q in R["queries"]:
        r = q["results"][VARIANT]
        if q["kind"] == "repeat" and (r["top"] or r["decision"] != 0.0):
            n, ok = got.get(q["fault_kind"], (0, 0))
            got[q["fault_kind"]] = (n + 1, ok + (r["types"][:1] == [q["fault_kind"]] and r["badges"][:1] == [True]))
    pct = {k: round(100 * ok / n) for k, (n, ok) in got.items()}
    share = round(100 * got["memory"][0] / sum(n for n, _ in got.values()))
    return (f'        <p>{share}% of GAIA’s repeats are memory faults. Their first match is right and confident {pct["memory"]}% of the time. '
            f'For the other two types it is {pct["file moving"]}% and {pct["access denied"]}%.</p>')


def inject(page: str, name: str, body: str) -> str:
    pat = re.compile(rf"(<!-- gen:{name} -->\n).*?([ \t]*<!-- /gen:{name} -->)", re.S)
    assert len(pat.findall(page)) == 1, name
    return pat.sub(lambda m: m.group(1) + body + "\n" + m.group(2), page)


def main():
    if len(sys.argv) > 1:
        DATA.parent.mkdir(parents=True, exist_ok=True)
        DATA.write_text(json.dumps(pick(Path(sys.argv[1])), indent=None), encoding="utf-8", newline="\n")
    D = json.loads(DATA.read_text(encoding="utf-8"))
    page = PAGE.read_text(encoding="utf-8")
    page = inject(page, "alerts", alerts_html(D))
    page = inject(page, "code", code_html(D))
    page = inject(page, "results", results_html())
    page = inject(page, "gaia", gaia_html())
    PAGE.write_text(page, encoding="utf-8", newline="\n")
    print({k: D[k] for k in D if k not in ("alerts", "roles")})


if __name__ == "__main__":
    main()
