"""darius command line.

  darius serve  --data ./data [--port 8090] [--prometheus prom.json]
  darius label  --data ./data --id INC-1 --service api --from 2026-01-05T10:00 --to 2026-01-05T10:40 [--title ..] [--url ..]
  darius import-alerts --data ./data alerts.json
  darius demo   [--data DIR]
  darius bench  [--days 14 --services 10 --per-type 10 --out results]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def cmd_serve(a):
    import uvicorn
    from .server import create_app
    app = create_app(a.data)
    if a.prometheus:
        from .prometheus import PrometheusPoller
        PrometheusPoller.from_file(app.state.engine, a.prometheus).start()
    uvicorn.run(app, host=a.host, port=a.port)


def cmd_label(a):
    from .alerts import to_epoch
    from .engine import Engine
    from .store import Incident
    eng = Engine(a.data)
    n = eng.label(Incident(a.id, a.service, to_epoch(a.start), to_epoch(a.end), a.title or "", a.url or ""), calibrate=False)
    eng.calibrate(); eng.close()                  # a background thread would die with this process
    print(f"labelled {a.id}: {n} windows copied into the incident library")


def cmd_import_alerts(a):
    """Import resolved alerts (a JSON list of Alertmanager alerts with startsAt/endsAt) as incidents,
    one per firing. Importing the same firing again updates it."""
    from .alerts import capture, occurrence_id, to_epoch
    from .engine import Engine
    from .server import _service_of
    from .store import Incident
    eng = Engine(a.data)
    alerts = json.loads(Path(a.file).read_text())
    if isinstance(alerts, dict):
        alerts = alerts.get("alerts", [])
    n = 0
    for al in alerts:
        labels = al.get("labels", {})
        svc = _service_of(labels)
        if not svc or not al.get("endsAt") or al["endsAt"].startswith("0001"):
            continue
        start = to_epoch(al["startsAt"])
        old = eng.store.incidents.get(al.get("fingerprint"))          # earlier versions used the bare fingerprint
        inc_id = old.id if old is not None and old.start == start else occurrence_id(al, start)
        eng.label(Incident(inc_id, svc, start, to_epoch(al["endsAt"]), labels.get("alertname", ""),
                           al.get("generatorURL", ""), {"alerts": [capture(al)]}), calibrate=False)
        n += 1
    if n:
        eng.calibrate()
    eng.close()
    print(f"imported {n} incidents")


def cmd_demo(a):
    """Stream a simulated fleet through the engine, label incidents as they resolve,
    then fire an alert on a repeat and on a benign deploy."""
    from .engine import Engine
    if a.data:
        return _demo(a, Engine(a.data))
    from .bench.scratch import scratch_engine
    with scratch_engine("darius-demo-") as eng:
        _demo(a, eng)
    print("\n(temporary data deleted; use --data DIR to keep it)")


def _demo(a, eng):
    from .config import ROLES
    from .notify import slack_text
    from .sim import simulate
    from .store import Incident

    ds = simulate(days=a.days, n_services=a.services, per_type=2, seed=a.seed)
    by_type: dict[str, list[dict]] = {}
    for inc in sorted(ds.incidents, key=lambda i: i["start"]):
        by_type.setdefault(inc["type"], []).append(inc)
    target = max((v[-1] for v in by_type.values() if len(v) > 1), key=lambda i: i["alert_ts"])
    deploy = next((c for c in ds.confounders if c["kind"] == "deploy" and c["ts"] < target["alert_ts"]), None)
    print(f"data dir: {eng.root}")
    print(f"simulated {len(ds.services)} services x {ds.days} days, {len(ds.incidents)} incidents; "
          f"replaying up to the alert for {target['id']} ({target['type']} on {target['service']})")

    logs = {s: {} for s in ds.services}
    for s in ds.services:
        for st, line in ds.logs[s]:
            logs[s].setdefault(st, []).append(line)
    pending = sorted([i for i in ds.incidents if i["id"] != target["id"]], key=lambda i: i["end"])
    end_step = (target["alert_ts"] - ds.ts0) // 10 + 1
    shown_deploy = False
    t0 = time.time()
    for step in range(end_step):
        ts = ds.step_ts(step)
        for s in ds.services:
            eng.ingest_metrics(s, ts, dict(zip(ROLES, ds.metrics[s][step].tolist())))
            if step in logs[s]:
                eng.ingest_logs(s, ts, logs[s][step])
        while pending and pending[0]["end"] + 600 <= ts:
            i = pending.pop(0)
            eng.label(Incident(i["id"], i["service"], i["start"], i["end"], title=i["type"].replace("_", " "),
                               url=f"https://runbooks.example/{i['type']}"), calibrate=False)
        if deploy and not shown_deploy and ts >= deploy["ts"] + 10:
            eng.flush(deploy["service"], ts)
            print(f"\ncalibrated threshold: {json.dumps(eng.calibrate())}")
            print("\n--- alert on a benign deploy -----------------------------------------")
            print(slack_text("HighCPU", eng.query(deploy["service"])))
            shown_deploy = True
        if step % 8640 == 0 and step:
            print(f"  day {step // 8640} replayed ({time.time() - t0:.0f}s)")
    eng.flush(target["service"], target["alert_ts"] + 10)
    print(f"\ncalibrated threshold: {json.dumps(eng.calibrate())}")
    print(f"\n--- alert on {target['service']} (truth: {target['type']}, earlier occurrences: "
          f"{[i['id'] for i in by_type[target['type']][:-1]]}) ---")
    res = eng.query(target["service"])
    print(slack_text("ServiceDegraded", res))
    print("\nstore:", json.dumps(eng.store.stats(), indent=1))
    eng.save()


def cmd_bench(a):
    from .bench.run import main
    main(days=a.days, services=a.services, per_type=a.per_type, seed=a.seed, dev_seed=a.dev_seed, out=a.out,
         skip_index=a.skip_index)


def cmd_bench_rcaeval(a):
    """darius bench-rcaeval RE1-OB=path/to/RE1-OB RE1-SS=path/to/RE1-SS [--from-results results/results.json]"""
    from .bench.rcaeval import run
    systems = {}
    for spec in a.systems:
        name, _, path = spec.partition("=")
        systems[name] = Path(path)
    pen, w, mode, v03 = a.penalty, a.w_metrics, a.mode, None
    if a.from_results and Path(a.from_results).exists():
        R = json.loads(Path(a.from_results).read_text())
        chosen = R["chosen"]
        pen, w = chosen["background_penalty"], chosen["w_metrics"]
        mode = chosen.get("background_mode", "subtract")
        v03 = R.get("v03", {}).get("params")
    run(systems, Path(a.out), penalty=pen, w_metrics=w, mode=mode, v03_params=v03)


def cmd_bench_realdev(a):
    """darius bench-realdev --dev RE1-OB=path RE1-SS=path RE2-SS=path"""
    from .bench.realdev import main as realdev
    name, _, path = a.dev.partition("=")
    tests = {}
    for spec in a.tests:
        n, _, pth = spec.partition("=")
        tests[n] = Path(pth)
    realdev((name, Path(path)), tests, Path(a.out), synthetic=not a.no_synthetic)


def cmd_bench_replay(a):
    """darius bench-replay gaia=DIR openrca-bank=DIR ... (raw data roots; cached after the first run)"""
    from .bench.replay import main as replay_main
    specs = {}
    for spec in a.recordings:
        n, _, pth = spec.partition("=")
        specs[n] = Path(pth)
    replay_main(specs, Path(a.cache), Path(a.out), jobs=a.jobs, holdouts=not a.no_holdouts, max_days=a.max_days,
                baseline=a.baseline)


def main(argv=None):
    p = argparse.ArgumentParser(prog="darius", description="telemetry deja vu engine")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve"); s.add_argument("--data", required=True)
    s.add_argument("--host", default="0.0.0.0"); s.add_argument("--port", type=int, default=8090)
    s.add_argument("--prometheus", help="JSON file mapping services/roles to PromQL"); s.set_defaults(fn=cmd_serve)

    s = sub.add_parser("label"); s.add_argument("--data", required=True); s.add_argument("--id", required=True)
    s.add_argument("--service", required=True); s.add_argument("--from", dest="start", required=True)
    s.add_argument("--to", dest="end", required=True); s.add_argument("--title"); s.add_argument("--url")
    s.set_defaults(fn=cmd_label)

    s = sub.add_parser("import-alerts"); s.add_argument("--data", required=True); s.add_argument("file")
    s.set_defaults(fn=cmd_import_alerts)

    s = sub.add_parser("demo"); s.add_argument("--data"); s.add_argument("--days", type=int, default=4)
    s.add_argument("--services", type=int, default=3); s.add_argument("--seed", type=int, default=12)
    s.set_defaults(fn=cmd_demo)

    s = sub.add_parser("bench"); s.add_argument("--days", type=int, default=14)
    s.add_argument("--services", type=int, default=10); s.add_argument("--per-type", type=int, default=10)
    s.add_argument("--seed", type=int, default=42); s.add_argument("--dev-seed", type=int, default=7)
    s.add_argument("--out", default="results")
    s.add_argument("--skip-index", action="store_true"); s.set_defaults(fn=cmd_bench)

    s = sub.add_parser("bench-rcaeval", help="benchmark on RCAEval recordings")
    s.add_argument("systems", nargs="+", help="NAME=DIR, e.g. RE1-OB=data/RE1-OB")
    s.add_argument("--out", default="results"); s.add_argument("--from-results", default="results/results.json",
                                                              help="take penalty/weights chosen on the synthetic dev split")
    s.add_argument("--penalty", type=float, default=0.0); s.add_argument("--w-metrics", type=float, default=0.6)
    s.add_argument("--mode", default="subtract"); s.set_defaults(fn=cmd_bench_rcaeval)

    s = sub.add_parser("bench-realdev", help="tune on one RCAEval system, score the others")
    s.add_argument("--dev", required=True, help="NAME=DIR of the dev system, e.g. RE1-OB=data/RE1-OB")
    s.add_argument("tests", nargs="+", help="NAME=DIR test systems")
    s.add_argument("--out", default="results/v04"); s.add_argument("--no-synthetic", action="store_true")
    s.set_defaults(fn=cmd_bench_realdev)

    s = sub.add_parser("bench-replay", help="stream multi-week recordings through the engine")
    s.add_argument("recordings", nargs="+",
                   help="KIND=DIR with KIND in gaia, openrca-bank, openrca-market-1, openrca-market-2, openrca-telecom, aiops2025")
    s.add_argument("--cache", required=True, help="where the preprocessed recordings are kept")
    s.add_argument("--out", default="results/v06/replay"); s.add_argument("--jobs", type=int, default=4)
    s.add_argument("--baseline", default="shift", help="seasonal baseline mode (v05, between, shift, between+shift)")
    s.add_argument("--no-holdouts", action="store_true"); s.add_argument("--max-days", type=float)
    s.set_defaults(fn=cmd_bench_replay)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
