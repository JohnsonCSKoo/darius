"""v0.9: background contrast against the alert's own service, DTW on live roles, the
all-or-nothing trace rule."""

import numpy as np

from darius.config import LOG_DIM, N_ROLES, EngineConfig
from darius.featurize import metric_vector
from darius.query import QueryWindow, find_matches
from darius.rerank import live_mask, window_size

from test_v06 import T0, _history_store


def _q(z):
    m, _ = metric_vector(z)
    return [QueryWindow(T0 + 86400, m, np.zeros(LOG_DIM, np.float32), z=z, size=float(window_size(z)))]


def test_background_own_service_ignores_other_services(tmp_path):
    st, shape = _history_store(tmp_path)
    kw = dict(rerank="none", novelty_gamma=0.0, background_penalty=1.0, history_magnitude="off")
    every = find_matches(st, "api2", _q(0.4 * shape), EngineConfig(bg_scope="all", **kw))
    own = find_matches(st, "api2", _q(0.4 * shape), EngineConfig(bg_scope="own", **kw))
    assert every["background_score"] > 0.9            # the "web" flicker
    assert own["background_score"] == 0.0              # api2 has no unlabelled history of its own
    assert own["matches"] and own["matches"][0]["score"] > every["matches"][0]["score"]


def test_dtw_on_live_roles_drops_dead_roles(tmp_path):
    st, shape = _history_store(tmp_path)
    qz = 8 * shape                                     # memory only: one live role
    assert live_mask(qz).sum() == 1
    kw = dict(rerank="dtw", novelty_gamma=0.0, background_penalty=0.0, rerank_ratio_max=1.25)
    every = find_matches(st, "api2", _q(qz), EngineConfig(dtw_roles="all", **kw))
    live = find_matches(st, "api2", _q(qz), EngineConfig(dtw_roles="live", **kw))
    # the stored windows carry 0.01 noise on every role; on the live role alone they are closer
    assert live["matches"][0]["rerank_distance"] < every["matches"][0]["rerank_distance"]
    assert live["history_distance"] <= every["history_distance"]     # nearest is the flicker: 0 off-role
    full = np.zeros((30, N_ROLES), np.float32) + 0.5   # every role live: the option changes nothing
    a = find_matches(st, "api2", _q(full), EngineConfig(dtw_roles="all", **kw))
    b = find_matches(st, "api2", _q(full), EngineConfig(dtw_roles="live", **kw))
    assert a["history_distance"] == b["history_distance"]


def test_all_or_nothing_trace_slots():
    from darius.bench.traces import slots_for
    assert slots_for("all", []) == {"p50", "p95", "p99", "error_rate"}
    assert slots_for("dead", ["p99", "error_rate"]) == {"p99", "error_rate"}
    assert slots_for("aon", ["p99", "error_rate"]) == {"p50", "p95", "p99", "error_rate"}
    assert slots_for("aon", ["error_rate"]) == {"error_rate"}      # no dead latency slot: proxies stay
    assert slots_for("aon", []) == set()
