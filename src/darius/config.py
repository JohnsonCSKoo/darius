"""Shared constants. Every component reads its geometry from here."""

from dataclasses import dataclass, field

# Fixed role schema. Services map their own series onto these roles; matching
# is done per role, never per hostname, which is what makes it host-invariant.
ROLES: tuple[str, ...] = ("cpu", "mem", "rps", "p50", "p95", "p99", "error_rate", "saturation")
N_ROLES = len(ROLES)

STEP_S = 10            # sample resolution
WINDOW_STEPS = 30      # 5 minutes of context per window
STRIDE_STEPS = 3       # store one window every 30 s
WINDOW_S = STEP_S * WINDOW_STEPS
STRIDE_S = STEP_S * STRIDE_STEPS

METRIC_DIM = 256
LOG_DIM = 128
Z_CLIP = 8.0
# Weight of the 29 first differences relative to the 30 levels in a metric window.
# Step-to-step deltas of real (noisy) metrics swamp the level shape; see docs/findings.md.
DELTA_WEIGHT = 0.3
# Optional soft-normalisation floors: v / max(|v|, floor). 0 = plain L2 (the default:
# it won the benchmark). Setting e.g. 25 / 3 keeps quiet windows short instead of unit
# length; see the "soft norm floor" ablation in results/report.md.
METRIC_NORM_FLOOR = 0.0
LOG_NORM_FLOOR = 0.0

DAY_S = 86_400
WEEK_S = 7 * DAY_S


