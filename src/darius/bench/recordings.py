"""Long recordings for the replay benchmark (see replay.py): GAIA MicroSS and OpenRCA.

Each loader turns a public dataset into a GridRecording, cached on disk once:
  metrics  per service, a (T, 8) float32 grid on the 10 s step, NaN = missing. Samples
           are held forward for up to `hold_s` (the sources sample every 30-120 s; the
           engine itself only carries a value 3 steps).
  logs     per service, up to LOG_MAX_PER_STEP lines per 10 s step, first LOG_MAX_CHARS
           characters, timestamp prefix removed (Drain3 cost; TF-IDF uses log1p counts).
  faults   injected faults with their type, plus benign look-alike events.

darius has 8 metric slots named after its default roles (cpu mem rps p50 p95 p99
error_rate saturation). These datasets have no per-service latency, so the slots carry
whatever per-service signals the source has; the mapping is listed per loader. The engine
z-scores every slot against its own history, so only consistency across services matters.

GAIA MicroSS (https://github.com/CloudWise-OpenSource/GAIA-DataSet), 2021-07-01..08-31,
  10 services. Fault labels come from MicroSS/run: memory_anomalies (600 s), file moving
  (600 s), access permission denied (1 h). cpu_anomalies are ~3 s sorting bursts that a
  30 s metric cannot show, so they are dropped. "[normal memory freed label]" events (a
  10 minute memory *drop*, marked normal by the authors) are look-alikes. Application
  logs exist for every service only in August (July: webservice1 only); traces are not used.
  Timestamps in the run table are UTC+8.

OpenRCA (https://github.com/microsoft/OpenRCA), Bank system (from AIOps Challenge 2021):
  10 recorded days between 2021-03-04 and 03-25, 14 components, 136 labelled faults of 8
  types. record.csv gives only the fault start; faults are taken to last 10 minutes.
  Market cloudbed-1/-2 (AIOps Challenge 2022): 2 days each, pods and nodes.
  Telecom (AIOps Challenge 2020, v0.7 test set): 15 recorded days in 2020-04/05, 55
  components of four kinds (docker containers, os hosts, db instances, redis), 51 labelled
  faults of 5 types. No logs. Each component kind has its own slot mapping (TELECOM_SLOTS),
  set from KPI names and from which KPIs vary or are cumulative on a normal day, before any
  fault window was looked at.
"""

from __future__ import annotations

import csv
import datetime as dt
import glob
import gzip
import json
import pickle
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from ..config import N_ROLES, ROLES, STEP_S
from .replay import Fault
from .run import log

LOG_MAX_PER_STEP = 10
LOG_MAX_CHARS = 200
BLOCK_S = 60
R = {r: i for i, r in enumerate(ROLES)}
UTC8 = dt.timezone(dt.timedelta(hours=8))
csv.field_size_limit(10**9)


