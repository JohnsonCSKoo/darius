import math

import numpy as np

from darius.config import DAY_S, N_ROLES, STEP_S, WINDOW_STEPS, EngineConfig
from darius.rerank import (HybridParams, apply_magnitude, blend, decide_and_rank, dtw_distances, euclid_distances,
                           magnitude_factor, window_size, z_window)
from darius.store import Incident, Store

T0 = 1_767_571_200


def _w(rng, n=1):
    return rng.standard_normal((n, WINDOW_STEPS, N_ROLES)).astype(np.float32)


def test_dtw_band0_is_euclidean_and_warping_only_helps():
    rng = np.random.default_rng(0)
    q, W = _w(rng)[0], _w(rng, 50)
    np.testing.assert_allclose(dtw_distances(q, W, band=0), euclid_distances(q, W), rtol=1e-5)
    assert np.all(dtw_distances(q, W, band=3) <= euclid_distances(q, W) + 1e-5)
    assert dtw_distances(q, q[None])[0] == 0
    shifted = np.roll(q, 2, axis=0)[None]
    assert dtw_distances(q, shifted, band=3)[0] < euclid_distances(q, shifted)[0]


def test_blend_extremes_and_tail_untouched():
    order = ["a", "b", "c", "d", "e"]
    dist = {"a": 3.0, "b": 2.0, "c": 1.0}
    assert blend(order, dist, k=3, alpha=1.0, c=1.0) == order                       # darius order only
    assert blend(order, dist, k=3, alpha=0.0, c=1.0) == ["c", "b", "a", "d", "e"]   # reranker order only
    assert blend(order, dist, k=3, alpha=0.5, c=1.0)[3:] == ["d", "e"]              # beyond K unchanged


def test_reranker_never_changes_the_gate():
    raw = {"x": 0.9, "y": 0.6, "z": 0.2}
    plain, d0, _ = decide_and_rank(raw, 0.3, set(raw), HybridParams(penalty=1.0))
    p = HybridParams(penalty=1.0, rerank="euclid", k=3, alpha=0.0)
    order, d1, veto = decide_and_rank(raw, 0.3, set(raw), p, rr={"x": 9.0, "y": 1.0, "z": 5.0}, rr_bg=None)
    assert d0 == d1 and not veto
    assert plain[0] == "x" and order[0] == "y"


def test_ratio_veto():
    raw = {"x": 0.9, "y": 0.6}
    rr = {"x": 4.0, "y": 6.0}
    p = HybridParams(rerank="dtw", k=2, alpha=0.5, ratio_max=1.5)
    assert decide_and_rank(raw, 0.0, set(raw), p, rr, rr_bg=2.0)[2] is True        # 4 / 2 = 2.0 > 1.5
    assert decide_and_rank(raw, 0.0, set(raw), p, rr, rr_bg=3.0)[2] is False       # 4 / 3 < 1.5
    no_veto = HybridParams(rerank="dtw", k=2, ratio_max=math.inf)
    assert decide_and_rank(raw, 0.0, set(raw), no_veto, rr, rr_bg=0.1)[2] is False


def test_rr_only_orders_by_distance():
    order, dec, _ = decide_and_rank({}, 0.0, {"a", "b"}, HybridParams(rr_only=True), rr={"a": 3.0, "b": 1.0})
    assert order == ["b", "a"] and dec == -1.0


def test_magnitude_factor():
    f = magnitude_factor(10.0, np.array([10.0, 20.0, 40.0]), beta=1.0)
    assert abs(f[0] - 1) < 1e-6 and f[0] > f[1] > f[2]
    assert np.all(magnitude_factor(10.0, np.array([1.0, 100.0]), beta=0.0) == 1)
    s = apply_magnitude(np.array([0.8, -0.4]), np.array([0.5, 0.5]))
    assert s[0] == 0.4 and s[1] == -0.4                                             # negatives untouched


def test_window_size_scales_with_z():
    rng = np.random.default_rng(1)
    w = _w(rng)[0]
    assert abs(window_size(2 * w) / window_size(w) - 2) < 1e-4


def test_z_series_roundtrip_across_day_and_seal(tmp_path):
    st = Store(tmp_path, EngineConfig())
    start = T0 + DAY_S - 15 * STEP_S                  # window straddles midnight
    for i in range(40):
        st.add_z("api", start + i * STEP_S, np.full(N_ROLES, i, np.float32))
    end = start + 39 * STEP_S
    w = st.z_window("api", end)
    assert w.shape == (WINDOW_STEPS, N_ROLES) and w[-1, 0] == 39 and w[0, 0] == 10
    st.seal(T0 + 2 * DAY_S)                           # both days flushed to disk
    assert not st.zhot["api"]
    np.testing.assert_allclose(st.z_window("api", end), w)
    assert st.z_window("api", T0 - 10 * DAY_S) is None


