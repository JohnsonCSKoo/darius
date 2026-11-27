"""v0.7: self-calibrated strictness (novelty_mode "auto"), gap-edge windows, trace roles."""

import numpy as np

from darius.config import LOG_DIM, N_ROLES, STEP_S, EngineConfig
from darius.engine import Engine, calibration_decisions, library_recall
from darius.featurize import metric_vector
from darius.query import QueryWindow, effective_novelty_mode, find_matches
from darius.rerank import window_size
from darius.store import Incident, Store

from test_v06 import T0, _history_store


class _S:
    library_r1 = None


def test_auto_mode_is_strict_until_the_library_proves_itself():
    cfg = EngineConfig(novelty_gamma=2.0, novelty_mode="auto", strict_below=0.7)
    s = _S()
    assert effective_novelty_mode(cfg, s) == "gate"           # unknown: strict
    s.library_r1 = 0.4
    assert effective_novelty_mode(cfg, s) == "gate"
    s.library_r1 = 0.9
    assert effective_novelty_mode(cfg, s) == "rank"
    assert effective_novelty_mode(EngineConfig(novelty_mode="gate"), s) == "gate"


def test_auto_mode_follows_the_store(tmp_path):
    st, shape = _history_store(tmp_path)
    qz = 3 * shape
    m, _ = metric_vector(qz)
    q = [QueryWindow(T0 + 86400, m, np.zeros(LOG_DIM, np.float32), z=qz, size=float(window_size(qz)))]
    kw = dict(rerank="dtw", background_penalty=0.0, novelty_gamma=2.0)
    gate = find_matches(st, "api2", q, EngineConfig(novelty_mode="gate", **kw))
    rank = find_matches(st, "api2", q, EngineConfig(novelty_mode="rank", **kw))
    st.library_r1 = None
    auto = find_matches(st, "api2", q, EngineConfig(novelty_mode="auto", **kw))
    assert auto["best_score"] == gate["best_score"] and auto["novelty_mode"] == "gate"
    st.library_r1 = 0.95
    auto = find_matches(st, "api2", q, EngineConfig(novelty_mode="auto", **kw))
    assert auto["best_score"] == rank["best_score"] and auto["novelty_mode"] == "rank"


def _two_kinds_store(tmp_path, n_each=4):
    """Incidents of two clearly different shapes (cpu rise, memory rise) on two services."""
    st = Store(tmp_path, EngineConfig())
    rng = np.random.default_rng(3)
    shapes = {}
    for role, name in ((0, "cpu"), (1, "memory")):
        s = np.zeros((30, N_ROLES), np.float32)
        s[10:, role] = np.linspace(0, 6, 20)
        shapes[name] = s
    t = T0
    k = 0
    for i in range(n_each):
        for name in ("cpu", "memory"):
            svc = f"svc{k % 2}"
            for j in range(120):
                z = shapes[name][min(max(j - 40, 0), 29)] if 40 <= j < 100 else np.zeros(N_ROLES, np.float32)
                st.add_z(svc, t + j * STEP_S, z + 0.05 * rng.standard_normal(N_ROLES).astype(np.float32))
            for j in range(29, 120, 3):
                ts = t + j * STEP_S
                zw = st.z_window(svc, ts)
                mv, peak = metric_vector(zw)
                st.add_window(svc, ts, mv, np.zeros(LOG_DIM, np.float32), peak, float(window_size(zw)))
            st.label(Incident(f"INC-{k}", svc, t + 40 * STEP_S, t + 100 * STEP_S, title=name))
            t += 13 * 3600                  # beyond the +-6 h exclusion of the neighbours
            k += 1
    return st


def test_library_recall_tells_apart_distinct_kinds(tmp_path):
    st = _two_kinds_store(tmp_path)
    r1, n = library_recall(st, EngineConfig(rerank="dtw"))
    assert n == 8 and r1 == 1.0
    few, n = library_recall(_two_kinds_store(tmp_path / "few", n_each=2), EngineConfig(), n=60)
    assert few is None and n == 4                              # under LOO_MIN_INCIDENTS: unknown


def test_engine_marks_gap_edge_windows_and_skip_drops_them(tmp_path):
    eng = Engine(tmp_path, EngineConfig())
    for i in range(400):
        if 200 <= i < 210:
            continue                                         # 100 s without any data
        eng.ingest_metrics("api", T0 + i * STEP_S, {"cpu": 1.0 + 0.01 * (i % 7), "mem": 2.0})
    edges = eng.store.edges["api"]
    assert edges, "windows over the gap are marked"
    ts = sorted(edges)
    # every window whose 30 steps include a dark step (the 10 missing steps after the 3-step carry: 7)
    assert all(T0 + 203 * STEP_S <= t <= T0 + (209 + 29) * STEP_S for t in ts)
    assert len(ts) == 12
    eng.store.checkpoint()
    assert Store(tmp_path, EngineConfig()).edges["api"] == edges


