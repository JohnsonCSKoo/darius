"""The last-hour view re-orders the listed incidents and touches nothing else."""
import numpy as np
import pytest

from darius.config import DAY_S, N_ROLES, STEP_S, EngineConfig
from darius.engine import Engine, calibration_decisions
from darius.lasthour import RAW_STEPS, REF_STEPS, last_hour_z
from darius.store import Incident
from test_replay import _recording


def _raw(fault_from=None, role=1, add=5.0, level=10.0, seed=0, drift=0.0):
    r = level + 0.1 * np.random.default_rng(seed).standard_normal((RAW_STEPS, N_ROLES))
    r += drift * np.arange(RAW_STEPS)[:, None]
    if fault_from is not None:
        r[fault_from:, role] += add
    return r


def test_z_is_the_change_against_the_hour_before():
    z, why = last_hour_z(_raw(fault_from=REF_STEPS + 6))
    assert why is None and z.shape == (30, N_ROLES)
    assert np.abs(z[:6]).max() < 1.5 and (z[6:, 1] == 8).all() and np.abs(z[6:, 0]).max() < 1.5      # clipped


@pytest.mark.parametrize("minutes", [20, 30, 40, 50])
def test_a_fault_already_running_falls_back(minutes):
    raw = _raw(fault_from=REF_STEPS - 6 * minutes)
    z, why = last_hour_z(raw)                   # after 50 minutes the first 20 are half faulty too: another reason
    assert z is None and why == ("already running in the last hour" if minutes < 50 else "nothing changed against the last hour")
    z, _ = last_hour_z(raw, fallback=False)
    assert minutes < 30 or np.abs(z[:, 1]).max() < 3, "without the fallback the fault disappears"


def test_other_reasons_to_fall_back():
    assert last_hour_z(None)[1] == "no raw data"
    assert last_hour_z(_raw(fault_from=0))[1] == "nothing changed against the last hour"
    r = _raw(fault_from=REF_STEPS); r[:200] = np.nan
    assert last_hour_z(r)[1] == "too little data in the last hour"
    r = _raw(fault_from=REF_STEPS); r[:200, 1] = np.nan                    # only the faulty role is missing: it says nothing
    assert last_hour_z(r)[1] == "nothing changed against the last hour"


def test_a_spike_that_is_over_is_not_a_running_fault():
    r = _raw(fault_from=REF_STEPS + 6)
    r[300:360, 4] += 5                                                     # another role, back to normal by now
    assert last_hour_z(r)[1] is None
    r = _raw(fault_from=REF_STEPS + 6, add=-5.0); r[300:360, 1] += 5       # same role, the other way
    assert last_hour_z(r)[1] is None


# ------------------------------------------------------------------ inside the engine
def _run(tmp_path, view, days=3, name="d"):
    rec = _recording(days=days)
    eng = Engine(tmp_path / name, EngineConfig(second_view=view))
    eng._recalibrate_async = lambda: None
    labels = sorted((f.end + 600, f) for f in rec.faults)
    alert = rec.faults[-1]
    for ts, svc, samples, lines in rec.stream():
        while labels and labels[0][0] <= ts and labels[0][1] is not alert:
            f = labels.pop(0)[1]
            eng.label(Incident(f.id, f.service, f.start, f.end, f.kind), calibrate=False)
        if ts > alert.start + 270:
            break
        eng.ingest_batch(svc, samples, lines)
    for s in rec.services:
        eng.flush(s, alert.start + 240)
    return eng, alert


