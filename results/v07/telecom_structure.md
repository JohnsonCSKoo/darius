# OpenRCA Telecom: structural facts (v0.7 test set)

Recorded before any v0.7 replay, and before Telecom was queried, replayed or scored. Telecom stays unseen until `dev_choice.json` is written. The only data looked at here is which KPIs exist, whether a series varies or is cumulative on one normal day (2020-05-22, used to set the slot mapping), where data is present, and the fault list in `record.csv`.

Source: OpenRCA Google Drive, `Telecom.zip` (3.07 GB; 17.7 GB unzipped, 17.05 GB of it traces). Loader: `build_telecom` in `src/darius/bench/recordings.py`. Cache: `darius-data/cache/openrca-telecom`.

## Span and gaps

- 15 recorded days: 2020-04-11, 04-20 to 04-23, and 05-22 to 05-31.
- **Each day holds only 00:00–06:00 (UTC+8).** This is in the source files, not the loader: every metric file of a day runs from 00:00 to 05:59.
  - So there are 3.8 days of data in a 51-day calendar span.
  - Between days there are 18 h gaps. Between blocks: 9 days after 04-11, and 29 days after 04-23.
- No component has less than 50% coverage of the recorded hours.
- No fault falls where its component has no data in the 5 minutes before the alert.
- No logs.

## Components (55) and slot mapping

| Kind | Components | Metric file | Slots that vary on a normal day |
| --- | --- | --- | --- |
| db | 13 (`db_001`–`db_013`) | metric_service.csv | 7 of 8 (`On_Off_State` varies on 2 of 13) |
| docker | 8 | metric_container.csv | **2 of 8** (CPU and memory; sessions, threads and GC are constant) |
| os | 22 | metric_node.csv | 6 of 8 (`ICMP_ping` varies on 30%; `Received_errors_packets` never, and is 60% covered) |
| redis | 12 | metric_middleware.csv | 6 of 8 (rejected connections and blocked clients never vary) |

The mapping (`TELECOM_SLOTS`) was set from KPI names, from which KPIs vary, and from which are cumulative (redis `rejected_connections` and `total_connections_received`, turned into rates). Samples arrive every 60 s (disk every ~35 s), and are held for 180 s.

## Faults (51, all kept)

| Type | Level | Component kind | Count | Possible repeats |
| --- | --- | --- | --- | --- |
| CPU fault | pod | docker | 19 | 18 |
| network delay | node | os | 13 | 12 |
| network loss | node | os | 7 | 6 |
| db connection limit | service | db | 7 | 6 |
| db close | service | db | 5 | 4 |

- 46 possible repeats, before holdouts.
- Faulted components: `db_003` (7), `os_021` (6), `db_007` (5), `os_018` (5), docker 1–8 (1–4 each), `os_020`, `os_017` (3), `os_009` (2), `os_001` (1).
- 6 faults fall on the first day (04-11), with no history before them. Fault ends are not given; as for Bank, they are taken as start + 10 min.

## Consequences for a replay (structure only)

- The seasonal baseline has 1–3 h lags inside a day and 24 h lags between consecutive days. It has 168 h lags only from 05-29 on. The first day self-baselines.
- With only 6 h a day, background-alert sampling (8 a day) and self-calibration draw on less history than on Bank or Market.

## Traces (step 4)

`trace_span.csv`, one per day: `callType, startTime, elapsedTime (ms), success, traceId, id, pid, cmdb_id, dsName, serviceName`. One full day (05-22) has 8.9 M spans over the 6 h.

| Call type | Spans per 10 s | Caller (`cmdb_id`) | Callee |
| --- | --- | --- | --- |
| JDBC | 1,844 | docker_001–008 | `dsName` = db_003, db_007, db_009 |
| LOCAL | 1,418 | docker_001–008 | local methods; some carry `dsName` |
| CSF, RemoteProcess | 355 each | docker (CSF also os_021, os_022) | csf_001–005 |
| OSB, FlyRemote | 72 each | os_021/022, docker 1–4 | osb_001, fly_remote_001 |

- **Latency (p50/p95/p99):** derivable every 10 s for all 8 docker containers (about 100–280 spans per step each), and per callee for db_003, db_007 and db_009 (140–990 JDBC spans per step).
- **Error rate:** derivable from `success`, but errors are rare: 3,751 of 8.9 M spans failed that day, mostly CSF and LOCAL.
- **Coverage of faults:** traces cover the components of all 19 CPU faults (docker) and all 12 db faults (db_003, db_007). Of the 20 network faults on os hosts, only the 6 on os_021 are covered.

## Bank and Market traces (for comparison)

| | Bank | Market cloudbed-1 | Telecom |
| --- | --- | --- | --- |
| Trace volume | 21.9 GB (10 days) | 5.4 GB (2 beds × 2 days) | 17.05 GB (15 × 6 h) |
| Status per span | none | `status_code` (gRPC/HTTP; ~48 errors in 2 M) | `success` |
| Components covered | 8 of 14 (IG, MG, Tomcat), plus 4 `docker*` not in the loader | 40 of 48 pods (nodes not covered) | 8 docker + 2 os as callers, 3 db as callees, of 55 |
| Spans per 10 s per component | 12–24 | median ~3, quietest pods 0.1–0.2 | 100–990 |
| p50/p95/p99 | yes, per step | yes, but only over ~60 s windows for most pods | yes, per step |
| Error rate | no | yes, rare | yes, rare |
| Service-level metric file | `metric_app.csv`: mean response time and success rate per "ServiceTest1–11", not mappable to components | `metric_service.csv`: mean response time and success rate per service, not per pod | `metric_app.csv`: per `osb_001` etc. |