@dataclass
class GridRecording:
    name: str
    t0: int
    steps: int
    services: list[str]
    faults: list[Fault]
    grid: dict = field(default_factory=dict)          # service -> (steps, 8) float32
    logs: dict = field(default_factory=dict)          # service -> (step_idx int32 array, list[str])
    notes: dict = field(default_factory=dict)

    @property
    def t1(self) -> int:
        return self.t0 + self.steps * STEP_S

    # ---------------------------------------------------------------- io
    def save(self, d: Path):
        d.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(d / "grid.npz", **{s: g for s, g in self.grid.items()})
        with gzip.open(d / "logs.pkl.gz", "wb", compresslevel=3) as f:
            pickle.dump(self.logs, f, protocol=5)
        (d / "meta.json").write_text(json.dumps({"name": self.name, "t0": self.t0, "steps": self.steps,
                                                 "services": self.services, "notes": self.notes,
                                                 "faults": [asdict(x) for x in self.faults]}, indent=1))

    @classmethod
    def load(cls, d: Path) -> "GridRecording":
        meta = json.loads((d / "meta.json").read_text())
        z = np.load(d / "grid.npz")
        with gzip.open(d / "logs.pkl.gz", "rb") as f:
            logs = pickle.load(f)
        return cls(meta["name"], meta["t0"], meta["steps"], meta["services"],
                   [Fault(**x) for x in meta["faults"]], {s: z[s] for s in z.files}, logs, meta.get("notes", {}))

    # ---------------------------------------------------------------- replay source
    def stream(self):
        per = BLOCK_S // STEP_S
        log_pos = {s: 0 for s in self.services}
        for b0 in range(0, self.steps, per):
            ts0 = self.t0 + b0 * STEP_S
            for s in self.services:
                g = self.grid[s][b0:b0 + per]
                samples = []
                for k in range(len(g)):
                    row = g[k]
                    ok = np.isfinite(row)
                    if ok.any():
                        samples.append((ts0 + k * STEP_S, {ROLES[j]: float(row[j]) for j in np.flatnonzero(ok)}))
                lines = []
                if s in self.logs:
                    idx, text = self.logs[s]
                    i = log_pos[s]
                    while i < len(idx) and idx[i] < b0 + per:
                        lines.append((self.t0 + int(idx[i]) * STEP_S + 5, text[i]))
                        i += 1
                    log_pos[s] = i
                if samples or lines:
                    yield ts0, s, samples, lines


