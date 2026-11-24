import numpy as np

from darius.rabitq import RaBitQIndex, random_rotation


def _data(n=8000, d=256, seed=0):
    rng = np.random.default_rng(seed)
    c = rng.standard_normal((40, d))
    x = c[rng.integers(40, size=n)] + 0.6 * rng.standard_normal((n, d))
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    q = x[rng.choice(n, 50)] + 0.1 * rng.standard_normal((50, d))
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    return x.astype(np.float32), q.astype(np.float32)


def test_estimator_tracks_true_distance():
    x, q = _data()
    idx, order = RaBitQIndex.build(x, random_rotation(256, 1), nlist=16)
    xs = x[order]
    corr = []
    for v in q[:20]:
        rows, est = idx.estimate(v, nprobe=16)
        true = ((xs[rows] - v) ** 2).sum(1)
        corr.append(np.corrcoef(est, true)[0, 1])
    assert np.mean(corr) > 0.85


def test_rerank_recall_and_size():
    x, q = _data()
    idx, order = RaBitQIndex.build(x, random_rotation(256, 1), nlist=16)
    xs = x[order]
    rec = []
    for v in q:
        truth = set(np.argsort(((xs - v) ** 2).sum(1))[:10])
        rows, _ = idx.search(v, 100, nprobe=16)
        top = rows[np.argsort(((xs[rows] - v) ** 2).sum(1))[:10]]
        rec.append(len(truth & set(top)) / 10)
    assert np.mean(rec) > 0.8
    per_vec = (idx.codes.nbytes + idx.norm.nbytes + idx.ipxo.nbytes) / len(x)
    assert per_vec == 256 / 8 + 4


def test_order_is_a_permutation_grouped_by_list():
    x, _ = _data(n=2000)
    idx, order = RaBitQIndex.build(x, random_rotation(256, 2), nlist=8)
    assert sorted(order.tolist()) == list(range(len(x)))
    assert idx.offsets[0] == 0 and idx.offsets[-1] == len(x)
