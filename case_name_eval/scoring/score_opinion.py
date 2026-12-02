"""Score each model's opinion-or-not answers against the gold class.

    python3 score_opinion.py

Reads the gold class of each record from ../data/gold/{validation,test}.jsonl
(`is_opinion`) and every model's answer from the `opinion_votes` table of
../data/annotations.db. Also scores the heading rules (`doc_type` in the gold
files) as a no-model baseline. Writes the summary to
../results/opinion_models.json and prints it. Standard library only.

Metrics, per source and split:

- records       gold records the source answered
- accuracy      share of answers equal to the gold class
- not_opinion   precision, recall and F1 for the "not opinion" class, the rare
                one. Precision: of the records the source calls not opinion,
                the share that are. Recall: of the records that are not
                opinions, the share the source finds.
- opinion_recall  of the records that are opinions, the share the source finds
"""

import json
import sqlite3
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
DB = DATA / "annotations.db"
OUT = HERE.parent / "results" / "opinion_models.json"
SPLITS = ("validation", "test")
HEADING_RULES = "Heading rules"
# Heading-rule types counted as "opinion" by the baseline.
OPINION_HEADINGS = {"opinion", "report and recommendation"}


def read_gold() -> dict[int, dict]:
    gold = {}
    for split in SPLITS:
        with (DATA / "gold" / f"{split}.jsonl").open(encoding="utf-8") as lines:
            for line in lines:
                record = json.loads(line)
                if record["is_opinion"] is not None:
                    gold[record["cluster_id"]] = {
                        "split": split,
                        "is_opinion": record["is_opinion"],
                        "doc_type": record["doc_type"],
                    }
    return gold


def ratio(top: int, bottom: int) -> float | None:
    return round(top / bottom, 3) if bottom else None


def summarize(pairs: list[tuple[bool, bool]]) -> dict:
    """Metrics for (gold is opinion, answer is opinion) pairs."""
    both_not = sum(not g and not a for g, a in pairs)
    said_not = sum(not a for _, a in pairs)
    gold_not = sum(not g for g, _ in pairs)
    gold_yes = len(pairs) - gold_not
    precision = ratio(both_not, said_not)
    recall = ratio(both_not, gold_not)
    f1 = (
        round(2 * precision * recall / (precision + recall), 3)
        if precision and recall
        else None
    )
    return {
        "records": len(pairs),
        "accuracy": ratio(sum(g == a for g, a in pairs), len(pairs)),
        "not_opinion": {
            "gold": gold_not,
            "answered": said_not,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        },
        "opinion_recall": ratio(sum(g and a for g, a in pairs), gold_yes),
    }


def main() -> None:
    gold = read_gold()
    answers: dict[str, dict[int, bool]] = defaultdict(dict)
    conn = sqlite3.connect(DB)
    for cluster_id, source, is_opinion in conn.execute(
        "SELECT cluster_id, source, is_opinion FROM opinion_votes"
    ):
        answers[source][cluster_id] = is_opinion == "opinion"
    for cluster_id, record in gold.items():
        answers[HEADING_RULES][cluster_id] = record["doc_type"] in OPINION_HEADINGS

    results = {}
    for source in sorted(answers):
        scored = [
            (gold[c]["split"], gold[c]["is_opinion"], answer)
            for c, answer in answers[source].items()
            if c in gold
        ]
        results[source] = {
            name: summarize([(g, a) for split, g, a in scored if split in wanted])
            for name, wanted in (
                ("all", SPLITS),
                ("validation", ("validation",)),
                ("test", ("test",)),
            )
        }
    OUT.write_text(json.dumps(results, indent=1) + "\n")

    header = f"{'source':<22}{'split':<12}{'n':>6}{'acc':>7}{'P not':>7}{'R not':>7}{'F1 not':>8}{'R op':>7}"
    print(header)
    for source, by_split in results.items():
        for split, m in by_split.items():
            n = m["not_opinion"]
            print(
                f"{source:<22}{split:<12}{m['records']:>6}{m['accuracy']:>7}"
                f"{n['precision']!s:>7}{n['recall']!s:>7}{n['f1']!s:>8}"
                f"{m['opinion_recall']!s:>7}"
            )
    print(f"\n-> {OUT}")


if __name__ == "__main__":
    main()