# ------------------------------------------------------------------ helpers
def to_grid(t: np.ndarray, v: np.ndarray, t0: int, steps: int, hold_s: int, counter: bool = False) -> np.ndarray:
    """Place samples (epoch s) on the step grid, last sample per step wins, then hold each
    value forward for up to hold_s. counter=True turns a cumulative series into a rate."""
    o = np.argsort(t, kind="stable")
    t, v = np.asarray(t, float)[o], np.asarray(v, float)[o]
    if counter:
        dv, dtt = np.diff(v), np.diff(t)
        ok = (dtt > 0) & (dv >= 0)
        t, v = t[1:][ok], dv[ok] / dtt[ok]
    idx = ((t - t0) // STEP_S).astype(np.int64)
    keep = (idx >= 0) & (idx < steps) & np.isfinite(v)
    out = np.full(steps, np.nan, np.float32)
    out[idx[keep]] = v[keep]
    have = np.isfinite(out)
    last = np.where(have, np.arange(steps), -1)
    np.maximum.accumulate(last, out=last)
    fill = (~have) & (last >= 0) & ((np.arange(steps) - last) * STEP_S <= hold_s)
    out[fill] = out[last[fill]]
    return out


class _LogBuf:
    def __init__(self, t0: int, steps: int):
        self.t0, self.steps = t0, steps
        self.n = defaultdict(int)                      # (service, step) -> kept
        self.idx = defaultdict(list)
        self.text = defaultdict(list)

    def add(self, service: str, ts: float, line: str):
        k = int((ts - self.t0) // STEP_S)
        if k < 0 or k >= self.steps or self.n[(service, k)] >= LOG_MAX_PER_STEP:
            return
        self.n[(service, k)] += 1
        self.idx[service].append(k)
        self.text[service].append(line[:LOG_MAX_CHARS])

    def done(self) -> dict:
        out = {}
        for s in self.idx:
            i = np.asarray(self.idx[s], np.int32)
            o = np.argsort(i, kind="stable")
            out[s] = (i[o], [self.text[s][j] for j in o])
        return out


def _p8(s: str) -> float:
    """'2021-07-01 11:44:26.882752' or '... 11:44:26,616' in UTC+8 -> epoch seconds."""
    s = s.strip().replace(",", ".")
    if "." not in s[19:]:
        s = s[:19] + ".0"
    return dt.datetime.strptime(s[:26], "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=UTC8).timestamp()


# ------------------------------------------------------------------ GAIA
GAIA_SERVICES = ["webservice1", "webservice2", "mobservice1", "mobservice2", "logservice1", "logservice2",
                 "dbservice1", "dbservice2", "redisservice1", "redisservice2"]
GAIA_SLOTS = {"cpu": ("docker_cpu_total_norm_pct", False), "mem": ("docker_memory_usage_pct", False),
              "rps": ("docker_network_in_packets", False), "p50": ("docker_network_out_packets", False),
              "p95": ("docker_diskio_summary_rate", False), "p99": ("docker_diskio_summary_wait_time", True),
              "error_rate": ("docker_network_in_dropped", False)}
GAIA_HOLD_S = 60


def gaia_faults(run_dir: Path) -> list[Fault]:
    out, seen = [], set()
    for f in sorted(Path(run_dir).glob("*.csv")):
        with open(f, encoding="utf-8", errors="replace", newline="") as fh:
            for r in csv.DictReader(fh):
                m = (r.get("message") or "").strip()
                if not re.match(r"\d{4}-\d\d-\d\d ", m):
                    continue
                svc, lt = r["service"], _p8(m.split(" | ")[0])
                if "[memory_anomalies]" in m:
                    s = _p8(re.search(r"start at (\S+ \S+)", m).group(1))
                    d = float(re.search(r"lasts ([0-9.]+) seconds", m).group(1))
                    kind, lookalike = "memory", False
                elif "file moving program" in m:
                    s = _p8(re.search(r"start with (\S+ \S+?),", m).group(1))
                    d = float(re.search(r"last for ([0-9.]+)", m).group(1))
                    kind, lookalike = "file moving", False
                elif "access permission denied" in m:
                    s, d, kind, lookalike = lt, 3600.0, "access denied", False
                elif "[normal memory freed label]" in m:
                    s, d, kind, lookalike = lt, 600.0, "normal memory freed", True
                else:
                    continue
                key = (svc, kind, int(s))
                if key in seen:
                    continue
                seen.add(key)
                out.append(Fault(f"GAIA-{len(out):05d}", svc, int(s), int(s + d), kind, lookalike))
    out.sort(key=lambda x: x.start)
    return out


def build_gaia(root: Path, cache: Path) -> GridRecording:
    root = Path(root)
    t0 = int(dt.datetime(2021, 7, 1, tzinfo=UTC8).timestamp())
    t1 = int(dt.datetime(2021, 9, 1, tzinfo=UTC8).timestamp())
    steps = (t1 - t0) // STEP_S
    faults = gaia_faults(root / "run" / "run")
    rec = GridRecording("gaia", t0, steps, list(GAIA_SERVICES), faults)
    for s in GAIA_SERVICES:
        g = np.full((steps, N_ROLES), np.nan, np.float32)
        for role, (metric, counter) in GAIA_SLOTS.items():
            files = sorted(glob.glob(str(root / "data" / "metric" / f"{s}_*_{metric}_2021-*.csv")))
            if not files:
                continue
            d = np.concatenate([np.loadtxt(p, delimiter=",", skiprows=1, ndmin=2) for p in files])
            g[:, R[role]] = to_grid(d[:, 0] / 1000.0, d[:, 1], t0, steps, GAIA_HOLD_S, counter)
        rec.grid[s] = g
        log(f"  [gaia] {s}: metrics {np.isfinite(g).any(1).mean():.0%} of steps")
    buf = _LogBuf(t0, steps)
    n = 0
    for f in sorted((root / "data" / "business").glob("business_table_*.csv")):
        with open(f, encoding="utf-8", errors="replace", newline="") as fh:
            rd = csv.reader(fh)
            next(rd)
            for row in rd:
                if len(row) < 4 or row[2] not in rec.grid:
                    continue
                m = row[3]
                if len(m) < 24 or m[4] != "-":
                    continue
                try:
                    ts = _p8(m[:23])
                except ValueError:
                    continue
                buf.add(row[2], ts, m[24:].strip().lstrip("| "))
                n += 1
                if n % 10_000_000 == 0:
                    log(f"  [gaia] logs: {n / 1e6:.0f}M lines read ({f.name})")
    rec.logs = buf.done()
    rec.notes = {"slots": {k: v[0] for k, v in GAIA_SLOTS.items()}, "hold_s": GAIA_HOLD_S,
                 "log_lines_read": n, "log_lines_kept": sum(len(v[1]) for v in rec.logs.values())}
    rec.save(cache)
    return rec


# ------------------------------------------------------------------ OpenRCA
BANK_SLOTS = {
    "cpu": [r"^OSLinux-CPU_CPU_CPUCpuUtil$"],
    "mem": [r"^OSLinux-OSLinux_MEMORY_MEMORY_MEMUsedMemPerc$"],
    "rps": [r"^OSLinux-OSLinux_NETWORK_ens160_NETPacketsIn$"],
    "p50": [r"^OSLinux-OSLinux_NETWORK_ens160_NETPacketsOut$"],
    "p95": [r"^OSLinux-OSLinux_LOCALDISK_LOCALDISK-sd._DSKRead$"],
    "p99": [r"JVMMemoryUsedPercent$"],
    "error_rate": [r"^OSLinux-OSLinux_NETWORK_ens160_NETInErrPrc$"],
    "saturation": [r"^OSLinux-OSLinux_FILESYSTEM_.*_FSCapacity$"],
}
BANK_HOLD_S = 300
OPENRCA_FAULT_S = 600


def _openrca_faults(record: Path, prefix: str, component_map=None) -> list[Fault]:
    out = []
    with open(record, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            comp = r["component"].strip()
            svc = component_map(comp, r.get("level", "")) if component_map else comp
            if svc is None:
                continue
            s = int(float(r["timestamp"]))
            out.append(Fault(f"{prefix}-{len(out):04d}", svc, s, s + OPENRCA_FAULT_S, r["reason"].strip()))
    out.sort(key=lambda x: x.start)
    return out


def build_bank(root: Path, cache: Path) -> GridRecording:
    root = Path(root) / "Bank"
    days = sorted((root / "telemetry").glob("20*"))
    t0 = int(dt.datetime.strptime(days[0].name, "%Y_%m_%d").replace(tzinfo=UTC8).timestamp())
    t1 = int(dt.datetime.strptime(days[-1].name, "%Y_%m_%d").replace(tzinfo=UTC8).timestamp()) + 86400
    steps = (t1 - t0) // STEP_S
    slots = {role: [re.compile(p) for p in pats] for role, pats in BANK_SLOTS.items()}
    series: dict = defaultdict(lambda: defaultdict(lambda: ([], [])))     # comp -> role -> (t, v)
    for d in days:
        with open(d / "metric" / "metric_container.csv", encoding="utf-8", newline="") as fh:
            rd = csv.reader(fh)
            next(rd)
            for ts, comp, kpi, val in rd:
                for role, pats in slots.items():
                    if any(p.search(kpi) for p in pats):
                        try:
                            series[comp][role][0].append(float(ts)); series[comp][role][1].append(float(val))
                        except ValueError:
                            pass
                        break
        log(f"  [bank] metrics {d.name}")
    comps = sorted(c for c in series if not c.startswith("docker"))
    faults = _openrca_faults(root / "record.csv", "BANK")
    rec = GridRecording("openrca-bank", t0, steps, comps, [f for f in faults if f.service in comps])
    for c in comps:
        g = np.full((steps, N_ROLES), np.nan, np.float32)
        for role, (t, v) in series[c].items():
            t, v = np.asarray(t), np.asarray(v)
            if role == "saturation":                     # several filesystems: the fullest one
                ut = np.unique(t)
                v = np.array([v[t == x].max() for x in ut]) if len(ut) < len(t) else v
                t = ut if len(ut) < len(t) else t
            g[:, R[role]] = to_grid(t, v, t0, steps, BANK_HOLD_S)
        rec.grid[c] = g
    buf = _LogBuf(t0, steps)
    n = 0
    for d in days:
        with open(d / "log" / "log_service.csv", encoding="utf-8", errors="replace", newline="") as fh:
            rd = csv.reader(fh)
            next(rd)
            for row in rd:
                if len(row) < 5 or row[2] not in rec.grid:
                    continue
                buf.add(row[2], float(row[1]), f"{row[3]} {row[4]}")
                n += 1
        log(f"  [bank] logs {d.name}: {n / 1e6:.1f}M lines read")
    rec.logs = buf.done()
    rec.notes = {"slots": BANK_SLOTS, "hold_s": BANK_HOLD_S, "fault_duration_s": OPENRCA_FAULT_S,
                 "days": [d.name for d in days], "log_lines_read": n,
                 "log_lines_kept": sum(len(v[1]) for v in rec.logs.values()),
                 "faults_dropped_unknown_component": len(faults) - len(rec.faults)}
    rec.save(cache)
    return rec


def load_or_build(kind: str, root: Path, cache: Path) -> GridRecording:
    cache = Path(cache)
    if (cache / "meta.json").exists():
        return GridRecording.load(cache)
    if kind.endswith("+traces"):
        from .traces import with_traces
        return with_traces(kind[: -len("+traces")], root, cache.parent)
    if kind.endswith("+deadtraces"):
        from .traces import with_traces
        return with_traces(kind[: -len("+deadtraces")], root, cache.parent, rule="dead")
    if kind.endswith("+aontraces"):
        from .traces import with_traces
        return with_traces(kind[: -len("+aontraces")], root, cache.parent, rule="aon")
    if kind.startswith("openrca-market"):
        return build_market(root, cache, kind[-1])
    if kind == "openrca-telecom":
        return build_telecom(root, cache)
    if kind == "aiops2025":
        from .aiops2025 import build_aiops2025
        return build_aiops2025(root, cache)
    return {"gaia": build_gaia, "openrca-bank": build_bank}[kind](root, cache)


# ------------------------------------------------------------------ OpenRCA Market
MARKET_SLOTS = {
    "cpu": [r"container_cpu_usage_seconds$", r"^system\.cpu\.pct_usage$"],
    "mem": [r"container_memory_usage_MB$", r"^system\.mem\.pct_usage$"],
    "rps": [r"container_network_receive_packets\.eth0$", r"^system\.net\.packets_in\.count$"],
    "p50": [r"container_network_transmit_packets\.eth0$", r"^system\.net\.packets_out\.count$"],
    "p95": [r"container_fs_reads_MB\./dev/vda$", r"^system\.io\.r_s$"],
    "p99": [r"container_fs_writes_MB\./dev/vda$", r"^system\.io\.w_s$"],
    "error_rate": [r"container_network_receive_errors\.eth0$", r"^system\.net\.packets_in\.error$"],
    "saturation": [r"container_threads$", r"^system\.disk\.pct_usage$"],
}
MARKET_HOLD_S = 120


def _market_service(name: str) -> str:
    """darius service = pod ('node-6.cartservice2-0' -> 'cartservice2-0') or node ('node-6')."""
    return name.split(".")[-1]


def _market_fault_target(component: str, level: str) -> str:
    """Service-level faults hit every pod of the service; the alert fires on its first pod."""
    return f"{component}-0" if level.strip() == "service" else component


def build_market(root: Path, cache: Path, bed: str) -> GridRecording:
    root = Path(root) / "Market" / f"cloudbed-{bed}"
    days = sorted((root / "telemetry").glob("20*"))
    t0 = int(dt.datetime.strptime(days[0].name, "%Y_%m_%d").replace(tzinfo=UTC8).timestamp())
    t1 = int(dt.datetime.strptime(days[-1].name, "%Y_%m_%d").replace(tzinfo=UTC8).timestamp()) + 86400
    steps = (t1 - t0) // STEP_S
    slots = {role: [re.compile(p) for p in pats] for role, pats in MARKET_SLOTS.items()}
    acc: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))   # svc -> role -> ts -> [v]
    for d in days:
        for fn in ("metric_container.csv", "metric_node.csv"):
            with open(d / "metric" / fn, encoding="utf-8", newline="") as fh:
                rd = csv.reader(fh)
                head = next(rd)
                ti, ci, ki, vi = (head.index(x) for x in ("timestamp", "cmdb_id", "kpi_name", "value"))
                for row in rd:
                    kpi = row[ki]
                    for role, pats in slots.items():
                        if any(p.search(kpi) for p in pats):
                            try:
                                acc[_market_service(row[ci])][role][float(row[ti])].append(float(row[vi]))
                            except ValueError:
                                pass
                            break
        log(f"  [market-{bed}] metrics {d.name}")
    svcs = sorted(acc)
    faults = _openrca_faults(root / "record.csv", f"MKT{bed}", _market_fault_target)
    rec = GridRecording(f"openrca-market-{bed}", t0, steps, svcs, [f for f in faults if f.service in svcs])
    for s in svcs:
        g = np.full((steps, N_ROLES), np.nan, np.float32)
        for role, by_t in acc[s].items():
            t = np.fromiter(by_t.keys(), float)
            v = np.array([np.mean(x) for x in by_t.values()])
            g[:, R[role]] = to_grid(t, v, t0, steps, MARKET_HOLD_S)
        rec.grid[s] = g
    buf = _LogBuf(t0, steps)
    n = 0
    for d in days:
        with open(d / "log" / "log_service.csv", encoding="utf-8", errors="replace", newline="") as fh:
            rd = csv.reader(fh)
            head = next(rd)
            ti, ci, vi = head.index("timestamp"), head.index("cmdb_id"), head.index("value")
            for row in rd:
                if len(row) <= vi:
                    continue
                s = _market_service(row[ci])
                if s in rec.grid:
                    buf.add(s, float(row[ti]), row[vi])
                    n += 1
        log(f"  [market-{bed}] logs {d.name}: {n / 1e6:.1f}M lines read")
    rec.logs = buf.done()
    rec.notes = {"slots": MARKET_SLOTS, "hold_s": MARKET_HOLD_S, "fault_duration_s": OPENRCA_FAULT_S,
                 "days": [d.name for d in days], "log_lines_read": n,
                 "log_lines_kept": sum(len(v[1]) for v in rec.logs.values()),
                 "service_level_faults_alert_on": "<service>-0",
                 "faults_dropped_unknown_component": len(faults) - len(rec.faults)}
    rec.save(cache)
    return rec


# ------------------------------------------------------------------ OpenRCA Telecom
# kind (cmdb_id prefix) -> metric file, {role: (kpi, counter)}. Counters (cumulative in the
# source) become per-second rates.
TELECOM_SLOTS = {
    "docker": ("metric_container.csv", {
        "cpu": ("container_cpu_used", False), "mem": ("container_mem_used", False),
        "rps": ("container_session_used", False), "p50": ("container_thread_running", False),
        "p95": ("container_thread_used_pct", False), "p99": ("container_fgct", False),
        "error_rate": ("container_fgc", False), "saturation": ("container_thread_total", False)}),
    "os": ("metric_node.csv", {
        "cpu": ("CPU_util_pct", False), "mem": ("Memory_used_pct", False),
        "rps": ("Incoming_network_traffic", False), "p50": ("Outgoing_network_traffic", False),
        "p95": ("Disk_io_util", False), "p99": ("ICMP_ping", False),
        "error_rate": ("Received_errors_packets", False), "saturation": ("Processor_load_1_min", False)}),
    "db": ("metric_service.csv", {
        "cpu": ("CPU_free_pct", False), "mem": ("MEM_Used_Pct", False),
        "rps": ("Call_Per_Sec", False), "p50": ("Sess_Active", False),
        "p95": ("DbTime", False), "p99": ("tnsping_result_time", False),
        "error_rate": ("On_Off_State", False), "saturation": ("Session_pct", False)}),
    "redis": ("metric_middleware.csv", {
        "cpu": ("used_cpu_sys", False), "mem": ("used_memory", False),
        "rps": ("instantaneous_ops_per_sec", False), "p50": ("connected_clients", False),
        "p95": ("instantaneous_input_kbps", False), "p99": ("instantaneous_output_kbps", False),
        "error_rate": ("rejected_connections", True), "saturation": ("total_connections_received", True)}),
}
TELECOM_HOLD_S = 180


def _telecom_kind(cmdb: str) -> str:
    return re.sub(r"_\d+$", "", cmdb)


def build_telecom(root: Path, cache: Path) -> GridRecording:
    root = Path(root) / "Telecom"
    days = sorted((root / "telemetry").glob("20*"))
    t0 = int(dt.datetime.strptime(days[0].name, "%Y_%m_%d").replace(tzinfo=UTC8).timestamp())
    t1 = int(dt.datetime.strptime(days[-1].name, "%Y_%m_%d").replace(tzinfo=UTC8).timestamp()) + 86400
    steps = (t1 - t0) // STEP_S
    want = {fn: {kpi: (role, ctr) for role, (kpi, ctr) in slots.items()} for kind, (fn, slots) in TELECOM_SLOTS.items()}
    acc: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))   # comp -> role -> ts -> [v]
    counters = {(kind, role) for kind, (_, slots) in TELECOM_SLOTS.items() for role, (_, c) in slots.items() if c}
    for d in days:
        for fn, kpis in want.items():
            f = d / "metric" / fn
            if not f.exists():
                continue
            with open(f, encoding="utf-8", newline="") as fh:
                rd = csv.reader(fh)
                head = next(rd)
                ni, ti, vi, ci = (head.index(x) for x in ("name", "timestamp", "value", "cmdb_id"))
                for row in rd:
                    hit = kpis.get(row[ni])
                    if hit is None:
                        continue
                    comp = row[ci]
                    if TELECOM_SLOTS.get(_telecom_kind(comp), ("",))[0] != fn:
                        continue
                    try:
                        acc[comp][hit[0]][float(row[ti]) / 1000.0].append(float(row[vi]))
                    except ValueError:
                        pass
        log(f"  [telecom] metrics {d.name}")
    comps = sorted(acc)
    faults = _openrca_faults(root / "record.csv", "TEL")
    rec = GridRecording("openrca-telecom", t0, steps, comps, [f for f in faults if f.service in comps])
    for c in comps:
        g = np.full((steps, N_ROLES), np.nan, np.float32)
        for role, by_t in acc[c].items():
            t = np.fromiter(by_t.keys(), float)
            v = np.array([np.mean(x) for x in by_t.values()])      # several series per KPI: mean
            g[:, R[role]] = to_grid(t, v, t0, steps, TELECOM_HOLD_S, (_telecom_kind(c), role) in counters)
        rec.grid[c] = g
    rec.logs = {}
    rec.notes = {"slots": {k: {"file": fn, **{r: kc[0] + (" (rate)" if kc[1] else "") for r, kc in sl.items()}}
                           for k, (fn, sl) in TELECOM_SLOTS.items()},
                 "hold_s": TELECOM_HOLD_S, "fault_duration_s": OPENRCA_FAULT_S, "days": [d.name for d in days],
                 "logs": "none in the dataset",
                 "faults_dropped_unknown_component": len(faults) - len(rec.faults)}
    rec.save(cache)
    return rec
