# How it works

The pipeline, the scoring and the storage, with the settings that control each part (`src/darius/config.py`). Why each setting has its value is in [findings.md](findings.md).

```
metrics -> 10 s steps -> seasonal robust z-score (level-corrected after a sustained shift)
                         -> 30 levels + 0.3 x 29 deltas per role -> 256-d
logs ----> Drain3 templates (hosts/IPs/IDs masked) -> TF-IDF counts -> hashed 128-d
                 |
   hot tier (exact) -> daily RaBitQ segments -> weekly (thinned) -> dropped at retention
   incident library (labelled windows, exact, permanent)
                 |
alert -> last 3 windows -> library score per incident (fused 0.5 metrics / 0.5 logs, x magnitude term)
      -> minus best score against unlabelled history (one FlatView scan, x magnitude term)
      -> rerank darius's top 20 by DTW on raw z windows
      -> list the first incident of each fault type, up to 3     -> Slack / annotations / JSON
      -> mark `confident`: own score >= self-calibrated threshold, unless the ratio veto applies
```

- **Background contrast:** a failure shape that normal history is full of, such as traffic surges or quiet periods, is not evidence of a repeat. The incident score is reduced by the best match in unlabelled history.
- **Self-calibrated threshold:** darius scores about 200 of its own anomalous-but-unlabelled windows (peak |z| ≥ 3) and sets the threshold at their 95th percentile. It recalibrates after each label and at each daily seal (`POST /v1/admin/calibrate` forces a run). One fixed threshold does not transfer between deployments; see findings.
- **Seasonal baseline** (`baseline = "shift"`, round 6): when a metric has sat more than 3 scales away from its seasonal baseline on the same side for 3 whole hours (a restart, a redeploy), its level is taken from those hours instead, until the seasonal baseline catches up. A short fault is not absorbed.
- **Hybrid scoring.** Each part is a config switch. Round 4 defaults were chosen on RCAEval RE1-OB, with a self-calibration check on the synthetic dev fleet; round 6 changed two of them on the replay dev split.
  - **Shortlist rerank** (`rerank = "dtw"`, K = 20, `rerank_alpha = 0.25`): re-orders darius's top 20 by DTW distance on raw z-score windows, using rank fusion that mostly trusts the reranker.
  - **Magnitude term** (`magnitude_beta = 0.5`): penalizes an incident whose window is much bigger or smaller than the alert's. Since round 6 it also applies to unlabelled history (`history_magnitude = "size"`, from each window's stored size), so a small flicker with a fault's shape cannot cancel the fault.
  - **Novelty term** (`novelty_gamma = 2.0`): lowers the decision by the relative distance to the closest shortlisted incident.
    - `novelty_mode = "auto"` (round 7): at each calibration, darius measures leave-one-out R@1 over its own incident library. Below 0.7, or with fewer than 5 incidents that share a type, the term is in the gate. Otherwise it only orders alerts.
    - Every result reports `novelty` and the `novelty_mode` in force. `"gate"` and `"rank"` fix the mode by hand.
  - **Ratio veto** (`rerank_ratio_max = 1.25`): no incident is marked `confident` when the alert sits closer to unlabelled normal history than to the best incident. Since round 9 the limit widens as fewer of the alert window's 8 roles are live: 1.25 × √(8 / live roles) (`veto_live = "scaled"`).
- **Storage:**
  - Segments under 20k windows are flat and zero-centred, so a single lookup table covers every segment. Numba kernels scan them all at once and turn the scan into distance estimates in the same pass.
  - RAM per window: 32 B metric code + 16 B log code + four fp16 factors + 4 B uint32 timestamp. Each window's size (fp16, 2 B) stays on disk, memory-mapped.
  - Float16 vectors for rerank stay on disk, memory-mapped.
  - The incident library keeps each window's z-scores for the reranker: 2,030 B per library window, up from 1,548.
  - A per-step z series on disk (about 48 B per stored window) lets incidents be labelled after their day has been compressed.

## Source layout

```
src/darius/
  config.py      geometry, roles, engine defaults (synthetic dev split; RE1-OB; replay dev split)
  featurize.py   seasonal baseline, metric/log vectors (batch + streaming)
  rabitq.py      IVF + 1-bit RaBitQ, LUT scan and distance estimate (numba kernels when available)
  segments.py    exact and RaBitQ segments, FlatView, temporal chain scoring
  store.py       hot/daily/weekly tiers, retention, incident library, z-score series
  query.py       search, background contrast, incident ranking, hybrid gate + rerank
  rerank.py      DTW/Euclidean distances, magnitude term, novelty term, rank fusion, ratio veto
  lasthour.py    optional last-hour view of an alert and its incidents (off; failed its test in round 10)
  alerts.py      labels and start times of incoming alerts, bounded in size
  engine.py      streaming ingest with watermarks, self-calibration, library leave-one-out R@1
  server.py      FastAPI app, auth, OTLP and remote_write receivers
  ingest/        metric-to-role mapping, OTLP and remote_write decoding
  notify.py      Slack text and alert annotations
  sim.py         synthetic fleet + fault injection
  bench/         synthetic benchmark, RCAEval harness, multi-week replay (replay.py), loaders for the
                 public recordings (recordings.py, aiops2025.py) and trace-derived metrics (traces.py)
docs/            findings, integrations, and the project page (index.html, for GitHub Pages;
                 its alerts and results table are written by scripts/site_build.py)
examples/        OTel Collector, Prometheus, mapping rules
scripts/         one-off tools: replay drivers per round, latency probes, the project page's data
results/         reports and raw JSON
```
