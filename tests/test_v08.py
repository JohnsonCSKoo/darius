"""v0.8: ratio veto by live roles and scope, strictness hysteresis, dead-slot trace rule."""

import numpy as np

from darius.config import LOG_DIM, N_ROLES, STEP_S, EngineConfig
from darius.featurize import metric_vector
from darius.query import QueryWindow, effective_novelty_mode, find_matches, veto_ratio
from darius.rerank import live_roles, window_size

from test_v06 import T0, _history_store


class _S:
    library_r1 = None
    library_r1_history: list = []


def _mode(hist, band=0.05):
    s = _S()
    s.library_r1_history = list(hist)
    s.library_r1 = hist[-1] if hist else None
    return effective_novelty_mode(EngineConfig(novelty_mode="auto", strict_below=0.7, strict_band=band), s)


def test_hysteresis_keeps_the_mode_inside_the_band():
    assert _mode([]) == "gate" and _mode([None]) == "gate"
    assert _mode([0.72]) == "gate"                      # never relaxed yet: stays strict in the band
    assert _mode([0.76]) == "rank"
    assert _mode([0.76, 0.66]) == "rank"                # in the band: keeps "rank"
    assert _mode([0.76, 0.66, 0.64]) == "gate"
    assert _mode([0.76, 0.66, 0.64, 0.74]) == "gate"
    assert _mode([0.76, None]) == "gate"                # unknown again: strict
    # band 0 is v0.7: the latest value decides
    assert _mode([0.76, 0.69], band=0.0) == "gate" and _mode([0.5, 0.70], band=0.0) == "rank"


def test_live_roles_and_veto_ratio():
    z = np.zeros((30, N_ROLES), np.float32)
    assert live_roles(z) == 0 and live_roles(None) == 0
    z[5, 0] = 1.0
    z[:, 1] = 0.02
    z[:, 2] = 0.005                                      # below LIVE_EPS: not live
    assert live_roles(z) == 2
    base = EngineConfig(rerank_ratio_max=1.25, veto_live="fixed")
    assert veto_ratio(base, 2) == 1.25
    scaled = EngineConfig(rerank_ratio_max=1.25, veto_live="scaled")
    assert abs(veto_ratio(scaled, 2) - 2.5) < 1e-9 and abs(veto_ratio(scaled, 8) - 1.25) < 1e-9
    assert veto_ratio(scaled, 0) == veto_ratio(scaled, 1)
    off = EngineConfig(rerank_ratio_max=1.25, veto_live="off_below", veto_min_live=4)
    assert veto_ratio(off, 3) == float("inf") and veto_ratio(off, 4) == 1.25


def test_veto_scope_own_ignores_other_services_history(tmp_path):
    st, shape = _history_store(tmp_path)
    qz = 0.4 * shape                                     # the "web" flicker's shape and size
    m, _ = metric_vector(qz)
    q = [QueryWindow(T0 + 86400, m, np.zeros(LOG_DIM, np.float32), z=qz, size=float(window_size(qz)))]
    kw = dict(rerank="dtw", novelty_gamma=0.0, background_penalty=0.0, rerank_ratio_max=1.25)
    every = find_matches(st, "api2", q, EngineConfig(veto_scope="all", **kw))
    own = find_matches(st, "api2", q, EngineConfig(veto_scope="own", **kw))
    assert every["history_distance"] is not None and every["vetoed"]
    assert own["history_distance"] is None and not own["vetoed"]      # api2 has no history of its own
    assert own["live_roles"] == 1


def test_dead_slots_rule():
    from darius.bench.recordings import Fault, GridRecording
    from darius.bench.traces import dead_slots
    n = 8640 * 2                                         # two days of 10 s steps
    t0 = 1_600_000_000 - 1_600_000_000 % 86400
    g = np.full((n, N_ROLES), np.nan, np.float32)
    rng = np.random.default_rng(0)
    g[:, 0] = rng.random(n)                              # cpu live
    g[:, 3] = rng.random(n)                              # p50 live
    g[:, 4] = 5.0                                        # p95 constant
    g[100:200, 4] = 9.0                                  # ... except within an hour of a fault
    g[:, 5] = np.where(np.arange(n) < 8640, 1.0, rng.random(n))   # p99 constant on day 1 only
    g[::20, 6] = 0.5                                     # error_rate finite on 5% of steps: missing
    f = Fault("F1", "svc", t0 + 150 * STEP_S, t0 + 160 * STEP_S, "x", False)
    rec = GridRecording("r", t0, n, ["svc"], [f], {"svc": g})
    assert dead_slots(rec, "svc") == ["p95", "p99", "error_rate"]
    assert dead_slots(rec, "absent") == ["p50", "p95", "p99", "error_rate"]
