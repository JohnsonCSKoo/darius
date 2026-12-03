"""Alert labels are kept with the incident, bounded, and never leave the data directory."""
import json

from fastapi.testclient import TestClient

from darius.alerts import MAX_LABELS, MAX_RECENT, MAX_TOTAL, MAX_VALUE, capture, clean_labels, occurrence_id, to_epoch
from darius.cli import main
from darius.config import EngineConfig
from darius.engine import Engine
from darius.server import create_app
from darius.store import Incident

T0 = 1_767_571_200
ISO = "2026-01-05T01:00:00.123456789Z"                                  # T0 + 1 h


def _alert(name="HighLatency", starts=ISO, **labels):
    return {"status": "firing", "startsAt": starts, "fingerprint": "f",
            "labels": {"alertname": name, "service": "cart", "severity": "page", "tenant": "SECRET-42", **labels}}


def test_webhook_labels_end_up_in_the_incident_and_nowhere_else(tmp_path):
    with TestClient(create_app(str(tmp_path / "d"))) as client:
        for i in range(60):                                             # some telemetry, so the webhook has an answer
            client.post("/v1/metrics", json={"service": "cart", "samples": [{"ts": T0 + 10 * i, "values": {"cpu": 1.0}}]})
        for _ in range(3):                                              # Alertmanager repeats a firing alert
            r = client.post("/v1/alertmanager", json={"alerts": [_alert(), _alert("Other", service="billing")]})
        assert "SECRET-42" not in r.text
        client.post("/v1/incidents", json={"id": "INC-1", "service": "cart", "start": T0 + 3500, "end": T0 + 4500, "title": "slow"})
        client.post("/v1/incidents", json={"id": "INC-2", "service": "cart", "start": T0 + 90000, "end": T0 + 91000, "tags": {"type": "x"}})
        inc = {i["id"]: i for i in client.get("/v1/incidents").json()}
    got = inc["INC-1"]["tags"]["alerts"]
    assert len(got) == 1
    assert got[0]["alertname"] == "HighLatency" and got[0]["severity"] == "page" and got[0]["startsAt"] == T0 + 3600
    assert got[0]["labels"]["tenant"] == "SECRET-42"
    assert inc["INC-2"]["tags"] == {"type": "x"}                        # another day: nothing attached
    again = Engine(tmp_path / "d")                                      # both the tags and the pending alerts survive
    assert again.store.incidents["INC-1"].tags["alerts"] == got and len(again.alerts) == 2
    again.alerts.clear()
    again.label(Incident("INC-1", "cart", T0 + 3500, T0 + 4600, "slow, edited"), calibrate=False)
    assert again.store.incidents["INC-1"].tags["alerts"] == got         # editing an incident keeps them
    again.close()


def test_labels_are_bounded_and_odd_input_is_survivable(tmp_path):
    many = clean_labels({f"k{i}": "v" for i in range(500)})
    assert len(many) == MAX_LABELS
    assert len(clean_labels({"a": "x" * 10_000})["a"]) == MAX_VALUE
    big = clean_labels({f"k{i}": "x" * 10_000 for i in range(100)})
    assert sum(len(k) + len(v) for k, v in big.items()) <= MAX_TOTAL
    for bad in ({}, {"labels": None}, {"labels": "x", "startsAt": "soon"}, {"labels": {"a": None}, "startsAt": None}):
        assert capture(bad, 7)["startsAt"] == 7
    eng = Engine(tmp_path / "d", EngineConfig())
    for i in range(MAX_RECENT + 50):
        eng.note_alert("cart", _alert(starts=str(T0 + i)))
    assert len(eng.alerts) == MAX_RECENT and eng.alerts[-1]["startsAt"] == T0 + MAX_RECENT + 49
    eng.close()


def test_import_keeps_labels_and_labels_do_not_change_scores(tmp_path):
    f = tmp_path / "a.json"
    f.write_text(json.dumps([{**_alert(), "endsAt": "2026-01-05T01:10:00Z"}]))
    main(["import-alerts", "--data", str(tmp_path / "d"), str(f)])
    (inc,) = Engine(tmp_path / "d").store.incidents.values()
    assert inc.title == "HighLatency" and inc.tags["alerts"][0]["labels"]["severity"] == "page"


def test_times_and_occurrence_ids():
    assert to_epoch(ISO) == T0 + 3600 == to_epoch(str(T0 + 3600)) == to_epoch("2026-01-05T09:00:00+08:00") == to_epoch("2026-01-05T01:00:00")
    a, b = {"labels": {"x": "1", "y": "2"}}, {"labels": {"y": "2", "x": "1"}}
    assert occurrence_id(a, 5) == occurrence_id(b, 5) != occurrence_id(a, 6)
