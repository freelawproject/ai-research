"""Put gold values up for a second look in the annotator's "Gold to re-check" tab.

    uv run python gold_checks.py load --file ../data/gold_checks/NAME.json \
        --answers ../data/candidates/luna_guidelines_4000.jsonl \
        --source "GPT-6 Luna (guidelines, 4,000 characters)"
    uv run python gold_checks.py list

`--file` is a JSON list of {cluster_id, field, reason}: `field` is "full" or
"short", `reason` says why the gold value is questioned. `--answers` is the
model's prediction file; its value for the field is shown beside the gold one.

Loading only adds rows to the `gold_checks` table. No label is changed: the
gold value changes only when a person edits and accepts it in the tab. A field
already in the table keeps its checked state and gets the new reason.
"""

import argparse
import json
from pathlib import Path

import store

COLUMN = {"full": "case_name_full", "short": "case_name"}


def cmd_load(args) -> None:
    items = json.loads(Path(args.file).read_text())
    with open(args.answers, encoding="utf-8") as lines:
        answers = {r["cluster_id"]: r for r in map(json.loads, lines)}
    with store.session() as conn:
        for item in items:
            answer = answers[item["cluster_id"]]
            conn.execute(
                """
                INSERT INTO gold_checks
                    (cluster_id, field, reason, model_source, model_value, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(cluster_id, field) DO UPDATE SET
                    reason = excluded.reason, model_source = excluded.model_source,
                    model_value = excluded.model_value
                """,
                (
                    item["cluster_id"],
                    item["field"],
                    item["reason"],
                    args.source,
                    " ".join((answer[COLUMN[item["field"]]] or "").split()),
                    store.now(),
                ),
            )
        conn.commit()
    print(f"{len(items)} fields loaded for re-check.")


def cmd_list(_args) -> None:
    with store.session() as conn:
        for r in conn.execute(
            "SELECT cluster_id, field, checked_at FROM gold_checks ORDER BY 1, 2"
        ):
            print(r["cluster_id"], r["field"], r["checked_at"] or "to check")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["load", "list"])
    parser.add_argument("--file")
    parser.add_argument("--answers")
    parser.add_argument("--source", default="Model")
    args = parser.parse_args()
    {"load": cmd_load, "list": cmd_list}[args.command](args)


if __name__ == "__main__":
    main()
