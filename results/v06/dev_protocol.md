# v0.6 selection protocol (written before any v0.6 replay finished)

Split
- dev: GAIA days 0-28 (weeks 1-4, replayed for 28 days) and OpenRCA Market cloudbed-1.
- test: GAIA days 28-62 (weeks 5-9, from a full 62-day replay), OpenRCA Bank, OpenRCA Market cloudbed-2.
- Every choice below uses dev numbers only. The choice is written to `dev_choice.json` before any
  test replay is started. Test is scored once and reported whether it agrees or not.

Gate quality on one recording: J = (repeats whose top match is the right type and pass tau)
- (never-labelled failures that pass tau). It is Youden's J at the product's own self-calibrated
threshold, so it counts both kinds of mistake the gate can make. A dev score is the mean of J over
GAIA-dev and Market-1.

1. Novelty term (item 1). "novelty off" and "novelty for ranking only" share their gate and tau,
   so J cannot separate them; pick the one with the higher mean dev open-set AUROC. Either is
   compared with "v0.5 default" on J.
2. History magnitude (item 2): off, size, peak (all with the novelty term out of the gate). Pick the
   highest mean dev J. "size" is preferred over "peak" unless peak is ahead by more than 0.02.
3. Baseline (item 3): measured offline first (scripts/zscale_probe.py, dev split:
   `zscale_dev.json`). "shift" was the only mode that cut normal |z| >= 3 without losing fault
   separation (GAIA dev AUROC 0.814 -> 0.926, Market-1 0.819 -> 0.839), so it was replayed. Keep it
   only if, with the scoring chosen in 1-2, its mean dev J is higher than the v0.5 baseline's.
   SHIFT_K = 3 and SHIFT_HOURS = 3 were fixed before the probe and are not tuned.

Fixed, not tuned: magnitude beta (0.5, the v0.4 value) is reused for history hits.
