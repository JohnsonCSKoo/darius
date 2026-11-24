"""HTTP API.

POST /v1/metrics        {"service", "samples": [{"ts", "values": {role: float}}]}
POST /v1/logs           {"service", "lines": [{"ts", "line"}]}
POST /v1/ingest         {"service", "samples": [...], "lines": [...]}  (bulk, any order)
POST /v1/alertmanager   Alertmanager webhook payload; returns enrichment per firing alert
POST /v1/query          {"service", "at"?}
POST /v1/incidents      {"id", "service", "start", "end", "title"?, "url"?}
GET  /v1/incidents
GET  /v1/stats
POST /v1/admin/save
GET  /healthz
"""

from __future__ import annotations

import datetime as dt
import logging
import os
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .config import EngineConfig
from .engine import Engine
from .notify import annotations, slack_text
from .store import Incident

log = logging.getLogger("darius")


class Sample(BaseModel):
    ts: int
    values: dict[str, float]


class MetricsIn(BaseModel):
    service: str
    samples: list[Sample]


class LogLine(BaseModel):
    ts: int
    line: str


class LogsIn(BaseModel):
    service: str
    lines: list[LogLine]


class IngestIn(BaseModel):
    service: str
    samples: list[Sample] = Field(default_factory=list)
    lines: list[LogLine] = Field(default_factory=list)


class QueryIn(BaseModel):
    service: str
    at: int | None = None


class IncidentIn(BaseModel):
    id: str
    service: str
    start: int
    end: int
    title: str = ""
    url: str = ""
    tags: dict[str, Any] = Field(default_factory=dict)


def _service_of(labels: dict[str, str]) -> str | None:
    for key in ("service", "app", "job", "container"):
        if labels.get(key):
            return labels[key]
    return None


def create_app(data_dir: str, cfg: EngineConfig | None = None, slack_webhook: str | None = None) -> FastAPI:
    engine = Engine(data_dir, cfg)
    slack_webhook = slack_webhook or os.environ.get("DARIUS_SLACK_WEBHOOK")
    app = FastAPI(title="darius", version="0.1.0")
    app.state.engine = engine

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.post("/v1/metrics")
    def metrics(body: MetricsIn):
        engine.ingest_batch(body.service, [(s.ts, s.values) for s in body.samples], [])
        return {"accepted": len(body.samples)}

    @app.post("/v1/logs")
    def logs(body: LogsIn):
        engine.ingest_batch(body.service, [], [(ln.ts, ln.line) for ln in body.lines])
        return {"accepted": len(body.lines)}

    @app.post("/v1/ingest")
    def ingest(body: IngestIn):
        engine.ingest_batch(body.service, [(s.ts, s.values) for s in body.samples],
                            [(ln.ts, ln.line) for ln in body.lines])
        return {"samples": len(body.samples), "lines": len(body.lines)}

    @app.post("/v1/query")
    def query(body: QueryIn):
        return engine.query(body.service, body.at)

    @app.post("/v1/alertmanager")
    def alertmanager(payload: dict):
        out = []
        for alert in payload.get("alerts", []):
            if alert.get("status", "firing") != "firing":
                continue
            labels = alert.get("labels", {})
            svc = _service_of(labels)
            if not svc:
                out.append({"alert": labels, "error": "no service/app/job label"})
                continue
            res = engine.query(svc)
            name = labels.get("alertname", "alert")
            text = slack_text(name, res)
            out.append({"alertname": name, "service": svc, "result": res,
                        "annotations": annotations(res), "slack": text})
            if slack_webhook:
                try:
                    import httpx
                    httpx.post(slack_webhook, json={"text": f"```{text}```"}, timeout=5)
                except Exception as e:     # notification failure must not fail the webhook
                    log.warning("slack post failed: %s", e)
        return {"enriched": out}

    @app.post("/v1/incidents")
    def add_incident(body: IncidentIn):
        if body.end < body.start:
            raise HTTPException(400, "end before start")
        n = engine.label(Incident(**body.model_dump()))
        return {"id": body.id, "library_windows": n}

    @app.get("/v1/incidents")
    def list_incidents():
        return [vars(i) for i in engine.store.incidents.values()]

    @app.get("/v1/stats")
    def stats():
        return engine.store.stats()

    @app.post("/v1/admin/save")
    def save():
        engine.save()
        return {"saved": dt.datetime.now(dt.timezone.utc).isoformat()}

    @app.on_event("shutdown")
    def _shutdown():
        engine.save()

    return app
