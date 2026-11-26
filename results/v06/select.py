"""Apply results/v06/dev_protocol.md to the dev or test replays (prints the table; saved as dev_scores.txt / test_scores.txt)."""
import json
import sys
from pathlib import Path

d = Path(__file__).parent
split = sys.argv[1] if len(sys.argv) > 1 else "dev"
for base in ("v05", "shift"):
    f = d / f"{split}-{base}" / "replay.json"
    if not f.exists():
        continue
    S = json.loads(f.read_text())
    print(f"\n== {split}, baseline {base}")
    names = list(next(iter(S.values()))["scores"])
    print(f"{'variant':55s} " + " ".join(f"{k[:16]:>34s}" for k in S) + "   mean J  mean AUROC")
    for n in names:
        if n == "DTW-kNN":
            continue
        cells, Js, As = [], [], []
        for k, s in S.items():
            m = s["scores"][n]
            J = m["repeat_correct_and_pass"] - (m["new_pass"] or 0)
            Js.append(J); As.append(m.get("open_set_auroc") or float("nan"))
            cells.append(f"R1 {m['recall@1']:.3f} rp {m['repeat_correct_and_pass']:.2f} new {m['new_pass']:.2f} "
                         f"bg {m['background_pass'] if m['background_pass'] is not None else float('nan'):.2f} "
                         f"J {J:+.2f} A {As[-1]:.3f}")
        print(f"{n:55s} " + " | ".join(cells) + f"   {sum(Js)/len(Js):+.3f}  {sum(As)/len(As):.3f}")
