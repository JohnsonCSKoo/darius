# Candidates for a new held-out test set (v0.8)

**What a candidate needs:**
- Multi-day, continuous per-service metrics.
- Fault types that repeat.
- Labels with times, component and type.
- No overlap with anything darius has seen: GAIA, OpenRCA Bank, Market and Telecom, and RCAEval.

**Left out, as asked:** RCAEval clips, RootLine snapshots, and READ-Bench's telecom_ts (provenance not checked).

Nothing below has been downloaded. The facts come from each dataset's paper, repository or record, and anything not stated there is marked as such.

## Ranked

### 1. 2025 CCF AIOps Challenge (HipsterShop on Kubernetes with TiDB). Best fit, but continuity still needs checking.

- **System:** HipsterShop (Google's Online Boutique demo, the same application as OpenRCA Market) on a self-hosted Kubernetes cluster of 8 VMs.
  - 10 services × 3 pods, plus three TiDB components (PD, TiKV, TiFlash) and Redis.
  - This is a different deployment, year and stack from Market's 2022 cloudbeds, so it is a new recording, though not a new application.
- **Span:** "18 calendar days" in June 2025. Data is laid out "per day × hour; shared across cases": a solution's code reads `data/raw/2025-06-*/{metric,trace,log}-parquet/`.
  - That suggests continuous telemetry rather than per-case windows. No source says so outright, and none says whether every hour is present.
- **Metrics:**
  - APM per service: error_ratio, request, response, rrt, timeout. These are live latency and error signals, which Market lacked.
  - Pod: 9 metrics (cpu, memory, network, filesystem).
  - Node: 16 metrics. TiDB: 20 metrics.
  - Jaeger traces and Filebeat logs are also included.
  - Sampling interval: not stated.
- **Faults:**
  - 400 cases across 9 categories and 18 types, at service, pod and node level, injected with Chaos Mesh.
  - Every type repeats, with 13–45 cases each (for example pod failure 45, node memory stress 38, jvm cpu 13).
- **Labels:** uuid, fault_category, fault_type, instance, start_time and end_time per case. In the challenge input, times are in the description text, and the type and instance are in the ground truth.
- **Size and access:**
  - About 11.9 GB: 2,835 Parquet files and 269 M rows.
  - Hosted at aiops.cn ([AgenticOpsEval](https://www.aiops.cn/gitlab/aiops-live-benchmark/agenticopseval), with the [challenge page](https://challenge.aiops.cn/home/competition/1963605668447416345) as a fallback). Registration may be needed.
  - **Licence not stated.**
- **Sources:**
  - [arXiv 2606.29193](https://arxiv.org/html/2606.29193) (Table 2, per-type counts)
  - [MicroRCA-Agent](https://github.com/tangpan360/MicroRCA-Agent) (data layout)
- **To check before picking:**
  - That every hour of the 18 days is present.
  - The sampling interval.
  - The licence.

### 2. Exathlon (Spark streaming, 2.5 months). Long, with repeated types, but a different kind of system.

- **System:** 10 Spark streaming applications on a cluster. "Around 100 repeated executions" were recorded over 2.5 months; 93 traces remain after pruning.
- **Metrics:** about 2,283 Spark and OS metrics per trace (driver and executors). They would need a role mapping: cpu and memory exist, but there is no request latency.
- **Faults:** 6 anomaly types (for example misbehaving inputs, resource contention, process failure), each injected many times across traces. Labels give the root-cause interval and the extended-effect interval for each instance.
- **Fit:**
  - Each trace is one execution of one job, lasting hours to days.
  - It isn't one continuous fleet. A replay would treat each job as a service and its traces in time order as its history.
  - Further from darius's microservice setting than candidate 1.
- **Licence:** CC BY-NC-SA 4.0.
- **Source:** [github.com/exathlonbenchmark/exathlon](https://github.com/exathlonbenchmark/exathlon), [paper](https://arxiv.org/abs/2010.05073)

### 3. DejaVu dataset D (Train-Ticket, 64 services). Built for recurring failures, but probably windowed.

- **Faults:** 156 failures in 23 classes (8 ChaosMesh fault types: CPU and memory stress, pod failure, packet corrupt, loss and delay), injected on a 4-node Kubernetes cluster.
- **Span:** file names in the release run from 2022-02-10 to 2022-03-05, about 24 days. But the collection script records each experiment from 1 h before to 10 min after the injection.
  - So the metrics are probably per-failure windows, about 156 × 70 min, and not continuous. That would be the RCAEval problem again.
- **Metrics:** 29 cAdvisor pod metrics at 60 s, plus span-derived service metrics.
- **Size and licence:** 829 MB (plus 3.3 GB of raw data). CC BY 4.0.
- **Source:** [Zenodo 6955909](https://zenodo.org/records/6955909), [paper](https://arxiv.org/abs/2207.09021)
- Worth a cheap check: download `D.zip` and see whether the metric timestamps are continuous.

### 4. LEMMA-RCA Cloud Computing. Weak.

- **What it has:**
  - 6 real fault types (for example cryptojacking, a GitOps mistake, a configuration change failure).
  - 1 s CloudWatch metrics on EC2 nodes and pods, with logs.
- **Unknowns:** the number of fault episodes, and whether any type repeats.
- **Size and licence:** 540 GB. CC BY-ND 4.0 per the project page; the Hugging Face card says CC BY-NC 4.0.
- **Source:** [lemma-rca.github.io](https://lemma-rca.github.io/docs/data.html), [arXiv 2406.05375](https://arxiv.org/abs/2406.05375)

## Not usable

| Dataset | Why not |
| --- | --- |
| DejaVu A and B | A is "a production microservice system of a major ISP": 27 components (8 Docker, 3 DB, 6 OS) and faults such as CPU exhaustion, packet loss/delay, DB session limit/halt. That is the structure of OpenRCA Telecom. B is "a commercial bank", with the faults of OpenRCA Bank. Very likely the same AIOps-challenge data darius has already seen. |
| DejaVu C | One component (an Oracle database), and each failure class has only one failure unit. |
| LEMMA-RCA Product Review | 4 faults of 4 different types: no repeats. |
| RCA100 (Tianchi 2025) | Per-task self-contained slices, not continuous. 13 of 28 types occur once. |
| IBM Cloud Console (arXiv 2411.09047) | 4.5 months continuous, but its 25 anomalies have no type or component. |
| 2024 CCF AIOps Challenge | Operations documents and questions, not telemetry. |

## Recommendation

Candidate 1, after a structural check of hour coverage, sampling and licence. It's the only one that is multi-week, continuous by its layout, and microservice-shaped, with every fault type repeating (13–45 times) and live latency and error metrics.

- **Caution:** it shares its application with Market (dev). That makes it a test of a new deployment of a known application, not of a new application.
- **Download:** it needs your go, and possibly a registration at aiops.cn.
