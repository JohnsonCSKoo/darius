"""v0.6: baseline level correction, stored window sizes, history magnitude term, novelty mode."""

import numpy as np
import pytest

from darius.config import DAY_S, LOG_DIM, METRIC_DIM, N_ROLES, STEP_S, STRIDE_S, EngineConfig
from darius.featurize import BASELINE_MODES, StreamingBaseline, robust_z_batch
from darius.query import QueryWindow, find_matches
from darius.store import Incident, Store

T0 = 1_767_571_200          # Monday 2026-01-05 00:00 UTC


def _series(days=3, shift_at_h=None, seed=0):
    rng = np.random.default_rng(seed)
    steps = days * DAY_S // STEP_S
    t = np.arange(steps) * STEP_S
    v = (10 + np.sin(2 * np.pi * t / DAY_S))[:, None] + 0.1 * rng.standard_normal((steps, N_ROLES))
    if shift_at_h is not None:
        v[shift_at_h * 360:, 0] += 5.0           # a restart: cpu settles 5 units higher for good
    return v


@pytest.mark.parametrize("mode", BASELINE_MODES)
def test_streaming_baseline_matches_batch(mode):
    v = _series(days=2, shift_at_h=30)
    batch = robust_z_batch(T0, v, mode)
    sb = StreamingBaseline(mode=mode)
    stream = np.stack([sb.z(T0 + i * STEP_S, v[i]) for i in range(len(v))])
    # (the first hour differs by design: batch self-baselines on the whole hour, streaming on what it has seen)
    np.testing.assert_allclose(stream[360:], batch[360:], atol=1e-5)


def test_shift_mode_absorbs_a_sustained_level_shift_but_not_a_short_fault():
    v = _series(days=3, shift_at_h=40)
    v[60 * 360:60 * 360 + 60, 1] += 5.0          # a 10 minute memory fault later on
    old = robust_z_batch(T0, v, "v05")
    new = robust_z_batch(T0, v, "shift")
    after = slice(45 * 360, 59 * 360)             # 5-19 h after the restart
    assert np.abs(old[after, 0]).mean() > 7       # v0.5: at the clip for the rest of the day
    assert np.abs(new[after, 0]).mean() < 3       # level corrected after 3 shifted hours
    assert np.abs(new[40 * 360:43 * 360, 0]).mean() > 7   # the shift itself still shows
    fault = slice(60 * 360, 60 * 360 + 60)
    assert np.abs(new[fault, 1]).min() >= 7       # a short fault is not absorbed


def test_unknown_baseline_mode_rejected():
    with pytest.raises(ValueError):
        StreamingBaseline(mode="nope")


