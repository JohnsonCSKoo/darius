# v0.8 selection protocol (written before any v0.8 replay started)

## Split

- **Dev:** every v0.7 recording. OpenRCA Telecom was the v0.7 test set and has now been seen, so it is dev from here on.
  - GAIA, one 62-day replay, scored from day 0.
  - OpenRCA Bank, Market cloudbed-1, Market cloudbed-2 and Telecom.
  - The four OpenRCA recordings are also replayed with trace roles, under two rules (see (b)). GAIA has no traces, so its J is carried over from the base replay wherever a trace rule is compared.
- **Test:** none yet. No unseen multi-day recording is left.
  - Candidates are reported separately (`test_candidates.md`).
  - Nothing is scored as test until the user picks one, and not before `dev_choice.json` is written.

## Score

- **J** = (repeats whose top match is the right type and pass τ) − (never-labelled failures that pass τ), at the product's own self-calibrated τ. This is the same J as v0.6 and v0.7.
- **The dev score** is the mean of J over the five dev recordings, each weighted equally.
- **Ties:** any dev margin under 0.01 is a tie. On a tie, the simpler option wins: fewer v0.8 changes, with v0.7 behaviour simplest. A change is adopted only if it raises mean dev J by at least 0.01 over every option that has a subset of its changes.
- R@1, open-set AUROC and background pass rates are reported but don't select. Open-set AUROC is reported per variant for (c), since that is where Telecom showed the daily flip.

## Experiments

### (a) The ratio veto on alerts with few live roles

**Live roles.** A role is live in the alert window if any of its 30 z values has |z| > 0.01 (`rerank.live_roles`). Dead roles z-score to exactly 0: missing steps are zero-filled, and a constant metric equals its own median.

The three options, mutually exclusive:
1. **a1, `veto_scope = "own"`.** The veto's "nearest unlabelled history" uses only the alert's own service's unlabelled history (outside its own ±6 h, as before). If that service has no unlabelled hits, there is no veto.
2. **a2, `veto_live = "scaled"`.** The veto limit is 1.25 × √(8 / L) for an alert window with L live roles (L counted as at least 1). For example: 2.5 at L = 2, 1.77 at L = 4, 1.25 at L = 8.
3. **a3, `veto_live = "off_below"`.** No veto when L < 4 (half of the 8 roles).

The constants (0.01, the square root, 4) were fixed before any replay. They were checked only against the structural live-role counts in `structure-<kind>.json`, not against any score.

Live roles at the alert (fault start + 240 s), counted by `scripts/v08_structure.py` with no queries:
- **GAIA:** 4 in 1,091 of 1,377 alerts, 6 in 160, and 0 in 122 (alerts in data gaps).
- **Bank:** 1–7; 26 of 136 alerts have fewer than 4.
- **Market-1:** 3–7, with 2 of 70 below 4. **Market-2:** 3–7, with 4 of 78 below 4.
- **Telecom:** CPU faults on docker containers have at most 2 (17 of 19 have exactly 2). The db and network faults have 3–8.

### (b) Trace latency only where a component has no live latency signal

- **The dead-slot rule** (`bench.traces.dead_slots`), applied in the loaders the same way on Bank, Market and Telecom:
  - For each application component the trace rule covers (as in v0.7), take its first recorded day: the calendar day of its first step with any data.
  - Count only steps where the component has data, and that are more than 1 h from any of its faults.
  - A latency slot (p50, p95, p99) or the error slot is **dead** if it is finite on fewer than 10% of those steps, or constant over them.
- **Dead slots take** the span-derived p50/p95/p99 (trailing 60 s, as in v0.7) and, where spans carry a status, the error fraction. **Live proxies stay.**
- This is compared against no traces, and against the v0.7 rule (traces replace every latency/error slot).
- **What the rule does on these recordings**, counted before any replay:

| | Bank | Market-1 | Market-2 | Telecom |
| --- | --- | --- | --- | --- |
| Components with traces | 8 | 40 | 40 | 8 |
| ... of which get trace values (a dead slot that traces can fill) | 4 | 40 | 40 | 8 |
| Slots dead | p50 5, p95 3, p99 10, error 14 (Bank has no span status) | p95 34, p99 42, error 42 | p95 41, p99 42, error 42 | all four, on all 8 |

  (Slot counts are over every Bank or Market component, including those without traces.)

- On Telecom the dead-slot recording is identical to the v0.7 recording, so it is not replayed again; its dev-traces results stand for both rules.

### (c) Hysteresis on the strictness cut

- **`strict_band = 0.05`** around the 0.7 cut: the mode turns strict when the library's LOO R@1 falls below 0.65, and relaxes at or above 0.75.
- In between, it keeps the mode it had. It is strict until the library is first measured, and strict again whenever the estimate is unknown.
- The mode is folded over every calibration so far (`store.library_r1_history`). The values were fixed before the replays.

## Variants

Each variant is replayed on all three stores: base, trace roles in every slot, and trace roles in dead slots only.

| Variant | Changes |
| --- | --- |
| v0.7 default | none |
| veto own service | a1 |
| veto margin by live roles | a2 |
| veto off below 4 live roles | a3 |
| hysteresis | c |
| veto own service + hysteresis | a1, c |
| veto margin + hysteresis | a2, c |
| veto off below 4 + hysteresis | a3, c |

Holdouts are as in v0.6 and v0.7: every fault type with at least 4 occurrences. Each variant's τ is calibrated with its own veto and mode, on the same sample.

## Order of decisions

1. **Scoring variant:** chosen on the base recordings among the eight, by the tie rule.
   - a1, a2 and a3 are alternatives of equal size.
   - When two qualifying options of the same size are within 0.01 of each other, the one with higher mean J wins.
2. **Trace rule:** with that variant, mean dev J over the five recordings under no traces, dead slots only, and every slot (v0.7 rule).
   - A trace rule is adopted only if it beats no traces by at least 0.01.
   - If both qualify and are within 0.01 of each other, the dead-slot rule wins, since it replaces fewer slots.
3. **Written to `dev_choice.json`.** Test waits for the user's choice of test set.
