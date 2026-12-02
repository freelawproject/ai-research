"""Split one model's scores by document class: opinion or not opinion.

    python3 by_opinion.py --name luna_guidelines_4000 --chars 4000

Reads the per-record scores score.py wrote to
../data/scores/<name>_records.jsonl, the gold class (`is_opinion`) and gold
names from ../data/gold/<split>.jsonl, and the model's answers from
../data/candidates/<name>.jsonl. Prints the share of records matched, per
class, and writes ../results/<name>_by_opinion.json.

Also writes every record with a wrong full caption or short name to
../data/scores/<name>_misses.jsonl, with the gold names, the model's names and
the first `--chars` characters of the document, for error review. Standard
library only.
"""

import argparse
import json
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
RESULTS = HERE.parent / "results"
CLASSES = (("opinion", True), ("not opinion", False))
METRICS = (("full", "match"), ("full", "strict"), ("short", "match"), ("short", "strict"))


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as lines:
        return [json.loads(line) for line in lines]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", required=True)
    parser.add_argument("--split", default="validation")
    parser.add_argument("--chars", type=int, default=4000)
    args = parser.parse_args()

    gold = {r["cluster_id"]: r for r in read_jsonl(DATA / "gold" / f"{args.split}.jsonl")}
    answers = {
        r["cluster_id"]: r for r in read_jsonl(DATA / "candidates" / f"{args.name}.jsonl")
    }
    scores = [
        r
        for r in read_jsonl(DATA / "scores" / f"{args.name}_records.jsonl")
        if r["split"] == args.split
    ]
    conn = sqlite3.connect(DATA / "annotations.db")
    texts = dict(
        conn.execute(
            "SELECT cluster_id, substr(plain_text, 1, ?) FROM records WHERE split = ?",
            (args.chars, args.split),
        )
    )

    summary = {}
    print(f"{'class':<14}{'n':>6}" + "".join(f"{f + ' ' + m:>14}" for f, m in METRICS) + f"{'both match':>12}")
    for label, wanted in CLASSES:
        rows = [r for r in scores if gold[r["cluster_id"]]["is_opinion"] is wanted]
        line = {"records": len(rows)}
        for field, metric in METRICS:
            line[f"{field}_{metric}"] = round(sum(r[field][metric] for r in rows) / len(rows), 3)
        line["both_match"] = round(
            sum(r["full"]["match"] and r["short"]["match"] for r in rows) / len(rows), 3
        )
        summary[label] = line
        print(
            f"{label:<14}{len(rows):>6}"
            + "".join(f"{line[f'{f}_{m}']:>14}" for f, m in METRICS)
            + f"{line['both_match']:>12}"
        )
    out = RESULTS / f"{args.name}_by_opinion.json"
    out.write_text(json.dumps(summary, indent=1) + "\n")

    misses_path = DATA / "scores" / f"{args.name}_misses.jsonl"
    misses = 0
    with misses_path.open("w", encoding="utf-8") as lines:
        for r in scores:
            if r["full"]["match"] and r["short"]["match"]:
                continue
            g, a = gold[r["cluster_id"]], answers.get(r["cluster_id"], {})
            item = {
                "cluster_id": r["cluster_id"],
                "is_opinion": g["is_opinion"],
                "segment": r["segment"],
                "stratum": r["stratum"],
                "full_wrong": not r["full"]["match"],
                "short_wrong": not r["short"]["match"],
                "gold_case_name_full": g["case_name_full"],
                "model_case_name_full": a.get("case_name_full"),
                "gold_case_name": g["case_name"],
                "model_case_name": a.get("case_name"),
                "text": texts[r["cluster_id"]],
            }
            lines.write(json.dumps(item, ensure_ascii=False) + "\n")
            misses += 1
    print(f"\n{misses} records with a wrong name -> {misses_path}\n-> {out}")


if __name__ == "__main__":
    main()
