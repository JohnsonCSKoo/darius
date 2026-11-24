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
# Optional soft-normalisation floors: v / max(|v|, floor). 0 = plain L2 (the default:
# it won the benchmark). Setting e.g. 25 / 3 keeps quiet windows short instead of unit
# length; see the "soft norm floor" ablation in results/report.md.
METRIC_NORM_FLOOR = 0.0
LOG_NORM_FLOOR = 0.0

DAY_S = 86_400
WEEK_S = 7 * DAY_S


@dataclass
class EngineConfig:
    w_metrics: float = 0.6          # late-fusion weight; logs get 1 - w_metrics
    temporal_windows: int = 3       # query uses t, t-30s, t-60s
    temporal_slack_steps: int = 2   # allowed misalignment, in strides
    candidates: int = 100           # RaBitQ candidates per segment before rerank
    top_windows: int = 200          # windows kept after rerank, before incident grouping
    nprobe: int = 8
    threshold: float = 0.58         # below this: "no close match" (benchmark: 90% of real repeats clear 0.584)
    incident_pad_s: int = 300       # windows ending in [start, end + 5 min] belong to an incident
    retention_days: int = 90
    allowed_lateness_s: int = 30    # a step closes once data 30 s newer has arrived
    thin_normal_every: int = 3      # cold tier keeps 1 in 3 windows whose peak |z| < 3
    seed: int = 7
    extra: dict = field(default_factory=dict)
