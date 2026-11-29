"""Trace-derived latency and error roles for the OpenRCA recordings (v0.7, experiment b).

The rule was fixed before any replay used it (results/v07/dev_protocol.md):

  per component and 10 s step, over the spans that component served in the trailing
  TRACE_WINDOW_S seconds (span start time):
    p50, p95, p99   span duration percentiles
    error_rate      fraction of spans whose status is not OK, where spans carry a status
                    (Market: gRPC 0, "OK" / "Ok" or HTTP 2xx-3xx = OK; Telecom: success = True; Bank has
                    no status, so its error_rate slot keeps its metric proxy)
  A step with no span in the window is missing (NaN).

They replace the proxy metrics in those slots on application components only: Bank app
servers (the components traces cover), Market pods, Telecom docker containers. Hosts
(Market nodes, Telecom os), databases and redis keep their metric mapping.

Aggregation streams the CSVs (from the zips for Bank and Market) once and caches the
per-step values in <cache>/traces-<kind>/traces.npz; `with_traces` merges them into a
copy of the base recording, cached as <kind>+traces.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from array import array
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from ..config import ROLES, STEP_S
from .run import log

TRACE_WINDOW_S = 60
LAT_SLOTS = ("p50", "p95", "p99")
SOURCES = {
    "openrca-bank": {"zip": "Bank.zip", "member": r"^Bank/telemetry/\d{4}_\d\d_\d\d/trace/trace_span\.csv$",
                     "ts": "timestamp", "comp": "cmdb_id", "dur": "duration", "status": None},
    "openrca-market-1": {"zip": "Market.zip", "member": r"^Market/cloudbed-1/telemetry/.*/trace/trace_span\.csv$",
                         "ts": "timestamp", "comp": "cmdb_id", "dur": "duration", "status": "status_code"},
    "openrca-market-2": {"zip": "Market.zip", "member": r"^Market/cloudbed-2/telemetry/.*/trace/trace_span\.csv$",
                         "ts": "timestamp", "comp": "cmdb_id", "dur": "duration", "status": "status_code"},
    "openrca-telecom": {"glob": "data/Telecom/telemetry/*/trace/trace_span.csv",
                        "ts": "startTime", "comp": "cmdb_id", "dur": "elapsedTime", "status": "success"},
}


def status_ok(kind: str, s: str) -> bool:
    if kind == "openrca-telecom":
        return s.strip() == "True"
    s = s.strip()
    return s.lower() in ("", "0", "ok") or (len(s) == 3 and s[0] in "23")


def applies_to(kind: str, comp: str) -> bool:
    """Application components only (see the module docstring)."""
    if kind.startswith("openrca-market"):
        return not comp.startswith("node-")
    if kind == "openrca-telecom":
        return comp.startswith("docker_")
    return not comp.startswith("docker")          # Bank: the loader's components (dockerA1.. are not in it)


DEAD_SLOTS = LAT_SLOTS + ("error_rate",)
DEAD_MIN_FINITE = 0.10            # a slot finite on fewer of the component's present steps is missing
DEAD_FAULT_PAD_S = 3600           # steps this close to one of the component's faults are not "normal"


def dead_slots(rec, comp: str) -> list[str]:
    """v0.8 rule (b): the latency/error slots of `comp` that are missing or constant on its
    first recorded day (calendar day of its first step with any data), counting only steps
    with data on that component and more than an hour from any of its faults."""
    from ..config import DAY_S
    g = rec.grid.get(comp)
    if g is None:
        return list(DEAD_SLOTS)
    present = np.isfinite(g).any(axis=1)
    if not present.any():
        return list(DEAD_SLOTS)
    ts = rec.t0 + np.arange(len(g), dtype=np.int64) * STEP_S
    day = ts[np.argmax(present)] // DAY_S
    sel = present & (ts // DAY_S == day)
    for f in rec.faults:
        if f.service == comp:
            sel &= ~((ts >= f.start - DEAD_FAULT_PAD_S) & (ts <= f.end + DEAD_FAULT_PAD_S))
    if not sel.any():
        sel = present & (ts // DAY_S == day)
    R = {r: i for i, r in enumerate(ROLES)}
    out = []
    for slot in DEAD_SLOTS:
        v = g[sel, R[slot]]
        fin = np.isfinite(v)
        if fin.mean() < DEAD_MIN_FINITE or np.ptp(v[fin]) == 0:
            out.append(slot)
    return out


def slots_for(rule: str, dead) -> set:
    """The slots that take trace values: "all" every latency/error slot (v0.7), "dead" the dead
    ones (v0.8), "aon" the dead ones, widened to all three latency slots if any is dead (v0.9)."""
    if rule == "all":
        return set(DEAD_SLOTS)
    d = set(dead)
    if rule == "aon" and d & set(LAT_SLOTS):
        d |= set(LAT_SLOTS)
    return d


def _files(kind: str, openrca_root: Path):
    src = SOURCES[kind]
    if "zip" in src:
        z = zipfile.ZipFile(openrca_root / src["zip"])
        for name in sorted(n for n in z.namelist() if re.match(src["member"], n)):
            with z.open(name) as fh:
                yield name, io.TextIOWrapper(fh, encoding="utf-8", errors="replace", newline="")
    else:
        for p in sorted(openrca_root.glob(src["glob"])):
            with open(p, encoding="utf-8", errors="replace", newline="") as fh:
                yield str(p), fh


def _finalize(out: dict, rows: dict, t0: int, steps: int, has_status: bool):
    w = TRACE_WINDOW_S // STEP_S
    for comp, (k, d, e) in rows.items():
        k = np.frombuffer(k, np.int64)
        d = np.frombuffer(d, np.float32)
        e = np.frombuffer(e, np.int8)
        keep = (k >= 0) & (k < steps)
        k, d, e = k[keep], d[keep], e[keep]
        if not len(k):
            continue
        o = np.argsort(k, kind="stable")
        k, d, e = k[o], d[o], e[o]
        g = out.get(comp)
        if g is None:
            g = out[comp] = np.full((steps, 5), np.nan, np.float32)
        for s in range(int(k[0]), min(int(k[-1]) + w, steps)):
            lo, hi = np.searchsorted(k, s - w + 1, "left"), np.searchsorted(k, s, "right")
            if hi <= lo:
                continue
            seg = d[lo:hi]
            g[s, :3] = np.percentile(seg, (50, 95, 99))
            if has_status:
                g[s, 3] = float(np.mean(e[lo:hi]))
            g[s, 4] = hi - lo


def aggregate(kind: str, openrca_root: Path, cache_root: Path) -> Path:
    """Stream the trace files once; save {comp: (steps, 5) [p50 p95 p99 err_frac n_spans]}."""
    out_dir = Path(cache_root) / f"traces-{kind}"
    f = out_dir / "traces.npz"
    if f.exists():
        return f
    meta = json.loads((Path(cache_root) / kind / "meta.json").read_text())
    t0, steps = meta["t0"], meta["steps"]
    src = SOURCES[kind]
    has_status = src["status"] is not None
    out: dict = {}
    statuses: Counter = Counter()
    n_rows = n_bad = 0
    for name, fh in _files(kind, Path(openrca_root)):
        rd = csv.reader(fh)
        head = next(rd)
        ti, ci, di = head.index(src["ts"]), head.index(src["comp"]), head.index(src["dur"])
        si = head.index(src["status"]) if has_status else None
        rows = defaultdict(lambda: (array("q"), array("f"), array("b")))
        n0 = n_rows
        for r in rd:
            try:
                k = (int(float(r[ti])) // 1000 - t0) // STEP_S
                dur = float(r[di])
            except (ValueError, IndexError):
                n_bad += 1
                continue
            ks, ds, es = rows[r[ci]]
            ks.append(k)
            ds.append(dur)
            if si is not None:
                st = r[si]
                statuses[st] += 1
                es.append(0 if status_ok(kind, st) else 1)
            else:
                es.append(0)
            n_rows += 1
        _finalize(out, rows, t0, steps, has_status)
        log(f"  [traces {kind}] {name}: {(n_rows - n0) / 1e6:.1f}M spans, {len(rows)} components")
    out_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(f, **out)
    (out_dir / "meta.json").write_text(json.dumps({
        "kind": kind, "window_s": TRACE_WINDOW_S, "spans": n_rows, "unparsed_rows": n_bad,
        "components": {c: {"steps_with_spans": int(np.isfinite(g[:, 0]).sum()),
                           "median_spans_per_window": float(np.nanmedian(g[:, 4]))} for c, g in sorted(out.items())},
        "status_values": dict(statuses.most_common(30))}, indent=1))
    return f


def with_traces(kind: str, openrca_root: Path, cache_root: Path, rule: str = "all"):
    """The base recording with trace roles merged in, cached as <kind>+traces (rule "all", v0.7:
    trace values replace every latency/error slot) or <kind>+deadtraces (rule "dead", v0.8:
    only the slots dead_slots() finds missing or constant on the component's first day) or
    <kind>+aontraces (rule "aon", v0.9: a component's three latency slots are all span-derived
    if any of them is dead, else all keep their proxies; the error slot follows rule "dead")."""
    from .recordings import GridRecording, load_or_build
    suffix = {"all": "+traces", "dead": "+deadtraces", "aon": "+aontraces"}[rule]
    cache = Path(cache_root) / f"{kind}{suffix}"
    if (cache / "meta.json").exists():
        return GridRecording.load(cache)
    rec = load_or_build(kind, Path(openrca_root), Path(cache_root) / kind)
    tr = np.load(aggregate(kind, openrca_root, cache_root))
    has_status = SOURCES[kind]["status"] is not None
    R = {r: i for i, r in enumerate(ROLES)}
    applied = {}
    for comp in rec.services:
        if comp not in tr.files or not applies_to(kind, comp):
            continue
        g, t = rec.grid[comp].copy(), tr[comp]
        dead = slots_for(rule, dead_slots(rec, comp) if rule != "all" else ())
        slots = []
        for j, role in enumerate(LAT_SLOTS):
            if role in dead:
                g[:, R[role]] = t[:, j]
                slots.append(role)
        if has_status and "error_rate" in dead:
            g[:, R["error_rate"]] = t[:, 3]
            slots.append("error_rate")
        rec.grid[comp] = g
        if slots:
            applied[comp] = {"coverage": float(np.isfinite(t[:, 0]).mean()), "slots": slots}
    rec.name = f"{kind}{suffix}"
    rec.notes = {**rec.notes, "traces": {"rule": f"src/darius/bench/traces.py ({rule})", "window_s": TRACE_WINDOW_S,
                                         "slots": list(LAT_SLOTS) + (["error_rate"] if has_status else []),
                                         "components_coverage": applied}}
    rec.save(cache)
    log(f"  [traces {kind}] merged into {len(applied)} of {len(rec.services)} components")
    return rec
