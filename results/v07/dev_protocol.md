# v0.7 selection protocol (written before any v0.7 replay started)

## Split

- **Test:** OpenRCA Telecom only. It is scored once, after `dev_choice.json` is written, and reported whether it agrees with dev or not. Before that, only its structure was looked at (`telecom_structure.md`).
- **Dev:** every v0.6 recording.
  - GAIA: all 9 weeks, from one 62-day replay, scored from day 0.
  - OpenRCA Bank, Market cloudbed-1 and Market cloudbed-2.
- **RCAEval subsets:** not added. They are short clips (minutes around one fault each), with no multi-day history. The replay measures a library and a self-calibrated threshold that grow over days, which these clips can't exercise.

## Score

- **J** = (repeats whose top match is the right type and pass τ) − (never-labelled failures that pass τ), at the product's own self-calibrated τ. It is the same J as v0.6.
- **The dev score** is the mean of J over the four dev recordings, each weighted equally.
- **Ties:** any dev margin under 0.01 is a tie. On a tie, the simpler option wins, that is, the one with fewer v0.7 changes, with v0.6 behaviour simplest of all. A change is adopted only if it raises mean dev J by at least 0.01 over every option that has a subset of its changes.
- R@1, open-set AUROC and background pass rates are reported, but they don't select.

## Experiments

### (a) Self-calibrated strictness: `novelty_mode = "auto"`

- **What it does:** at each calibration, the engine measures leave-one-out R@1 over its incident library.
  - It takes up to 60 of the most recent incidents that have another incident of the same title.
  - Each one is queried with its library window nearest start + 240 s, its own incident and own ±6 h excluded.
  - LOO R@1 is the fraction whose top match has the same title.
- **The choice it makes:**
  - If LOO R@1 is under 0.7, or unknown (fewer than 5 such incidents), the novelty term is in the gate, as in v0.5.
  - Otherwise the novelty term is for ranking only, which is v0.6's gate.
- **Fixed in advance, not tuned:** the 0.7 cut, the 60 incidents and γ = 2.0 (the v0.4 value). Each variant's τ is calibrated after its mode is resolved, on the same sample.

### (b) Trace-derived latency and error roles

- **The rule** (`src/darius/bench/traces.py`, fixed before any replay used it):
  - Per component and step, p50, p95 and p99 of span duration over the spans that component served in the trailing 60 s.
  - The fraction of those spans with a non-OK status goes in error_rate, where spans carry a status (Market, Telecom).
  - These replace the proxy metrics in those slots on application components only: Bank app servers, Market pods and Telecom docker containers. Hosts, databases and redis keep their metric mapping.
- **What it displaces:** Bank and Market currently carry proxies in those slots (packets out, disk read, JVM memory or disk writes), not empty slots. Replacing them is part of what is measured.
- **How it is run:** Bank, Market-1 and Market-2 are replayed again from `<kind>+traces` caches. GAIA has no traces, so its J is carried over from the base replay.
- **One mapping only,** with no tuning on dev. The stated aim is R@1 on Bank and Market, but J decides.

### (c) Bank faults absorbed by level correction

Checked first, as asked (`scripts/v07_fault_length.py`, `fault_length.json`):

- 8 Bank faults reach |z| ≥ 3 under the v0.5 baseline but not with level correction. All 8 are network faults (latency, packet loss).
- In every case, the |z| ≥ 3 came from memory or disk-fill levels that were already at |z| ≥ 3 for over 94% of the hour before the fault. The correction on those roles had been active for 47–96 h before the fault.
- The fault itself does not show in the mapped metrics.
- A longer SHIFT_HOURS would not change any of the 8, so it is not replayed. SHIFT_HOURS stays 3.
- Fault durations can't be measured cleanly from these metrics: 60 of 128 faulted components were already at |z| ≥ 3 in the hour before.

### (d) Gap-edge windows out of history search and calibration: `gap_edges = "skip"`

- **Definition:** a window is at a gap edge if any of its 30 steps had no data in any role, after the engine's 3-step carry.
- **What it does:**
  - Such windows are still stored, labelled and queryable as alerts.
  - With "skip", they are left out of history hits (background score, unlabelled listing, history ranking) and out of the calibration sample.
- **What it doesn't do:** library windows of labelled incidents are not affected.

### (e) Query latency

- It is measured offline on an idle machine (`scripts/latency_probe.py`, GAIA, as in v0.6) and doesn't select on J.
- An exact change (more scan threads) is adopted if it lowers p99 and returns the same results.
- An approximate one (IVF over merged weekly segments) is adopted only if its top-1 agrees with the exact scan on at least 99% of the probe queries.

## Replays

- **Base store** (baseline shift, v0.6 defaults otherwise): GAIA 62 days, Bank, Market-1 and Market-2.
- **Trace store:** Bank+traces, Market-1+traces and Market-2+traces.
- **Variants,** on both stores:
  - "v0.6 default"
  - "novelty in gate", for reading (a), which switches between it and the v0.6 gate
  - "auto strictness" (a)
  - "gap edges out" (d)
  - "auto strictness + gap edges out"
- **Holdouts** as in v0.6: every fault type with at least 4 occurrences.

## Order of decisions

1. **Scoring variant:** chosen on the base store among v0.6 default, (a), (d) and (a)+(d), by the tie rule above.
2. **Trace roles:** with that variant, mean dev J with trace roles (Bank, Market-1 and Market-2 from the trace store, GAIA unchanged) against without. Adopted only if it is at least 0.01 higher.
3. **Written to `dev_choice.json`.** Then Telecom is replayed once:
   - with and without trace roles,
   - with all five variants, so that each change can be read on test separately,
   - with the chosen configuration as the headline.

## Reading Telecom

- Telecom has 46 possible repeats before holdouts, and 3.8 days of data. One repeat moves J by about 0.02–0.04.
- A dev margin of 0.01 cannot be confirmed or refuted there, so its result is read as a direction:
  - **Agree:** the same sign as on dev.
  - **Disagree:** the opposite sign by more than one repeat's worth.
