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
POST /otlp/v1/metrics   OTLP/HTTP metrics (JSON, or protobuf with opentelemetry-proto)
POST /otlp/v1/logs      OTLP/HTTP logs
POST /api/v1/write      Prometheus remote_write (snappy + protobuf)
GET  /healthz           (no auth)

Auth: when a token is configured (create_app(token=...) or DARIUS_API_TOKEN), every
endpoint except /healthz requires `Authorization: Bearer <token>`.
Metric names map to roles through darius.ingest.mapping rules (DARIUS_MAPPING=file.json).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hmac
import logging
import os
import threading
from collections import defaultdict
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import __version__
from .config import EngineConfig
from .engine import Engine
from .ingest import otlp, remote_write
from .ingest.mapping import Mapper, load_rules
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


def create_app(data_dir: str, cfg: EngineConfig | None = None, slack_webhook: str | None = None,
               token: str | None = None, mapping: str | None = None) -> FastAPI:
    engine = Engine(data_dir, cfg)
    slack_webhook = slack_webhook or os.environ.get("DARIUS_SLACK_WEBHOOK")
    token = token or os.environ.get("DARIUS_API_TOKEN") or None
    rules, keys = load_rules(mapping or os.environ.get("DARIUS_MAPPING"))
    mapper = Mapper(rules, keys)
    mapper_lock = threading.Lock()

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        yield
        engine.save()

    app = FastAPI(title="darius", version=__version__, lifespan=lifespan)
    app.state.engine = engine
    app.state.mapper = mapper

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if token is not None and request.url.path != "/healthz":
            got = request.headers.get("authorization", "")
            if not hmac.compare_digest(got.encode(), f"Bearer {token}".encode()):
                return JSONResponse({"detail": "missing or invalid bearer token"}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})
        return await call_next(request)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    def _emit(rows):
        by_svc = defaultdict(list)
        for svc, step, values in rows:
            by_svc[svc].append((step, values))
        for svc, samples in by_svc.items():
            engine.ingest_batch(svc, samples, [])
        return sum(len(v) for v in by_svc.values())

    async def _payload(request: Request, kind: str) -> dict:
        body = await request.body()
        ctype = request.headers.get("content-type", "")
        if "protobuf" in ctype:
            try:
                return otlp.decode_protobuf(kind, body)
            except RuntimeError as e:
                raise HTTPException(415, str(e))
        import json
        return json.loads(body or b"{}")

    @app.post("/otlp/v1/metrics")
    async def otlp_metrics(request: Request):
        payload = await _payload(request, "metrics")
        with mapper_lock:
            used = otlp.feed_metrics(payload, mapper)
            steps = _emit(mapper.drain())
        return {"partialSuccess": {}, "darius": {"points_used": used, "service_steps": steps}}

    @app.post("/otlp/v1/logs")
    async def otlp_logs(request: Request):
        payload = await _payload(request, "logs")
        n = 0
        for svc, lines in otlp.logs_by_service(payload).items():
            engine.ingest_batch(svc, [], lines)
            n += len(lines)
        return {"partialSuccess": {}, "darius": {"lines": n}}

    @app.post("/api/v1/write")
    async def prom_remote_write(request: Request):
        body = await request.body()
        try:
            series = remote_write.decode_write_request(remote_write.snappy_decompress(body))
        except Exception as e:
            raise HTTPException(400, f"bad remote_write payload: {e}")
        with mapper_lock:
            used = remote_write.feed(series, mapper)
            steps = _emit(mapper.drain())
        return {"series": len(series), "samples_used": used, "service_steps": steps}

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
            engine.note_alert(svc, alert)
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
        return {**engine.store.stats(), "calibration": engine.calibration}

    @app.post("/v1/admin/calibrate")
    def calibrate():
        return engine.calibrate()

    @app.post("/v1/admin/save")
    def save():
        engine.save()
        return {"saved": dt.datetime.now(dt.timezone.utc).isoformat()}

    return app
