import numpy as np

from darius.config import DAY_S, LOG_DIM, METRIC_DIM, STRIDE_S, EngineConfig
from darius.query import QueryWindow, find_matches
from darius.store import Incident, Store

T0 = 1_767_571_200          # Monday 2026-01-05 00:00 UTC


def _unit(rng, n, d):
    x = rng.standard_normal((n, d))
    return (x / np.linalg.norm(x, axis=1, keepdims=True)).astype(np.float32)


def _fill(store, days, rng, every=10 * STRIDE_S):
    for t in range(T0, T0 + days * DAY_S, every):
        store.add_window("api", t, _unit(rng, 1, METRIC_DIM)[0] * 0.3, _unit(rng, 1, LOG_DIM)[0] * 0.3, 1.0)


def test_seal_compact_retention_and_reload(tmp_path):
    rng = np.random.default_rng(0)
    cfg = EngineConfig(retention_days=10)
    st = Store(tmp_path, cfg)
    _fill(st, 9, rng)
    st.seal(T0 + 9 * DAY_S)
    assert st.stats()["segments"] == 9 and st.stats()["hot_windows"] == 0
    before = st.stats()["segment_windows"]
    out = st.compact(T0 + 9 * DAY_S)
    s = st.stats()
    assert out["merged_weeks"] == 1
    assert s["segments"] == 8                      # week of days 0-1 + days 2..8
    assert s["segment_windows"] < before           # normal windows thinned
    st.compact(T0 + 12 * DAY_S)                    # days 2-4 join the same week segment
    kinds = sorted(seg.kind for seg in st.segments["api"])
    assert kinds.count("week") == 1 and kinds.count("day") == 4
    st.compact(T0 + 30 * DAY_S)                    # everything past retention
    assert st.stats()["segments"] == 0

    _fill(st, 2, rng)
    st.seal(T0 + 2 * DAY_S)
    st.checkpoint()
    again = Store(tmp_path, cfg)
    assert again.stats()["segment_windows"] == st.stats()["segment_windows"]


def test_labelled_incident_is_found_with_temporal_query(tmp_path):
    rng = np.random.default_rng(1)
    st = Store(tmp_path, EngineConfig())
    shape = _unit(rng, 3, METRIC_DIM)
    logs = _unit(rng, 3, LOG_DIM)
    for i, t in enumerate(range(T0, T0 + 2 * DAY_S, STRIDE_S)):
        m, l = _unit(rng, 1, METRIC_DIM)[0] * 0.3, np.zeros(LOG_DIM, np.float32)
        st.add_window("api", t, m, l, 1.0)
    inc_t = T0 + 10 * 3600
    for k in range(3):     # incident windows: a distinct 3-step shape
        st.hot["api"].ts.append(inc_t + k * STRIDE_S)
        st.hot["api"].M.append(shape[k]); st.hot["api"].L.append(logs[k]); st.hot["api"].peak.append(8.0)
    st.hot["api"]._seg = None
    st.seal(T0 + DAY_S)
    st.label(Incident("INC-1", "api", inc_t, inc_t + 600, "pool exhaustion"))
    q = [QueryWindow(T0 + DAY_S + 3600, shape[2] + 0.05 * rng.standard_normal(METRIC_DIM).astype(np.float32), logs[2]),
         QueryWindow(T0 + DAY_S + 3570, shape[1], logs[1]),
         QueryWindow(T0 + DAY_S + 3540, shape[0], logs[0])]
    res = find_matches(st, "api", q, EngineConfig(threshold=0.5))
    assert res["matches"][0]["incident"] == "INC-1"
    assert not res["novel"]
