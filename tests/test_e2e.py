"""HTTP end to end: stream a fleet, label the first fault, alert on its repeat."""

import random

import numpy as np
from fastapi.testclient import TestClient

from darius.config import ROLES
from darius.server import create_app
from darius.sim import STEPS_PER_DAY, _apply, _event_logs, simulate


def _scenario():
    ds = simulate(days=3, n_services=2, per_type=0, seed=5)
    svc = ds.services[0]
    rng, r = np.random.default_rng(1), random.Random(1)
    events = []
    for k, start in enumerate((int(1.4 * STEPS_PER_DAY), int(2.5 * STEPS_PER_DAY))):
        ctx = {"dep": "redis-main" if k == 0 else "pg-orders", "host": f"web-{k}", "pod": f"{svc}-abcdef12-x2k4p",
               "ip": f"10.0.{k}.9", "cls": "Cart", "variant": "A", "mag": 1.0 + 0.3 * k}
        _apply("pool_exhaustion", ds.metrics[svc], start, start + 180, ctx, rng, {})
        ds.logs[svc].extend(_event_logs("pool_exhaustion", svc, start, start + 180, ctx, r, rng))
        events.append((start, start + 180))
    ds.logs[svc].sort(key=lambda x: x[0])
    return ds, svc, events


def _post_range(client, ds, a, b):
    for s in ds.services:
        samples = [{"ts": ds.step_ts(i), "values": dict(zip(ROLES, ds.metrics[s][i].tolist()))} for i in range(a, b)]
        lines = [{"ts": ds.step_ts(st), "line": ln} for st, ln in ds.logs[s] if a <= st < b]
        r = client.post("/v1/ingest", json={"service": s, "samples": samples, "lines": lines})
        assert r.status_code == 200


def test_alert_on_repeat_links_first_incident(tmp_path):
    ds, svc, events = _scenario()
    app = create_app(str(tmp_path))
    with TestClient(app) as client:
        (s1, e1), (s2, e2) = events
        alert_step = s2 + 30                     # 5 minutes into the repeat
        chunk = 360
        for a in range(0, alert_step + 1, chunk):
            _post_range(client, ds, a, min(a + chunk, alert_step + 1))
            if a <= e1 + 60 < a + chunk:
                r = client.post("/v1/incidents", json={"id": "INC-1", "service": svc, "start": ds.step_ts(s1),
                                                       "end": ds.step_ts(e1), "title": "Redis pool exhaustion",
                                                       "url": "https://runbooks.example/pool"})
                assert r.status_code == 200
        res = client.post("/v1/alertmanager", json={"alerts": [
            {"status": "firing", "labels": {"alertname": "HighLatency", "service": svc}}]}).json()
        top = res["enriched"][0]
        assert top["result"]["matches"][0]["incident"] == "INC-1"
        assert top["result"]["matches"][0]["score"] > 0.5
        assert "INC-1" in top["slack"]
        assert client.get("/v1/stats").json()["incidents"] == 1


def test_separate_metrics_and_logs_requests_land_in_the_same_steps(tmp_path):
    app = create_app(str(tmp_path))
    eng = app.state.engine
    with TestClient(app) as client:
        t0 = 1_767_571_200
        samples = [{"ts": t0 + 10 * i, "values": {"cpu": 0.5, "p99": 100.0}} for i in range(60)]
        client.post("/v1/metrics", json={"service": "api", "samples": samples[:30]})
        client.post("/v1/logs", json={"service": "api", "lines": [{"ts": t0 + 285, "line": "boom 1"}]})
        client.post("/v1/metrics", json={"service": "api", "samples": samples[30:]})
        st = eng.state["api"]
        assert st.late_dropped == 0
        assert sum(sum(c.values()) for c in st.log_steps) == 1


