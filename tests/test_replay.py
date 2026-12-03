import numpy as np

from darius.bench.recordings import GridRecording, to_grid
from darius.bench.replay import Fault, replay, score
from darius.config import N_ROLES, STEP_S


def _recording(days=3, seed=0):
    rng = np.random.default_rng(seed)
    t0 = 1_767_225_600
    steps = days * 86400 // STEP_S
    services = ["a", "b", "c"]
    tt = np.arange(steps) * STEP_S
    faults, grid, logs = [], {}, {}
    for s in services:
        g = (1 + 0.3 * np.sin(2 * np.pi * tt / 86400))[:, None] + 0.05 * rng.standard_normal((steps, N_ROLES))
        grid[s] = g.astype(np.float32)
        idx = np.arange(0, steps, 3, dtype=np.int32)
        logs[s] = (idx, [f"GET /api/{s} 200 took {k % 97} ms" for k in range(len(idx))])
    k = 0
    for day in range(days):
        for j, (s, kind, role) in enumerate([("a", "mem", 1), ("b", "mem", 1), ("c", "cpu", 0), ("a", "cpu", 0)]):
            start = t0 + day * 86400 + 4 * 3600 + j * 5 * 3600 + 600 * day
            i0, i1 = (start - t0) // STEP_S, (start + 900 - t0) // STEP_S
            grid[s][i0:i1, role] += 3.0
            faults.append(Fault(f"F{k}", s, start, start + 900, kind)); k += 1
    return GridRecording("toy", t0, steps, services, faults, grid, logs)


def test_to_grid_holds_values_forward():
    g = to_grid(np.array([0.0, 60.0]), np.array([1.0, 2.0]), 0, 12, hold_s=30)
    assert g[0] == 1 and g[3] == 1 and np.isnan(g[4]) and g[6] == 2 and g[9] == 2 and np.isnan(g[10])
    c = to_grid(np.array([0.0, 10.0, 20.0]), np.array([0.0, 10.0, 30.0]), 0, 4, hold_s=0, counter=True)
    assert c[1] == 1.0 and c[2] == 2.0


def test_replay_end_to_end(tmp_path):
    rec = _recording()
    rec.save(tmp_path / "cache")
    rec = GridRecording.load(tmp_path / "cache")
    full = replay(rec, tmp_path / "out", holdout=None)
    held = replay(rec, tmp_path / "out", holdout="cpu")
    kinds = {q["kind"] for q in full["queries"]}
    assert "repeat" in kinds and "new" in kinds
    assert all(q["kind"] != "repeat" or q["fault_kind"] != "cpu" for q in held["queries"])
    assert full["calibration"], "the threshold must be recalibrated during the replay"
    s = score([full, held])
    m = s["v0.5 default"]
    assert "novelty for ranking only" in s and s["novelty for ranking only"]["repeat_pass"] == s["novelty off"]["repeat_pass"]
    dev = score([full, held], span=(0, 1.5))
    assert dev["v0.5 default"]["repeats"] < m["repeats"]
    assert m["repeats"] > 0 and 0 <= m["recall@1"] <= 1 and m["new"] > 0
    assert "DTW-kNN" in s and (tmp_path / "out" / "toy-all.json").exists()


def test_commonest_types_so_far():
    from darius.bench.replay import commonest
    from darius.store import Incident
    inc = lambda *t: [Incident(str(i), "s", 0, 1, x) for i, x in enumerate(t)]        # noqa: E731
    assert commonest(inc("a", "b", "b", "c", "d")) == ["b", "d", "c"]                 # ties: the most recent first
    assert commonest([]) == []


def test_round_10_replay_measures_listed_types_badges_and_slow_burns(tmp_path):
    from darius.bench.replay import COMMONEST, SLOW_BURN_MIN, VARIANTS_V10
    from darius.config import EngineConfig
    runs = [replay(_recording(days=4), tmp_path, holdout=h, cfg=EngineConfig(second_view="last_hour"), variants=VARIANTS_V10)
            for h in (None, "cpu")]
    s = score(runs)
    a, b = s["default"], s["last-hour view"]
    for k in ("repeat_pass", "new_pass", "open_set_auroc", "background_pass"):
        assert a[k] == b[k], "the view must not move the gate"
    assert 0 <= a["badge_right"] <= a["recall@1"] <= a["recall@3_types"] <= 1 and a["new_badge"] is not None
    assert s[COMMONEST]["recall@3"] == 1.0                      # two types in all
    assert b["second_view"].get("used")
    sb = [q for q in runs[0]["queries"] if q["kind"] == "slowburn"]
    assert sb and not [q for q in runs[1]["queries"] if q["kind"] == "slowburn"]
    for q in sb:
        assert f"last-hour view, {SLOW_BURN_MIN[-1]} min" in q["results"]
        assert q["results"]["last-hour view, 40 min"]["second_view"] != "used"
        assert q["results"]["last-hour view, 40 min"]["top"] == q["results"]["default"]["top"]
    empty = {"kind": "slowburn", "at": sb[0]["at"], "results": {"default": {"top": [], "types": [], "badges": [], "second_view": None}}}
    assert score([{**runs[0], "queries": runs[0]["queries"] + [empty]}, runs[1]]) == s       # an alert with no data at all
    assert all(c["tau"]["default"] == c["tau"]["last-hour view"] for c in runs[0]["calibration"] if c["tau"])