def test_label_stores_z_windows_and_sizes(tmp_path):
    rng = np.random.default_rng(2)
    st = Store(tmp_path, EngineConfig())
    for i in range(120):
        t = T0 + i * STEP_S
        st.add_z("api", t, rng.standard_normal(N_ROLES).astype(np.float32) * (5 if i > 60 else 1))
        if i >= 29 and (i + 1) % 3 == 0:
            st.add_window("api", t, np.ones(256, np.float32) / 16, np.zeros(128, np.float32), 1.0)
    n = st.label(Incident("INC-1", "api", T0 + 600, T0 + 900))
    lib = st.library
    assert n > 0 and lib.zwin.shape == (n, WINDOW_STEPS, N_ROLES)
    assert np.all(lib.mnorm > 0)
    st.checkpoint()
    again = Store(tmp_path, EngineConfig())
    np.testing.assert_array_equal(again.library.zwin, lib.zwin)
    assert z_window(np.zeros((5, N_ROLES)), 4) is None    # too short for a window


def test_novelty_term_lowers_decision_by_relative_distance():
    raw = {"x": 0.9, "y": 0.6}
    rr = {"x": 4.0, "y": 2.0}
    base = HybridParams(penalty=0.0, k=2)
    _, d0, _ = decide_and_rank(raw, 0.0, set(raw), base, rr, None, qnorm=8.0)
    _, d1, _ = decide_and_rank(raw, 0.0, set(raw), HybridParams(penalty=0.0, k=2, novelty_gamma=0.5), rr, None, qnorm=8.0)
    assert d0 == 0.9
    assert abs(d1 - (0.9 - 0.5 * 2.0 / 8.0)) < 1e-9          # closest shortlisted incident, relative to |z|
    _, d2, _ = decide_and_rank(raw, 0.0, set(raw), HybridParams(penalty=0.0, k=1, novelty_gamma=0.5), rr, None, 8.0)
    assert abs(d2 - (0.9 - 0.5 * 4.0 / 8.0)) < 1e-9          # shortlist of 1: only x counts
    _, d3, _ = decide_and_rank(raw, 0.0, set(raw), HybridParams(novelty_gamma=0.5), None, None, 8.0)
    assert d3 == 0.9                                          # no distances: no novelty term


def test_novelty_term_in_product_path_without_reranker(tmp_path):
    from darius.query import QueryWindow, find_matches
    rng = np.random.default_rng(3)
    st = Store(tmp_path, EngineConfig())
    for i in range(240):
        t = T0 + i * STEP_S
        st.add_z("api", t, rng.standard_normal(N_ROLES).astype(np.float32) * (6 if 120 <= i < 180 else 1))
        if i >= 29 and (i + 1) % 3 == 0:
            v = rng.standard_normal(256).astype(np.float32)
            st.add_window("api", t, v / np.linalg.norm(v), np.zeros(128, np.float32), 1.0)
    st.label(Incident("INC-1", "api", T0 + 1200, T0 + 1800))
    lib = st.library
    q = [QueryWindow(T0 + DAY_S, lib.M[3].astype(np.float32), np.zeros(128, np.float32),
                     z=lib.zwin[3].astype(np.float32) * 3, size=None)]
    off = find_matches(st, "other", q, EngineConfig(rerank="none", novelty_gamma=0.0, background_penalty=0.0))
    on = find_matches(st, "other", q, EngineConfig(rerank="none", novelty_gamma=1.0, background_penalty=0.0))
    assert off["matches"][0]["incident"] == on["matches"][0]["incident"] == "INC-1"
    assert on["best_score"] < off["best_score"]               # 3x the size: relative mismatch penalised


def test_late_steps_after_flush_merge_with_disk(tmp_path):
    st = Store(tmp_path, EngineConfig())
    day_end = T0 + DAY_S
    for i in range(60):                                        # first 50 steps, then a seal, then 10 late steps
        if i == 50:
            st.seal(day_end + 10)                              # another service crossed midnight
        st.add_z("api", day_end - (60 - i) * STEP_S, np.full(N_ROLES, i, np.float32))
    w = st.z_window("api", day_end - 11 * STEP_S)              # window spans flushed and late steps
    assert w is not None and w[-1, 0] == 49 and w[0, 0] == 20
    st.seal(day_end + DAY_S)
    w2 = st.z_window("api", day_end - STEP_S)
    assert w2[-1, 0] == 59 and w2[0, 0] == 30