def test_window_sizes_survive_seal_compact_and_reload(tmp_path):
    rng = np.random.default_rng(0)
    st = Store(tmp_path, EngineConfig())
    n = 0
    for t in range(T0, T0 + 9 * DAY_S, 10 * STRIDE_S):
        v = rng.standard_normal(METRIC_DIM).astype(np.float32)
        st.add_window("api", t, v / np.linalg.norm(v), np.zeros(LOG_DIM, np.float32), 4.0, size=float(1 + n % 7))
        n += 1
    st.seal(T0 + 9 * DAY_S)
    st.compact(T0 + 9 * DAY_S)
    assert any(s.kind == "week" for s in st.segments["api"])
    for seg in st.segments["api"]:
        sz = seg.size(np.arange(len(seg)))
        expect = 1 + ((seg.ts - T0) // (10 * STRIDE_S)) % 7
        np.testing.assert_allclose(sz, expect, rtol=1e-3)
    st.add_window("api", T0 + 9 * DAY_S + 30, np.ones(METRIC_DIM, np.float32) / 16, np.zeros(LOG_DIM, np.float32),
                  1.0, size=2.5)
    st.checkpoint()
    again = Store(tmp_path, EngineConfig())
    assert again.hot["api"].size[-1] == 2.5
    assert np.isfinite(again.segments["api"][0].size(np.arange(3))).all()


def _history_store(tmp_path):
    """One labelled incident (a large memory rise) and, on another service, an unlabelled
    window with the same direction but a twentieth of the size (a memory flicker)."""
    st = Store(tmp_path, EngineConfig())
    rng = np.random.default_rng(1)
    shape = np.zeros((30, N_ROLES), np.float32)
    shape[10:, 1] = np.linspace(0, 1, 20)
    for i in range(400):
        t = T0 + i * STEP_S
        big = 8 * shape[min(max(i - 200, 0), 29)] if 200 <= i < 260 else np.zeros(N_ROLES, np.float32)
        st.add_z("api", t, big + 0.01 * rng.standard_normal(N_ROLES).astype(np.float32))
    from darius.featurize import metric_vector
    from darius.rerank import window_size
    for i in range(29, 400, 3):
        t = T0 + i * STEP_S
        z = st.z_window("api", t)
        m, peak = metric_vector(z)
        st.add_window("api", t, m, np.zeros(LOG_DIM, np.float32), peak, float(window_size(z)))
    st.label(Incident("INC-1", "api", T0 + 200 * STEP_S, T0 + 260 * STEP_S))
    small = shape * 0.4                                  # same direction, much smaller
    for i in range(30):
        st.add_z("web", T0 + 3000 + i * STEP_S, small[i])
    zt = st.z_window("web", T0 + 3000 + 29 * STEP_S)
    m, peak = metric_vector(zt)
    st.add_window("web", T0 + 3000 + 29 * STEP_S, m, np.zeros(LOG_DIM, np.float32), peak, float(window_size(zt)))
    return st, shape


def test_history_magnitude_discounts_a_small_lookalike_in_history(tmp_path):
    from darius.featurize import metric_vector
    from darius.rerank import window_size
    st, shape = _history_store(tmp_path)
    qz = 8 * shape
    m, _ = metric_vector(qz)
    q = [QueryWindow(T0 + DAY_S, m, np.zeros(LOG_DIM, np.float32), z=qz, size=float(window_size(qz)))]
    kw = dict(rerank="none", novelty_gamma=0.0, background_penalty=1.0, magnitude_beta=0.5)
    off = find_matches(st, "api2", q, EngineConfig(history_magnitude="off", **kw))
    size = find_matches(st, "api2", q, EngineConfig(history_magnitude="size", **kw))
    peak = find_matches(st, "api2", q, EngineConfig(history_magnitude="peak", **kw))
    assert off["background_score"] > 0.9                         # the flicker matches by direction alone
    assert size["background_score"] < 0.5 * off["background_score"]
    assert peak["background_score"] < off["background_score"]
    assert size["best_score"] > off["best_score"]                # the real repeat is no longer cancelled
    assert size["matches"][0]["incident"] == "INC-1"


def test_novelty_rank_mode_keeps_the_gate_and_lowers_confidence(tmp_path):
    from darius.featurize import metric_vector
    from darius.rerank import window_size
    st, shape = _history_store(tmp_path)
    qz = 3 * shape                                               # same shape, different size: some novelty
    m, _ = metric_vector(qz)
    q = [QueryWindow(T0 + DAY_S, m, np.zeros(LOG_DIM, np.float32), z=qz, size=float(window_size(qz)))]
    kw = dict(rerank="dtw", background_penalty=0.0)
    off = find_matches(st, "api2", q, EngineConfig(novelty_gamma=0.0, **kw))
    gate = find_matches(st, "api2", q, EngineConfig(novelty_gamma=2.0, novelty_mode="gate", **kw))
    rank = find_matches(st, "api2", q, EngineConfig(novelty_gamma=2.0, novelty_mode="rank", **kw))
    assert off["novelty"] is not None and off["novelty"] > 0
    assert rank["best_score"] == off["best_score"] and rank["confident"] == off["confident"]
    assert abs(gate["best_score"] - (off["best_score"] - 2.0 * off["novelty"])) < 2e-3
    assert abs(rank["confidence"] - gate["best_score"]) < 2e-3
    assert off["confidence"] == off["best_score"]
