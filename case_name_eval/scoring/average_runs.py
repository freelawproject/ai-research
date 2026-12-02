"""Average the scores of repeated runs of one prompt, and show how much they move.

    python3 average_runs.py --label v2 --names luna_guidelines_v2_4000 \
        luna_guidelines_v2_4000_r2 luna_guidelines_v2_4000_r3

A model without a fixed temperature gives different answers on some records
each time. This reads the per-record scores score.py wrote for each run
(../data/scores/<name>_records.jsonl) and prints, per segment: each run's
match rate, the mean, and the range. It also counts the records whose result
is the same in every run. Writes ../results/average_<label>.json. Standard
library only.
"""

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCORES = HERE.parent / "data" / "scores"
RESULTS = HERE.parent / "results"
SEGMENTS = ("all", "answerable", "beyond_2k", "no_case_name")
MEASURES = ("full", "short", "both")


def load(name: str, split: str) -> dict[int, dict]:
    rows = {}
    with (SCORES / f"{name}_records.jsonl").open(encoding="utf-8") as lines:
        for row in map(json.loads, lines):
            if row["split"] == split:
                rows[row["cluster_id"]] = {
                    "segment": row["segment"],
                    "full": bool(row["full"]["match"]),
                    "short": bool(row["short"]["match"]),
                    "both": bool(row["full"]["match"] and row["short"]["match"]),
                }
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--names", nargs="+", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--split", default="validation")
    args = parser.parse_args()

    runs = [load(name, args.split) for name in args.names]
    ids = sorted(set.intersection(*(set(run) for run in runs)))
    out = {"runs": args.names, "records": len(ids), "segments": {}}
    for segment in SEGMENTS:
        chosen = [c for c in ids if segment == "all" or runs[0][c]["segment"] == segment]
        line = {"n": len(chosen)}
        for measure in MEASURES:
            rates = [sum(run[c][measure] for c in chosen) / len(chosen) for run in runs]
            same = sum(len({run[c][measure] for run in runs}) == 1 for c in chosen)
            line[measure] = {
                "per_run": [round(r, 3) for r in rates],
                "mean": round(sum(rates) / len(rates), 3),
                "range": round(max(rates) - min(rates), 3),
                "always_right": sum(all(run[c][measure] for run in runs) for c in chosen),
                "never_right": sum(not any(run[c][measure] for run in runs) for c in chosen),
                "changes_between_runs": len(chosen) - same,
            }
        out["segments"][segment] = line
        for measure in MEASURES:
            m = line[measure]
            print(
                f"{args.label:<8}{segment:<14}{len(chosen):>5} {measure:<6} runs {m['per_run']} "
                f"mean {m['mean']} range {m['range']} | always right {m['always_right']}, "
                f"never {m['never_right']}, changes {m['changes_between_runs']}"
            )
    (RESULTS / f"average_{args.label}.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
