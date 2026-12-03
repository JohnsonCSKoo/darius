"""State that must survive a restart, and importing alert history."""
import json

import numpy as np
import pytest

from darius.cli import main
from darius.engine import Engine
from darius.featurize import StreamingBaseline
from darius.store import Incident
from test_replay import _recording


def _feed(eng, rec, a=0.0, b=1e9):
    eng._recalibrate_async = lambda: None
    for ts, svc, samples, lines in rec.stream():
        if a <= ts - rec.t0 < b:
            eng.ingest_batch(svc, samples, lines)


# ------------------------------------------------------------------ learned baselines
@pytest.mark.parametrize("cut", [3 * 360, 50 * 360 + 123])           # at an hour edge, in the middle of an hour
def test_a_restored_baseline_continues_exactly(cut):
    rng = np.random.default_rng(2)
    v = 50 + 5 * np.sin(np.arange(80 * 360) * 2 * np.pi / 8640)[:, None] + rng.standard_normal((80 * 360, 8))
    v[30000:31000, 2] = np.nan
    whole, first = StreamingBaseline(mode="shift"), StreamingBaseline(mode="shift")
    z = np.stack([whole.z(i * 10, x) for i, x in enumerate(v)])
    for i in range(cut):
        first.z(i * 10, v[i])
    second = StreamingBaseline(mode="shift")
    second.restore(first.state())
    assert np.array_equal(z[cut:], np.stack([second.z(i * 10, v[i]) for i in range(cut, len(v))]))
    other = StreamingBaseline(mode="between")                  # learned hours fit every mode, deviations do not
    other.restore(first.state())
    assert other.stats.keys() == first.stats.keys() and not other.devs


def test_baselines_survive_a_restart(tmp_path):
    rec, cut = _recording(days=3), 2.02 * 86400
    eng = Engine(tmp_path / "d")
    _feed(eng, rec, b=cut)
    before = {s: dict(st.baseline.stats) for s, st in eng.state.items()}
    assert all(len(v) >= 47 for v in before.values())
    eng.save(); eng.close()
    again = Engine(tmp_path / "d")
    again.save(); again.close()                                 # a restart that sees no data must not drop them either
    again = Engine(tmp_path / "d")
    _feed(again, rec, a=cut)
    for s, old in before.items():
        new = again.state[s].baseline.stats
        assert all(np.array_equal(new[h][k], old[h][k], equal_nan=True) for h in old for k in (0, 1))
    again.close()


def test_data_directory_without_or_with_damaged_baselines_opens(tmp_path):
    eng = Engine(tmp_path / "d")
    _feed(eng, _recording(days=2))
    eng.save(); eng.close()
    f = tmp_path / "d" / "baselines.npz"
    assert f.exists() and not list((tmp_path / "d").glob("*.tmp*"))
    f.unlink()                                                  # written by an older version
    old = Engine(tmp_path / "d"); _feed(old, _recording(days=1)); old.close()
    f.write_bytes(b"not a zip file")                            # damaged: start fresh, do not refuse to start
    bad = Engine(tmp_path / "d"); _feed(bad, _recording(days=1)); bad.save(); bad.close()
    assert Engine(tmp_path / "d")._saved_baselines


# ------------------------------------------------------------------ import-alerts
def _alert(start, end, fingerprint="f00d", name="HighMemory", **labels):
    d = {"labels": {"alertname": name, "service": "a", **labels}, "startsAt": start, "endsAt": end,
         "generatorURL": "http://prom/x"}
    return {**d, "fingerprint": fingerprint} if fingerprint else d


OCC = [("2026-01-06T11:00:00Z", "2026-01-06T11:20:00Z"), ("2026-01-07T11:00:00Z", "2026-01-07T11:20:00Z"),
       ("2026-01-08T11:00:00Z", "2026-01-08T11:20:00Z")]


@pytest.mark.parametrize("fingerprint", ["f00d", None])
def test_import_keeps_every_occurrence_of_a_recurring_alert(tmp_path, fingerprint):
    f = tmp_path / "alerts.json"
    f.write_text(json.dumps([_alert(a, b, fingerprint) for a, b in OCC]))
    for _ in range(2):                                          # importing twice adds nothing
        main(["import-alerts", "--data", str(tmp_path / "d"), str(f)])
        incs = Engine(tmp_path / "d").store.incidents
        assert len(incs) == 3 and len({i.start for i in incs.values()}) == 3
    f.write_text(json.dumps([_alert(*OCC[2], fingerprint), _alert(*OCC[0], fingerprint)]))     # another export, other order
    main(["import-alerts", "--data", str(tmp_path / "d"), str(f)])
    assert len({i.start for i in Engine(tmp_path / "d").store.incidents.values()}) == len(Engine(tmp_path / "d").store.incidents) == 3


def test_import_does_not_duplicate_an_occurrence_stored_by_an_older_version(tmp_path):
    f = tmp_path / "alerts.json"
    f.write_text(json.dumps([_alert(a, b) for a, b in OCC]))
    start = 1767870000                                          # OCC[2], stored under the bare fingerprint
    eng = Engine(tmp_path / "d"); eng.label(Incident("f00d", "a", start, start + 1200, "HighMemory"), calibrate=False); eng.close()
    main(["import-alerts", "--data", str(tmp_path / "d"), str(f)])
    incs = Engine(tmp_path / "d").store.incidents
    assert sorted(i.start for i in incs.values()) == [start - 2 * 86400, start - 86400, start]