@dataclass
class EngineConfig:
    # Defaults below were chosen on the synthetic dev split (bench --dev-seed 7); see results/report.md.
    w_metrics: float = 0.5          # late-fusion weight; logs get 1 - w_metrics
    temporal_windows: int = 3       # query uses t, t-30s, t-60s
    temporal_slack_steps: int = 2   # allowed misalignment, in strides
    candidates: int = 100           # RaBitQ candidates per non-flat segment before rerank
    view_candidates: int = 1000     # RaBitQ candidates per modality across all flat segments
    top_windows: int = 200          # windows kept after rerank, before incident grouping
    nprobe: int = 8
    threshold: float = -0.63        # decision score below this: "no confident match" (RE1-OB dev p10; self-calibration replaces it)
    unlabelled_min_score: float = 0.6  # raw score for listing similar *unlabelled* history
    # Self-calibration: score a sample of this deployment's own anomalous-but-unlabelled
    # windows (peak |z| >= 3 outside labelled incidents: deploys, surges, oddities) against
    # the incident library and set threshold to their `calibration_quantile`, so roughly
    # (1 - quantile) of such events would be called a repeat. Runs after labelling and at
    # each daily seal; the static threshold above is only the fallback.
    # Hybrid (darius gates, a magnitude-aware reranker orders the shortlist); see rerank.py.
    # v0.4 defaults were chosen on a real dev system, RCAEval RE1-OB (results/v04/report.md).
    rerank: str = "dtw"             # none | dtw | euclid
    rerank_k: int = 20              # shortlist size
    rerank_alpha: float = 0.25      # rank-fusion weight on darius's order
    rerank_rrf_c: float = 5.0       # rank-fusion offset: score = alpha/(c+rank) + (1-alpha)/(c+rank')
    rerank_band: int = 3            # DTW Sakoe-Chiba band
    rerank_ratio_max: float = 1.25  # extra B: veto when d(best incident)/d(nearest history) exceeds this (inf = off)
    magnitude_beta: float = 0.5     # extra A: x exp(-beta |log(size_alert / size_incident)|) (0 = off)
    # v0.4: decision -= gamma * d(best shortlisted incident) / |z_alert| (0 = off). v0.4 set 2.0;
    # v0.6 turns it off: under the product's own threshold it rejected most real repeats on
    # every multi-week replay, and keeping it for ranking only did not raise dev AUROC
    # (results/v06/dev_choice.json). v0.7 turns it back on with novelty_mode "auto", which keeps
    # it in the gate only while the engine's own library cannot tell its incidents apart
    # (results/v07/dev_choice.json).
    novelty_gamma: float = 2.0
    # v0.6: "gate" = the novelty term lowers the decision that is compared with tau (v0.4);
    # "rank" = it only lowers the reported confidence (orders alerts), never the gate.
    # v0.7: "auto" = the engine picks one itself at each calibration: "gate" while its own
    # incident library's leave-one-out R@1 is below strict_below (or unknown), "rank" once
    # it is at or above it (engine.library_recall). Needs novelty_gamma > 0 to matter.
    novelty_mode: str = "auto"
    strict_below: float = 0.7
    # v0.8: hysteresis on that cut. 0 = v0.7 (the latest LOO R@1 decides). With a band b, the
    # mode turns strict below strict_below - b, relaxes at or above strict_below + b, and in
    # between keeps the mode it had (strict until the library is first measured).
    strict_band: float = 0.0
    loo_incidents: int = 60         # most recent incidents (with a same-title sibling) in the LOO estimate
    # v0.6: magnitude term on history hits too (normal and incident windows found in the
    # segments, not only the library): "size" = each window's stored pre-normalisation norm
    # (falls back to peak |z| for windows stored before v0.6), "peak" = peak |z| ratio, "off".
    history_magnitude: str = "size"
    # v0.6: seasonal baseline variant, see featurize.BASELINE_MODES ("shift" = level
    # correction after a sustained shift; chosen on the v0.6 dev replays)
    baseline: str = "shift"
    # v0.7: "skip" leaves windows at data-gap edges (a step with no data in any role inside
    # the window) out of history hits and of the calibration sample; "keep" = v0.6.
    gap_edges: str = "keep"
    # v0.8: the ratio veto (rerank_ratio_max) on alerts with few live roles (rerank.live_roles).
    #   veto_scope "all" = nearest unlabelled history on any service (v0.7); "own" = only the
    #     alert's own service's unlabelled history.
    #   veto_live "fixed" = v0.7; "scaled" = ratio_max * sqrt(N_ROLES / live roles);
    #     "off_below" = no veto when the alert window has fewer than veto_min_live live roles.
    veto_scope: str = "all"
    veto_live: str = "scaled"       # v0.9 default (results/v09/dev_choice.json); "fixed" = v0.8
    veto_min_live: int = 4
    # v0.9: the cause of v0.8's Telecom result (unlabelled bumps scoring like faults).
    #   bg_scope "all" = background contrast against unlabelled history of every service
    #     (v0.8); "own" = only the alert's own service's (the calibration sample is scored
    #     the same way, so tau follows).
    #   dtw_roles "all" = v0.8; "live" = the DTW stages (reranker distances, novelty term,
    #     the veto's history distance) use only the alert window's live roles. The metric
    #     vector cannot drop roles: a random projection mixes them before storage.
    bg_scope: str = "all"
    dtw_roles: str = "all"
    # Round 10: "last_hour" also compares the alert with the hour before it and lets that
    # re-order the listed incidents (lasthour.py, results/v10/protocol.md). "off" = seasonal only.
    second_view: str = "off"
    auto_threshold: bool = True
    calibration_quantile: float = 0.95
    calibration_samples: int = 200
    calibration_min_samples: int = 30
    # Background contrast against the best unlabelled history score bg. A failure
    # "shape" that normal history is full of (surges, quiet periods) is not evidence of
    # a repeat. Tuned on the synthetic dev split.
    #   subtract: score - penalty * bg
    #   hinge:    score - penalty * max(0, bg - score)   (only when history matches better)
    background_penalty: float = 1.0
    background_mode: str = "subtract"
    incident_pad_s: int = 300       # windows ending in [start, end + 5 min] belong to an incident
    retention_days: int = 90
    allowed_lateness_s: int = 30    # a step closes once data 30 s newer has arrived
    thin_normal_every: int = 3      # cold tier keeps 1 in 3 windows whose peak |z| < 3
    seed: int = 7
    extra: dict = field(default_factory=dict)


# Scoring knobs as they were in v0.2 (no magnitude term, no reranker, no veto). The
# benchmarks use this so the "v0.2" rows stay reproducible after v0.3 defaults changed.
V02_SCORING = {"magnitude_beta": 0.0, "rerank": "none", "rerank_ratio_max": float("inf"), "novelty_gamma": 0.0,
               "history_magnitude": "off"}
# (the benchmarks pass the background penalty explicitly to their scorers)
