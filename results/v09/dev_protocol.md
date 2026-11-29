# v0.9 selection protocol (written before any v0.9 replay started)

## Split

- **Dev:** the v0.8 dev recordings. These are GAIA (62 days, scored from day 0) and OpenRCA Bank, Market-1, Market-2 and Telecom.
  - The four OpenRCA recordings are also replayed with trace roles, under three rules (see (c)).
  - GAIA has no traces, so its J is carried over from the base replay wherever a trace rule is compared.
- **Test:** the 2025 CCF AIOps Challenge recording (HipsterShop on Kubernetes with TiDB), if it can be downloaded.
  - Only its structure is looked at before `dev_choice.json` exists (`test_structure.md`).
  - It is then replayed and scored once, with every variant, and read as agreeing with dev or not.

## Score

- **J** = (repeats whose top match is the right type and pass τ) − (never-labelled failures that pass τ), at the product's own self-calibrated τ, as in v0.6–v0.8.
- **The dev score** is the mean J over the five dev recordings, weighted equally.
- **Ties:** dev margins under 0.01 are ties, and the simpler option wins. The simpler option is the one with fewer v0.9 changes, and the v0.8 behaviour is simplest.
  - A change is adopted only if it raises mean dev J by at least 0.01 over every option that has a subset of its changes.
- R@1, open-set AUROC, and Telecom's vetoed repeats and τ are reported, but they don't select.

## Experiments

### (a) The cause on Telecom-like components: unlabelled bumps scoring like faults

1. **A1, `bg_scope = "own"`.** Background contrast uses only the alert's own service's unlabelled history (outside its own ±6 h, as before).
   - The calibration sample is scored the same way, so τ is set from the same score the gate compares.
   - The ratio veto is not changed by this option.
2. **A2, `dtw_roles = "live"`.** The DTW stages use only the alert window's live roles (a role with any |z| > 0.01, as in v0.8). Those stages are:
   - the reranker's distances to the shortlisted incidents,
   - the novelty term computed from them,
   - the ratio veto's distance to unlabelled history.

   When every role is live, or none is, nothing changes.
   - **Not possible:** dropping dead roles from the metric vector. A window's features pass through a random projection that mixes all 8 roles before it is stored, so excluding a role would mean recomputing every compared window from its raw z values on every query. The option is therefore DTW-only, which is stated here in advance.

### (b) Veto options, chosen with trace roles as the base

- These are v0.8's B1, `veto_scope = "own"`, and B2, `veto_live = "scaled"`: a limit of 1.25 × √(8 / live roles).
- **The base store for choosing the scoring variant is fixed in advance:** it is the trace rule chosen in step 1 below, which may be "no traces".

### (c) Market trace mapping: all-or-nothing per component (`<kind>+aontraces`)

- **The rule:** a component's three latency slots (p50, p95, p99) are all span-derived if any of them is dead (the v0.8 `dead_slots` test), and otherwise all keep their proxies. The error slot follows the v0.8 dead-slot rule.
- It is compared with no traces, the v0.7 every-slot rule and the v0.8 dead-slot rule.
- **What it does on these recordings**, worked out before any replay:
  - On Market-1, Market-2 and Telecom it gives exactly the v0.7 every-slot recording. Every Market pod has a dead p99, so all three latency slots go to spans, and Market's error slot is dead everywhere. Every Telecom container slot is dead.
  - So it differs from the v0.7 rule **only on Bank**, where 4 of the 8 traced components get span latency and the other 4 keep all their proxies.
  - Identical recordings are not replayed twice (`duplicates.json` in each trace folder).

### Hysteresis

`strict_band` (v0.8) stays available and off. None of the options above changes the strictness mode, so it is not re-tested.

Note: the replay estimates the library's LOO R@1 once per calibration with the base configuration. A2 changes the reranker's order, so its own LOO estimate could differ slightly. This is accepted and reported if it matters.

## Variants

Every variant is replayed on every store.

| Variant | Changes |
| --- | --- |
| v0.8 default | none |
| background own service | A1 |
| DTW on live roles | A2 |
| background own + DTW live | A1, A2 |
| veto own service | B1 |
| veto margin by live roles | B2 |
| background own + veto own | A1, B1 |
| DTW live + veto margin | A2, B2 |

Holdouts are as before: every fault type with at least 4 occurrences.

## Order of decisions

1. **Trace rule.** With the v0.8 default scoring, compare mean dev J under four rules: no traces, every slot (v0.7), dead slots (v0.8, the current loader default) and all-or-nothing (v0.9).
   - The dead-slot rule is the incumbent. Another rule replaces it only if it beats it by at least 0.01.
   - If several rules do, the best one wins, unless the others are within 0.01 of it. In that case the order of preference is: no traces, all-or-nothing, every slot.
2. **Scoring variant.** Chosen among the eight, by the tie rule above, on the store from step 1 (with GAIA from base).
3. **Recorded** in `dev_choice.json`, together with the base-store and per-recording tables. Then test is scored once.
