"""What an alert's answer contains: which incidents carry the confident badge, and a
calibration sample that does not jump."""
import numpy as np

from darius.config import DAY_S, LOG_DIM, METRIC_DIM, STRIDE_S, EngineConfig
from darius.engine import Engine
from darius.notify import annotations, slack_text
from darius.query import QueryWindow, find_matches
from darius.store import Incident, Store

T0 = 1_767_571_200


def _unit(v):
    return (v / np.linalg.norm(v)).astype(np.float32)


def _store(tmp_path, sims, cfg, titles=None, tags=None):
    """One incident per similarity in `sims` to the returned alert window, nothing else in history."""
    rng = np.random.default_rng(5)
    q = _unit(rng.standard_normal(METRIC_DIM))
    st = Store(tmp_path, cfg)
    zero = np.zeros(LOG_DIM, np.float32)
    for i, s in enumerate(sims):
        o = rng.standard_normal(METRIC_DIM); o -= (o @ q) * q
        t = T0 + i * 7200
        for k in range(3):
            st.add_window("svc", t + k * STRIDE_S, _unit(s * q + np.sqrt(1 - s * s) * _unit(o)), zero, 8.0, 1.0)
        st.label(Incident(f"INC-{i}", "svc", t, t + 60, (titles or [f"type {i}"] * 99)[i] if titles else f"type {i}",
                          tags=(tags or {}).get(i, {})))
    now = T0 + 3 * DAY_S
    return st, [QueryWindow(now - k * STRIDE_S, q, zero) for k in range(3)], now


def test_only_an_incident_that_passed_is_confident(tmp_path):
    cfg = EngineConfig(threshold=0.8, history_magnitude="off")
    st, wins, _ = _store(tmp_path, [0.95, 0.5, 0.3], cfg)
    res = find_matches(st, "other", wins, cfg)
    assert [m["incident"] for m in res["matches"]] == ["INC-0", "INC-1", "INC-2"]
    assert [m["confident"] for m in res["matches"]] == [True, False, False]


def test_novelty_term_holds_every_incident_to_the_same_test(tmp_path, monkeypatch):
    import darius.rerank as rerank
    cfg = EngineConfig(threshold=0.4, history_magnitude="off", novelty_mode="gate", novelty_gamma=1.0)
    st, wins, _ = _store(tmp_path, [0.95, 0.6, 0.45], cfg)
    monkeypatch.setattr(rerank, "novelty_term", lambda *a: 0.1)            # every score has to beat 0.4 + 0.1
    res = find_matches(st, "other", wins, cfg)
    assert [m["confident"] for m in res["matches"]] == [True, True, False]
    assert not any(m["confident"] for m in find_matches(st, "other", wins, EngineConfig(threshold=0.9, history_magnitude="off",
                                                                                      novelty_mode="gate", novelty_gamma=1.0))["matches"])


def test_three_past_incidents_one_per_type_are_always_listed(tmp_path):
    cfg = EngineConfig(threshold=5.0, history_magnitude="off")                                  # nothing can pass
    titles = ["Redis  pool exhausted", "redis pool exhausted", "bad deploy", "", "", "disk full"]
    st, wins, _ = _store(tmp_path, [0.95, 0.9, 0.8, 0.7, 0.6, 0.5], cfg, titles, tags={4: {"type": "Bad Deploy"}, 5: {"type": "disk"}})
    res = find_matches(st, "other", wins, cfg)
    assert [m["incident"] for m in res["matches"]] == ["INC-0", "INC-2", "INC-3"]       # INC-1 is INC-0's type
    assert [m["type"] for m in res["matches"]] == ["Redis  pool exhausted", "bad deploy", ""]
    assert not res["confident"] and not any(m["confident"] for m in res["matches"])
    everything = find_matches(st, "other", wins, cfg, top=None)
    assert [m["incident"] for m in everything["matches"]] == ["INC-0", "INC-2", "INC-3", "INC-5"]      # tag beats title
    assert len(find_matches(st, "other", wins, cfg, top=None, distinct=False)["matches"]) == 6


def test_slack_lists_three_with_service_time_url_and_badge():
    m = lambda i, c: {"incident": f"INC-{i}", "title": f"type {i}", "url": f"https://r/{i}", "service": f"s{i}", "score": 0.1,   # noqa: E731
                      "raw_score": 0.9 - i / 10, "matched_at": T0, "confident": c}
    res = {"service": "cart", "background_score": 0.2, "confident": False, "matches": [m(i, False) for i in range(3)]}
    text = slack_text("HighLatency", res)
    for i in range(3):
        assert all(x in text for x in (f"INC-{i}", f"type {i}", f"https://r/{i}", f"s{i}", f"{0.9 - i / 10:.2f}", "2026-01-05 00:00 UTC"))
    assert "none is a confident match" in text and "[confident]" not in text and "new" not in text
    res.update(confident=True, matches=[m(0, False), m(1, True), m(2, False)])
    lines = slack_text("HighLatency", res).splitlines()
    assert [("[confident]" in l) for l in lines if "INC-" in l] == [False, True, False]
    a = annotations(res)
    assert a["darius_match"] == "INC-0" and a["darius_confident"] == "false" and "INC-2 type 2 (0.70)" in a["darius_matches"]
    assert "no labelled incident" in slack_text("x", {"service": "cart", "matches": []})


# ------------------------------------------------------------------ calibration sample
def _history(tmp_path, extra=(), n=400, name="d"):
    """A quiet service with n odd windows; `extra` adds a few more at the given strides."""
    eng = Engine(tmp_path / name, EngineConfig(calibration_samples=100))
    rng = np.random.default_rng(1)
    zero = np.zeros(LOG_DIM, np.float32)
    for svc in ("a", "b"):
        for i in range(n):
            eng.store.add_window(svc, T0 + i * STRIDE_S, _unit(rng.standard_normal(METRIC_DIM)), zero,
                                 1.0 if (i == 77 and svc == "a" and 77 not in extra) else 5.0, 1.0)
    return {(s, w[0].ts) for s, w in eng.calibration_samples()[0]}


def test_one_more_window_changes_at_most_one_calibration_sample(tmp_path):
    a, b = _history(tmp_path, name="x"), _history(tmp_path, extra=(77,), name="y")     # one more odd window
    assert len(a) == len(b) == 100
    assert len(a - b) <= 1, f"{len(a - b)} of 100 samples changed"


def test_calibration_sample_is_the_same_in_another_process(tmp_path):
    import os, subprocess, sys
    code = ("import sys; sys.path.insert(0, 'tests'); from pathlib import Path; import tempfile; from test_answers import _history;"
            "print(sorted(_history(Path(tempfile.mkdtemp()))))")
    out = [subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                          env={**os.environ, "PYTHONHASHSEED": s}).stdout for s in ("1", "2")]
    assert out[0] == out[1] and out[0].count("(") == 100
