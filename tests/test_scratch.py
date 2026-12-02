"""Scratch stores are several GB each and Windows keeps a folder whose files are mapped,
so every benchmark and the demo must close its engine before deleting."""
import tempfile

import numpy as np
import pytest

import darius.bench.replay as RP
from darius.bench.scratch import remove_scratch, scratch_engine
from darius.cli import main
from darius.engine import Engine
from test_replay import _recording


@pytest.fixture
def temp(tmp_path, monkeypatch):
    d = tmp_path / "temp"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    return d


def _fill(eng, days=2):
    eng._recalibrate_async = lambda: None
    for _, svc, samples, lines in _recording(days=days).stream():
        eng.ingest_batch(svc, samples, lines)
    assert any(eng.store.segments.values()), "needs sealed, memory-mapped segments"


def test_scratch_engine_leaves_nothing(temp):
    with scratch_engine("darius-test-") as eng:
        _fill(eng)
        assert list(temp.iterdir())
    assert not list(temp.iterdir())


def test_scratch_engine_cleans_up_after_an_error(temp):
    with pytest.raises(RuntimeError, match="boom"):
        with scratch_engine("darius-test-") as eng:
            _fill(eng)
            raise RuntimeError("boom")
    assert not list(temp.iterdir())


def test_replay_removes_its_store(temp, tmp_path):
    R = RP.replay(_recording(days=2), tmp_path / "out", variants={"default": {}})
    assert R["store"]["segments"] > 0 and (tmp_path / "out" / "toy-all.json").exists()
    assert not list(temp.iterdir())


def test_demo_removes_temporary_data_and_keeps_yours(temp, tmp_path, capsys):
    main(["demo", "--days", "2", "--services", "2"])
    assert "temporary data deleted" in capsys.readouterr().out
    assert not list(temp.iterdir())
    main(["demo", "--days", "2", "--services", "2", "--data", str(tmp_path / "mine")])
    assert "temporary data deleted" not in capsys.readouterr().out
    assert (tmp_path / "mine" / "incidents.json").exists()


def test_close_is_safe_to_repeat_and_stops_late_calibration(tmp_path):
    eng = Engine(tmp_path / "d")
    _fill(eng)
    before = dict(eng.calibration)
    eng.save()
    eng.close(); eng.close()
    assert eng.calibrate() == before
    again = Engine(tmp_path / "d")                       # the closed store is intact on disk
    assert sum(len(s) for v in again.store.segments.values() for s in v) > 0
    s = next(s for v in again.store.segments.values() for s in v)
    assert np.isfinite(s.vectors(np.arange(3))[0]).all()
    assert remove_scratch(tmp_path / "d", again) and not (tmp_path / "d").exists()
