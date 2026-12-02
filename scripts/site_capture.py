"""Record what darius answered on real alerts, for the interactive panel on docs/index.html.

    python scripts/site_capture.py C:/projects/darius-data/cache/gaia 16 out.json

Replays the first N days of a cached recording through the engine with the shipped
defaults (same protocol as bench-replay: query 4 min after a fault starts, label it after
it ends, recalibrate daily) and stores every alert's answer, with the z-score window of
the alert and of the incident window it matched. scripts/site_build.py picks from it.
"""
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

from darius.bench import replay as RP
from darius.bench.recordings import GridRecording
from darius.config import ROLES, EngineConfig
from darius.engine import Engine


def main(cache: str, days: float, out: str):
    rec = GridRecording.load(Path(cache))
    captured = {}
    real = Engine.query

    def query(self, service, at=None, top=3, cfg=None):
        res = real(self, service, at=at, top=top, cfg=cfg)
        if res.get("matches"):
            m = res["matches"][0]
            inc = self.store.incidents[m["incident"]]
            za = self.store.z_window(service, res["at"])
            zm = self.store.z_window(m["service"], int(m["matched_at"]))
            captured[(service, at)] = {
                **res, "library": len(self.store.incidents), "match_start": inc.start, "match_end": inc.end,
                "z": None if za is None else np.round(za.T, 2).tolist(),
                "z_match": None if zm is None else np.round(zm.T, 2).tolist()}
        return res

    Engine.query = query
    with tempfile.TemporaryDirectory() as runs:
        R = RP.replay(rec, Path(runs), holdout=None, cfg=EngineConfig(), max_days=days, variants={"default": {}})
    faults = {f.id: f for f in rec.faults}
    rows = []
    for q in R["queries"]:
        c = captured.get((q["service"], q["at"]))
        f = faults.get(q["fault"])
        rows.append({"kind": q["kind"], "fault": q["fault_kind"], "start": f.start if f else None, "alert_at": q["at"],
                     "service": q["service"], "answer": c, "summary": q["results"]["default"]})
    Path(out).write_text(json.dumps({"roles": ROLES, "recording": rec.name, "t0": rec.t0, "days": days,
                                     "slots": rec.notes.get("slots"), "alerts": rows}, default=float))
    print(len(rows), "alerts")


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]), sys.argv[3])