def test_self_calibration_sets_threshold(tmp_path):
    ds, svc, events = _scenario()
    app = create_app(str(tmp_path))
    with TestClient(app) as client:
        (s1, e1), _ = events
        for a in range(0, 2 * 8640, 720):
            _post_range(client, ds, a, a + 720)
        client.post("/v1/incidents", json={"id": "INC-1", "service": svc, "start": ds.step_ts(s1),
                                           "end": ds.step_ts(e1)})
        cal = client.post("/v1/admin/calibrate").json()
        assert cal["source"] == "self-calibrated" and cal["samples"] >= 30
        assert client.get("/v1/stats").json()["calibration"]["threshold"] == cal["threshold"]
        assert app.state.engine.cfg.threshold == cal["threshold"]


def test_hybrid_rerank_and_veto_end_to_end(tmp_path):
    from darius.config import EngineConfig
    ds, svc, events = _scenario()
    for cfg, expect_novel in ((EngineConfig(rerank="euclid", rerank_k=5, rerank_alpha=0.5, threshold=-1.0, auto_threshold=False), False),
                              (EngineConfig(rerank="dtw", rerank_k=5, rerank_ratio_max=0.0, threshold=-1.0, auto_threshold=False), True)):
        d = tmp_path / cfg.rerank
        app = create_app(str(d), cfg=cfg)
        with TestClient(app) as client:
            (s1, e1), (s2, e2) = events
            alert_step = s2 + 30
            for a in range(0, alert_step + 1, 360):
                _post_range(client, ds, a, min(a + 360, alert_step + 1))
                if a <= e1 + 60 < a + 360:
                    client.post("/v1/incidents", json={"id": "INC-1", "service": svc, "start": ds.step_ts(s1),
                                                       "end": ds.step_ts(e1)})
            res = client.post("/v1/query", json={"service": svc}).json()
            assert res["rerank"] == cfg.rerank
            assert res["matches"][0]["incident"] == "INC-1"
            assert "rerank_distance" in res["matches"][0]
            assert res["novel"] is expect_novel and res["vetoed"] is expect_novel
            assert app.state.engine.store.stats()["library_ram_bytes_per_window"] > 1500


def test_calibration_scores_windows_like_live_alerts(tmp_path):
    """Calibration samples must carry the raw z window and size, or the reranker, novelty
    and magnitude terms silently drop out of the threshold (a v0.3 bug)."""
    import numpy as np
    ds, svc, events = _scenario()
    app = create_app(str(tmp_path))
    with TestClient(app) as client:
        for a in range(0, 2 * 8640, 720):
            _post_range(client, ds, a, a + 720)
        samples = app.state.engine._normal_samples(10, np.random.default_rng(0), anomalous=False)
        assert samples
        for _, wins in samples:
            assert wins[0].z is not None and wins[0].z.shape == (30, 8)
            assert wins[0].size is not None and wins[0].size > 0


def test_calibration_threshold_is_a_quantile_of_decisions(tmp_path, monkeypatch):
    """The gate compares the decision (contrast + magnitude + novelty) with tau, so tau must
    be computed from decisions, not from the top match's contrast score (a v0.4 bug)."""
    import numpy as np
    import darius.engine as engine_mod
    from darius.rerank import VETO_DROP
    ds, svc, events = _scenario()
    app = create_app(str(tmp_path))
    with TestClient(app) as client:
        (s1, e1), _ = events
        for a in range(0, 2 * 8640, 720):
            _post_range(client, ds, a, a + 720)
        from darius.store import Incident
        app.state.engine.label(Incident("INC-1", svc, ds.step_ts(s1), ds.step_ts(e1)), calibrate=False)
        seen = []
        real = engine_mod.find_matches

        def spy(*a, **k):
            r = real(*a, **k)
            seen.append(r)
            return r
        monkeypatch.setattr(engine_mod, "find_matches", spy)
        cal = app.state.engine.calibrate(seed=3)
        decisions = [r["best_score"] - (VETO_DROP if r["vetoed"] else 0.0) for r in seen if r["matches"]]
        assert cal["samples"] == len(decisions)
        assert cal["threshold"] == float(np.quantile(decisions, app.state.engine.cfg.calibration_quantile))