def test_only_the_order_changes(tmp_path):
    off, alert = _run(tmp_path, "off", name="off")
    on, _ = _run(tmp_path, "last_hour", name="on")
    a, b = off.query(alert.service, top=None, distinct=False), on.query(alert.service, top=None, distinct=False)
    assert b["second_view"] == "used" and a["second_view"] is None
    for k in ("best_score", "confidence", "novelty", "threshold", "background_score", "vetoed", "confident", "history_distance"):
        assert a[k] == b[k], k
    drop = lambda r: sorted((m["incident"], m["score"], m["raw_score"], m["confident"]) for m in r["matches"])      # noqa: E731
    assert drop(a) == drop(b)
    assert b["matches"][0]["type"] == alert.kind
    # calibration samples carry no raw hour, so the threshold is the same
    sa, sb = off.calibration_samples()[0], on.calibration_samples()[0]
    assert [(s, w[0].ts) for s, w in sa] == [(s, w[0].ts) for s, w in sb]
    assert calibration_decisions(off.store, sa, off.cfg) == calibration_decisions(on.store, sb, on.cfg)
    # a store that keeps the raw values answers like one without them when the view is off
    from dataclasses import replace
    c = on.query(alert.service, top=None, distinct=False, cfg=replace(on.cfg, second_view="off"))
    assert c == a
    off.close(); on.close()


def test_no_ram_per_history_window_and_nothing_stored_when_off(tmp_path):
    off, _ = _run(tmp_path, "off", name="off")
    on, _ = _run(tmp_path, "last_hour", name="on")
    s0, s1 = off.store.stats(), on.store.stats()
    assert s1["segment_ram_bytes_per_window"] == s0["segment_ram_bytes_per_window"]
    assert s0["raw_disk_bytes"] == 0 and s1["raw_disk_bytes"] > 0 and off.store.library.second is None
    assert all(st.raw is None for st in off.state.values())
    assert all(st.raw.v.nbytes < 14_000 for st in on.state.values())
    off.close(); on.close()


def test_survives_a_restart(tmp_path):
    on, alert = _run(tmp_path, "last_hour")
    want = on.state[alert.service].raw.v[-RAW_STEPS:].copy()
    on.save(); on.close()
    again = Engine(tmp_path / "d", EngineConfig(second_view="last_hour"))
    t = on.state[alert.service].raw.next_ts - STEP_S
    assert np.array_equal(again.store.raw_windows(alert.service, np.array([t]), RAW_STEPS)[0], want, equal_nan=True)
    assert again.store.library.second["size"].any()
    again.ingest_metrics(alert.service, t + STEP_S, {"cpu": 1.0}); again.flush(alert.service, t + 2 * STEP_S)
    assert np.array_equal(again.state[alert.service].raw.v[-RAW_STEPS:-1], want[1:], equal_nan=True)
    again.close()


def test_sealed_days_are_compressed_and_late_steps_merge(tmp_path):
    from darius.store import Store
    st = Store(tmp_path, EngineConfig(second_view="last_hour"))
    v = np.random.default_rng(0).standard_normal((100, N_ROLES)).astype(np.float32)
    day = 20_000
    st.add_raw("a", day * DAY_S + DAY_S - 500, v)                          # 50 steps on each side of midnight
    st.seal((day + 1) * DAY_S + 5)
    assert (tmp_path / "raw" / "a" / f"{day}.npz").exists() and not (tmp_path / "raw" / "a" / f"{day}.f32").exists()
    st.add_raw("a", day * DAY_S, v[:1])                                    # a slow service writes to the sealed day
    end = day * DAY_S + DAY_S + 490
    assert np.array_equal(st.raw_windows("a", np.array([end]), 100)[0], v)
    assert np.array_equal(st.raw_windows("a", np.array([day * DAY_S]), 1)[0], v[:1])
    st.seal((day + 1) * DAY_S + 5)
    assert np.array_equal(st.raw_windows("a", np.array([end]), 100)[0], v)
    st.compact((day + 200) * DAY_S)                                        # past retention
    assert not list((tmp_path / "raw").glob("*/*"))


def test_view_can_be_turned_on_for_an_existing_directory(tmp_path):
    off, alert = _run(tmp_path, "off")
    off.save(); off.close()
    on = Engine(tmp_path / "d", EngineConfig(second_view="last_hour"))
    assert on.store.library.second is None and len(on.store.incidents) > 5
    f = next(iter(on.store.incidents.values()))
    on.label(Incident("NEW", f.service, f.start, f.end, "x"), calibrate=False)       # no raw history for it: no second view
    assert not on.store.library.second["size"].any()
    with pytest.raises(ValueError, match="second_view"):
        Engine(tmp_path / "e", EngineConfig(second_view="nope"))
    on.close()
