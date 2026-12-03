"""The 2025 CCF AIOps Challenge recording, used only to test: HipsterShop with TiDB and Redis on Kubernetes.

Source: https://doi.org/10.6084/m9.figshare.34723572 (CC BY-NC 4.0, Dan Pei). 18 recorded days between
2025-06-06 and 06-29 (UTC+8), 1-minute metrics, container logs, 400 injected faults of 18 types.
Traces are not used. Needs pyarrow.

Everything below was fixed from file layouts, metric names and the first recorded day's values, before
anything was scored on this recording:
  services  the pods of the shop, the nodes that run them, and TiDB, TiKV and PD (one instance each)
  alert     a pod or node fault alerts on that pod or node. A service fault alerts on the service's first
            pod, as for OpenRCA Market. A fault between two services alerts on the caller, named first.
  slots     the role names of darius where the source has such a metric, otherwise one with no slot of
            its own, as for the other recordings
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

from ..config import N_ROLES, STEP_S
from .recordings import R, UTC8, GridRecording, _LogBuf, to_grid
from .replay import Fault
from .run import log

POD = {"cpu": "pod_cpu_usage", "mem": "pod_memory_working_set_bytes", "rps": "request", "p50": "rrt", "p95": "pod_fs_writes_bytes",
       "p99": "rrt_max", "error_rate": "error_ratio", "saturation": "pod_processes"}
NODE = {"cpu": "node_cpu_usage_rate", "mem": "node_memory_usage_rate", "rps": "node_network_receive_packets_total",
        "p50": "node_network_transmit_packets_total", "p95": "node_disk_read_bytes_total", "p99": "node_disk_written_bytes_total",
        "error_rate": "node_sockstat_TCP_inuse", "saturation": "node_filesystem_usage_rate"}
TIDB = {"cpu": "cpu_usage", "mem": "memory_usage", "rps": "qps", "p50": "duration_avg", "p95": "duration_95th", "p99": "duration_99th",
        "error_rate": "failed_query_ops", "saturation": "connection_count"}
TIKV = {"cpu": "cpu_usage", "mem": "memory_usage", "rps": "qps", "p50": "raft_propose_wait", "p95": "raft_apply_wait", "p99": "snapshot_apply_count",
        "error_rate": "rocksdb_write_stall", "saturation": "io_util"}
PD = {"cpu": "cpu_usage", "mem": "memory_usage", "rps": "region_count", "error_rate": "abnormal_region_count", "saturation": "storage_used_ratio"}
LABELS = ("type", "device", "mountpoint", "sql_type", "cf")                # tell series of one metric apart
META = {"time", "instance", "kpi_key", "kpi_name", "kubernetes_node", "namespace", "object_type", "pod", "object_id", *LABELS}
HOLD_S = 120
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _slots(service: str) -> dict:
    return NODE if service.startswith("aiops-k8s-") else {"tidb-tidb": TIDB, "tidb-tikv": TIKV, "tidb-pd": PD}.get(service, POD)


def _utc(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def target(g: dict) -> str:
    """The component whose alert fires, from the kind of fault alone."""
    inst = g["instance"][0] if isinstance(g["instance"], list) else g["instance"]
    if inst.startswith("tidb-"):
        return re.sub(r"-\d+$", "", inst)
    return f"{inst}-0" if g["instance_type"] == "service" else inst


def _series(files) -> dict:
    """service -> metric name (with the label that tells it apart) -> [(t, v)]"""
    import pyarrow.parquet as pq
    out = defaultdict(lambda: defaultdict(lambda: ([], [])))
    for p in files:
        tab = pq.read_table(p).to_pydict()
        t = np.array([_utc(x) for x in tab["time"]])
        n = len(t)
        apm = "kpi_key" not in tab
        if apm:
            svc = [str(x).replace(" (deleted)", "") for x in tab["object_id"]]
        else:
            kind = tab["object_type"][0]
            svc = tab["pod"] if kind == "pod" else tab["kubernetes_node"] if kind == "node" else [f"tidb-{kind}"] * n
        cols = [c for c in tab if c not in META]
        labels = [c for c in LABELS if c in tab and len(set(tab[c])) > 1]
        ext = ["".join(f".{tab[c][i]}" for c in labels if tab[c][i] != "null") for i in range(n)] if labels else [""] * n
        for c in cols:
            v = tab[c]
            if not any(isinstance(x, (int, float)) for x in v):
                continue
            for i in range(n):
                if isinstance(v[i], (int, float)):
                    a = out[svc[i]][c + ext[i]]
                    a[0].append(t[i]); a[1].append(float(v[i]))
    return out


def build_aiops2025(root: Path, cache: Path) -> GridRecording:
    """root: the folder with data/<day>/... and groundtruth.jsonl"""
    import pyarrow.parquet as pq
    root = Path(root)
    days = sorted(d for d in (root / "data").glob("2025-*") if d.is_dir())
    day0 = lambda d: int(dt.datetime.strptime(d.name, "%Y-%m-%d").replace(tzinfo=UTC8).timestamp())     # noqa: E731
    t0 = day0(days[0])
    steps = (day0(days[-1]) + 86400 - t0) // STEP_S
    acc = defaultdict(lambda: defaultdict(lambda: ([], [])))
    for d in days:
        m = d / "metric-parquet"
        files = [p for p in [*m.glob("apm/pod/*.parquet"), *m.glob("infra/*/*.parquet"), *m.glob("other/*.parquet")]
                 if not p.name.startswith("._")]
        for s, met in _series(files).items():
            if s.startswith(("k8s-master", "example-ant")) or s == "null":      # control plane; job pods that live for minutes
                continue
            for k, (t, v) in met.items():
                acc[s][k][0].extend(t); acc[s][k][1].extend(v)
        log(f"  [aiops2025] metrics {d.name}")
    services = sorted(acc)
    faults = []
    for line in open(root / "groundtruth.jsonl", encoding="utf-8"):
        g = json.loads(line)
        faults.append(Fault(g["uuid"], target(g), int(_utc(g["start_time"])), int(_utc(g["end_time"])), g["fault_type"]))
    faults.sort(key=lambda f: (f.start, f.id))
    rec = GridRecording("aiops2025", t0, steps, services, [f for f in faults if f.service in acc])
    for s in services:
        g = np.full((steps, N_ROLES), np.nan, np.float32)
        for role, metric in _slots(s).items():
            by = defaultdict(list)                              # several series of one metric: add rates, take the fullest of the rest
            for k, (t, v) in acc[s].items():
                if k == metric or k.startswith(metric + "."):
                    for a, b in zip(t, v):
                        by[a].append(b)
            if by:
                join = max if role == "saturation" else sum
                g[:, R[role]] = to_grid(np.array(list(by)), np.array([join(x) for x in by.values()]), t0, steps, HOLD_S)
        rec.grid[s] = g
    log(f"  [aiops2025] {len(services)} services, {len(rec.faults)} of {len(faults)} faults on them")
    buf, n = _LogBuf(t0, steps), 0
    for d in days:
        for p in sorted((d / "log-parquet").glob("log*.parquet")):
            tab = pq.read_table(p, columns=["@timestamp", "k8_pod", "message"]).to_pydict()
            for ts, pod, msg in zip(tab["@timestamp"], tab["k8_pod"], tab["message"]):
                s = re.sub(r"-\d+$", "", pod) if pod and pod.startswith("tidb-") else pod
                if s in acc and msg:
                    buf.add(s, _utc(ts), ANSI.sub("", msg).strip())
                    n += 1
        log(f"  [aiops2025] logs {d.name}: {n / 1e6:.1f}M lines read")
    rec.logs = buf.done()
    rec.notes = {"slots": {"pod": POD, "node": NODE, "tidb": TIDB, "tikv": TIKV, "pd": PD}, "hold_s": HOLD_S, "days": [d.name for d in days],
                 "log_lines_read": n, "log_lines_kept": sum(len(v[1]) for v in rec.logs.values()),
                 "faults_dropped_unknown_component": len(faults) - len(rec.faults)}
    rec.save(cache)
    return rec
