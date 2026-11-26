import numpy as np

from darius.config import N_ROLES, STEP_S
from darius.featurize import (LogTemplater, StreamingBaseline, StreamingLogVectorizer, metric_vector,
                              metric_vectors, robust_z_batch)


def _series(hours=30, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(hours * 360)
    base = 100 + 30 * np.sin(2 * np.pi * t / 8640)
    x = base[:, None] * (1 + 0.05 * rng.standard_normal((len(t), N_ROLES)))
    return x


def test_streaming_baseline_matches_batch_after_first_hour():
    x = _series()
    ts0 = 1_767_571_200
    zb = robust_z_batch(ts0, x)
    sb = StreamingBaseline()
    zs = np.stack([sb.z(ts0 + i * STEP_S, x[i]) for i in range(len(x))])
    np.testing.assert_allclose(zs[360:], zb[360:], rtol=1e-4, atol=1e-4)


def test_missing_role_is_zero():
    x = _series(hours=3)
    x[:, 2] = np.nan
    z = robust_z_batch(1_767_571_200, x)
    assert np.all(z[:, 2] == 0)


def test_vectors_are_unit_and_scale_invariant():
    x = _series(hours=30)
    z = robust_z_batch(1_767_571_200, x)
    z2 = z.copy()
    z2[9000:9030, [0, 5]] = 8.0
    loud, peak = metric_vector(z2[9000:9030])
    z3 = z.copy()
    z3[9000:9030, [0, 5]] = 4.0
    half, _ = metric_vector(z3[9000:9030])
    assert abs(np.linalg.norm(loud) - 1) < 1e-5
    assert float(loud @ half) > 0.9          # same shape at half the size still matches
    assert peak == 8.0
    v, p = metric_vectors(z, np.array([29, 32, 35]))
    assert v.shape == (3, 256) and np.all(np.linalg.norm(v, axis=1) <= 1 + 1e-6)


def test_templates_ignore_hosts_ips_numbers():
    t = LogTemplater()
    a = t.template_id("Timeout waiting for connection from pool redis-main after 2500 ms host=web-12 10.0.3.4")
    b = t.template_id("Timeout waiting for connection from pool redis-main after 31000 ms host=pod-7 10.9.1.200")
    c = t.template_id("Circuit breaker OPEN for pg-orders")
    assert a == b != c


def test_log_vector_down_weights_routine_templates():
    lv = StreamingLogVectorizer()
    for _ in range(200):
        lv.vector({1: 5, 2: 3})                 # routine templates in every window
    routine = lv.vector({1: 5, 2: 3}, update=False)
    fault = lv.vector({1: 5, 2: 3, 9: 20}, update=False)
    other_fault = lv.vector({1: 6, 2: 2, 9: 12}, update=False)
    assert float(fault @ other_fault) > 0.95   # the rare template dominates
    assert float(fault @ routine) < 0.2


def test_baseline_ignores_missing_hours():
    """A scrape gap must not become a baseline near 0 (values after it would z-score at
    the clip). Streaming and batch must agree on it."""
    import numpy as np
    from darius.featurize import StreamingBaseline, robust_z_batch
    rng = np.random.default_rng(1)
    T = 8640 * 2
    v = 50 + rng.standard_normal((T, 8))
    v[3600:3600 + 4 * 360] = np.nan                   # four missing hours on day 1
    zb = robust_z_batch(0, v)
    sb = StreamingBaseline()
    zs = np.stack([sb.z(i * 10, v[i]) for i in range(T)])
    assert np.allclose(zb[360:], zs[360:], atol=1e-5)   # the first hour self-baselines differently by design
    after = zb[8640 + 3600: 8640 + 3600 + 4 * 360]   # same hours next day: baseline must skip the gap
    assert np.abs(after).max() < 6 and np.abs(after).mean() < 1.5
