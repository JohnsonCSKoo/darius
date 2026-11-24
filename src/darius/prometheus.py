"""Pull metrics from a Prometheus HTTP API and feed the engine.

Config (JSON):
{
  "url": "http://prometheus:9090",
  "services": {
    "checkout-api": {
      "cpu": "avg(rate(container_cpu_usage_seconds_total{app='checkout-api'}[1m]))",
      "p99": "histogram_quantile(0.99, sum by (le) (rate(http_request_duration_seconds_bucket{app='checkout-api'}[1m])))",
      ...
    }
  }
}
Roles that are not configured are treated as missing.
"""

from __future__ import annotations

import json
import logging
import threading
import time

import httpx

from .config import STEP_S

log = logging.getLogger("darius.prometheus")


class PrometheusPoller:
    def __init__(self, engine, config: dict, client: httpx.Client | None = None):
        self.engine = engine
        self.url = config["url"].rstrip("/")
        self.services: dict[str, dict[str, str]] = config["services"]
        self.client = client or httpx.Client(timeout=5)
        self._stop = threading.Event()

    @classmethod
    def from_file(cls, engine, path: str):
        with open(path) as f:
            return cls(engine, json.load(f))

    def poll_once(self, now: int | None = None) -> int:
        now = int(now if now is not None else time.time())
        n = 0
        for svc, roles in self.services.items():
            values = {}
            for role, promql in roles.items():
                try:
                    r = self.client.get(f"{self.url}/api/v1/query", params={"query": promql, "time": now})
                    r.raise_for_status()
                    result = r.json()["data"]["result"]
                    if result:
                        values[role] = float(result[0]["value"][1])
                except Exception as e:
                    log.warning("query failed for %s/%s: %s", svc, role, e)
            if values:
                self.engine.ingest_metrics(svc, now, values)
                n += 1
        return n

    def run(self):
        while not self._stop.is_set():
            start = time.time()
            self.poll_once()
            self._stop.wait(max(0.0, STEP_S - (time.time() - start)))

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run, daemon=True, name="prometheus-poller")
        t.start()
        return t

    def stop(self):
        self._stop.set()