def test_gap_edges_skip_removes_history_hits_and_calibration_samples(tmp_path):
    st, shape = _history_store(tmp_path)
    web_ts = T0 + 3000 + 29 * STEP_S
    qz = 0.4 * shape
    m, _ = metric_vector(qz)
    q = [QueryWindow(T0 + 86400, m, np.zeros(LOG_DIM, np.float32), z=qz, size=float(window_size(qz)))]
    kw = dict(rerank="none", novelty_gamma=0.0, background_penalty=1.0, history_magnitude="off")
    keep = find_matches(st, "api2", q, EngineConfig(gap_edges="keep", **kw))
    st.edges["web"].add(web_ts)
    skip = find_matches(st, "api2", q, EngineConfig(gap_edges="skip", **kw))
    keep2 = find_matches(st, "api2", q, EngineConfig(gap_edges="keep", **kw))
    assert keep["background_score"] > 0.9 and keep2["background_score"] == keep["background_score"]
    assert skip["background_score"] < keep["background_score"]
    sample = [("web", [QueryWindow(web_ts, m, np.zeros(LOG_DIM, np.float32), z=qz, size=float(window_size(qz)))])]
    assert len(calibration_decisions(st, sample, EngineConfig(gap_edges="keep", **kw))) == 1
    assert calibration_decisions(st, sample, EngineConfig(gap_edges="skip", **kw)) == []


def test_trace_rule_application_and_status():
    from darius.bench.traces import applies_to, status_ok
    assert applies_to("openrca-market-1", "cartservice-0") and not applies_to("openrca-market-1", "node-3")
    assert applies_to("openrca-telecom", "docker_003")
    assert not any(applies_to("openrca-telecom", c) for c in ("os_021", "db_003", "redis_001"))
    assert applies_to("openrca-bank", "Tomcat01") and not applies_to("openrca-bank", "dockerA1")
    assert status_ok("openrca-market-1", "0") and status_ok("openrca-market-1", "200")
    assert status_ok("openrca-market-1", "OK") and status_ok("openrca-market-1", "Ok")
    assert not status_ok("openrca-market-1", "2") and not status_ok("openrca-market-1", "500")
    assert status_ok("openrca-telecom", "True") and not status_ok("openrca-telecom", "False")


def test_trace_window_percentiles():
    from array import array
    from darius.bench.traces import _finalize
    out = {}
    k = array("q", [0, 0, 1, 2, 7, 20])
    d = array("f", [1, 3, 5, 7, 100, 9])
    e = array("b", [0, 1, 0, 0, 0, 1])
    _finalize(out, {"a": (k, d, e)}, 0, 30, True)
    g = out["a"]
    assert np.isnan(g[15, 0])                                   # no span in the trailing 60 s
    assert g[2, 4] == 4 and g[2, 0] == 4.0 and abs(g[2, 3] - 0.25) < 1e-6
    assert g[7, 4] == 2 and g[7, 0] == 53.5                      # steps 2..7: spans 7 and 100
    assert g[20, 4] == 1 and g[20, 3] == 1.0


def test_dense_chain_equals_gathered_chain():
    from darius.segments import ExactSegment
    rng = np.random.default_rng(5)
    from darius.config import METRIC_DIM
    n = 400
    ts = T0 + np.arange(n) * 30
    M = rng.standard_normal((n, METRIC_DIM)).astype(np.float32)
    L = rng.standard_normal((n, LOG_DIM)).astype(np.float32)
    seg = ExactSegment(ts, M, L, np.ones(n, np.float32), incident=np.array([f"I{i // 40}" for i in range(n)], object))
    qms = [rng.standard_normal(METRIC_DIM).astype(np.float32) for _ in range(3)]
    qls = [rng.standard_normal(LOG_DIM).astype(np.float32) for _ in range(3)]
    rows = np.arange(5, n, 1)
    dense = seg.chain(rows, qms, qls, 0.8, 1)                  # >= half the rows: dense path
    seg.M = None                                                # forces the gather path
    seg.vectors = lambda r: (M[r], L[r])
    # same arithmetic per row; BLAS rounds a row's dot product differently by its offset in
    # the matrix (<= 1 float32 ulp), which the gathered path was already subject to
    np.testing.assert_allclose(dense, seg.chain(rows, qms, qls, 0.8, 1), rtol=0, atol=1e-5)


def test_distance_kernel_matches_numpy_bitwise():
    from darius import rabitq
    rng = np.random.default_rng(9)
    n = 10000
    ip = rng.standard_normal(n).astype(np.float32)
    norm = np.abs(rng.standard_normal(n)).astype(np.float16)
    ipxo = rng.uniform(-1e-6, 0.9, n).astype(np.float16)
    qn = 1.7320508
    fast = rabitq.distance_estimate(ip, norm, ipxo, qn)
    nf = norm.astype(np.float32)
    slow = nf * nf + qn * qn - 2 * nf * qn * (ip / np.maximum(ipxo.astype(np.float32), 1e-6))
    assert np.array_equal(fast, slow)
