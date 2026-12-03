# Round 10 protocol: new baseline, and a last-hour second view

Written 2026-12-02, before any replay with this round's code. Recordings: GAIA (62 days), OpenRCA Bank, Telecom, Market-1, Market-2, metrics as recorded (no trace-derived roles). Each is replayed once per held-out fault type with at least 4 occurrences, plus once with every type labelled, as in rounds 5 to 9.

## A. New baseline

The shipped defaults, unchanged (`EngineConfig()`). The code changed since round 9:

- The calibration sample is picked by a stable hash of (service, window end), not by position in the pool. τ moves, so every number that depends on it is stale.
- The replay now calibrates with the engine's own fixed seed, as the live engine does. Before, it used a new seed every day.
- The confident badge belongs to each incident's own score. Before, the decision of the best-scoring incident marked every listed one.

Reported per recording, on repeats:

- right type first, right type in the first 3 incidents, right type in the first 3 *distinct types* (what the API and Slack now list);
- the same for **the 3 commonest types so far** (labelled incidents at that moment, ties to the most recently labelled). A top-3 number means little without it;
- gate: the best-scoring incident passes τ (rounds 5 to 9); badge: the first listed incident is of the right type *and* itself passed;
- on never-seen types: gate passes, and any of the three listed incidents carries the badge.

## B. Last-hour second view (`second_view = "last_hour"`, default off)

Evidence so far is a vector-only probe outside the engine. This is the first run inside it.

**What it does.** The alert's five minutes and each labelled incident's windows are also scored against the 60 minutes just before that window: (value − median) / scale, scale = max(1.4826 MAD, 0.5 std, 5% of |median|, 0.001), clipped at ±8, the probe's formula. That z window goes through the existing steps unchanged: the same projection, the same log fusion and magnitude term, and the same DTW rank fusion over the top 20. The two resulting orders are merged by rank fusion with equal weight: 1/(5 + rank₁) + 1/(5 + rank₂), ties to the seasonal order. 5 is the constant the reranker already uses.

**What it does not touch.** Peak finding, thinning, the score, normal-history contrast, veto, τ, calibration and the strictness mode all use the seasonal view. Only the order of the listed incidents can change.

**Fallback to the seasonal order alone**, when for the alert:

1. less than half of the reference hour has data in every role;
2. the problem was already running in the reference hour: in some role, the median of its last 10 minutes sits ≥ 3 scales from the median of its first 20 minutes, and the alert window's median sits ≥ 3 scales away on the same side (scale from the first 20 minutes);
3. nothing in the alert window reaches |z| ≥ 3 against the hour.

An incident window that meets 1, 2 or 3 is left out of the second view; an incident with none left keeps its seasonal rank in both orders. 3 is the value the engine already calls anomalous. None of these numbers were tried on the recordings.

**Slow burn.** For every repeat, a second set of queries at start + 360 s, when the whole window lies inside the fault. The reference hour is the hour before the fault, with its last 0, 20, 30, 40 or 60 minutes replaced by the alert window's own level (the side chat's construction). Scored with the fallback and, as an ablation only, without it.

## Pass rule

The view is adopted as a candidate only if **all** hold. Otherwise it stays off and the write-up says so. No second attempt with other constants on these recordings.

1. **GAIA holds:** right type first on repeats falls by at most 0.01 against the baseline at +240 s, and by at most 0.01 against the baseline's own +360 s queries at each of 20, 30 and 40 minutes of slow burn. Right type first and confident falls by at most 0.01.
2. **OpenRCA improves:** on the pooled repeats of the four sets at +240 s, the view gets more first matches right than the baseline does, with p < 0.05 in a two-sided exact McNemar test (a paired binomial test on the alerts where they differ).
3. **Cost:** query p99 under 100 ms on the full GAIA store, measured alone with scripts/latency_probe.py, and no extra RAM per stored history window.

Also reported, without a bar: each set on its own with its win/loss counts, the mean over fault types, top-3 types, how often the fallback was used, RAM per service and per library window, and disk.

Turning it on by default is a separate decision for the user, whatever the result.
