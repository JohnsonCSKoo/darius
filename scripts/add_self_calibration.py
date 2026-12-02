"""Add the self-calibration section to an existing results.json (same fleet, same
settings) without rerunning the whole benchmark. `darius bench` includes it by default."""

import json
import sys
import tempfile
from pathlib import Path

from darius.bench.report import write_report
from darius.bench.run import Split, self_calibration
from darius.bench.scratch import remove_scratch
from darius.config import EngineConfig


def main(results_dir: str = "results"):
    path = Path(results_dir) / "results.json"
    R = json.loads(path.read_text())
    c, ch = R["config"], R["chosen"]
    cfg = EngineConfig(w_metrics=ch["w_metrics"], background_penalty=ch["background_penalty"],
                       background_mode=ch.get("background_mode", "subtract"))
    tmp = Path(tempfile.mkdtemp(prefix="darius-selfcal-"))
    S = Split("test", c["test_seed"], c["days"], c["services"], c["per_type"], EngineConfig(), tmp)
    R["self_calibration"] = self_calibration(S, cfg, ch["background_penalty"], ch.get("background_mode", "subtract"))
    remove_scratch(tmp, S)
    print(R["self_calibration"])
    path.write_text(json.dumps(R, indent=1, default=float))
    write_report(R, Path(results_dir) / "report.md")


if __name__ == "__main__":
    main(*sys.argv[1:])
