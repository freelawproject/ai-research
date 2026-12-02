"""Ask a decision model whether each record is an opinion, from the model input.

    python3 opinion_votes.py requests --model jev-1.14.0
    # send them with run_systemone.py (see ../docs/reproduce.md)
    python3 opinion_votes.py load --run jev_opinion --source "Jev 1.14"

`requests` writes one request per record to
../data/decision_model/requests/<model>_opinion.jsonl. The state is the first
2,000 characters of the document; the questions come from opinion_v1.json.
`--chars 8000` sends the first 8,000 characters instead and writes
<model>_opinion_8k.jsonl.

`load` reads the run's answers and stores, per record, the model's choice and
its probability in the `opinion_votes` table of the label store. Labels a
person confirmed are not touched. Standard library only.
"""

import argparse
import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
DB = DATA / "annotations.db"
OUT = DATA / "decision_model"
PROMPT = HERE / "opinion_v1.json"
MODEL_INPUT_CHARS = 2000  # what the production call reads

SCHEMA = """
CREATE TABLE IF NOT EXISTS opinion_votes (
    cluster_id   INTEGER NOT NULL,
    source       TEXT NOT NULL,
    is_opinion   TEXT NOT NULL,     -- 'opinion' or 'not opinion'
    probability  REAL,              -- the model's probability for that choice, when it gives one
    kind         TEXT NOT NULL,     -- the model's document kind
    created_at   TEXT NOT NULL,
    PRIMARY KEY (cluster_id, source)
);
"""


def cmd_requests(args) -> None:
    raw = PROMPT.read_bytes()
    wide = args.chars != MODEL_INPUT_CHARS
    # The prompt names the length of the text, so a wider read says its own.
    prompt = json.loads(
        raw.decode("utf-8").replace(f"{MODEL_INPUT_CHARS:,}", f"{args.chars:,}")
    )
    suffix = f"_{args.chars // 1000}k" if wide else ""
    questions = {
        name: {k: q[k] for k in ("type", "instructions", "criteria")}
        for name, q in prompt["questions"].items()
    }
    conn = sqlite3.connect(DB)
    rows = conn.execute(
        "SELECT cluster_id, substr(plain_text, 1, ?) FROM records ORDER BY position",
        (args.chars,),
    ).fetchall()
    path = OUT / "requests" / f"{args.model.replace('/', '_')}_opinion{suffix}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as out:
        for cluster_id, text in rows:
            record = {
                "key": str(cluster_id),
                "prompt": prompt["version"] + suffix,
                "prompt_sha": hashlib.sha256(raw).hexdigest(),
                "body": {
                    "model": args.model,
                    "state": {"document_start": text},
                    "questions": questions,
                },
            }
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"{len(rows)} requests -> {path}")


def cmd_load(args) -> None:
    path = OUT / "runs" / args.run / "outputs.jsonl"
    conn = sqlite3.connect(DB)
    conn.executescript(SCHEMA)
    loaded, errors = 0, []
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        answers = row.get("answers") or {}
        if row.get("error") or "is_opinion" not in answers:
            errors.append(row["key"])
            continue
        vote = answers["is_opinion"]
        choice = vote["choice"]
        conn.execute(
            """
            INSERT INTO opinion_votes VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(cluster_id, source) DO UPDATE SET
                is_opinion = excluded.is_opinion,
                probability = excluded.probability, kind = excluded.kind,
                created_at = excluded.created_at
            """,
            (
                int(row["key"]),
                args.source,
                choice,
                float(vote["probabilities"][choice]),
                answers.get("kind", {}).get("choice", ""),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        loaded += 1
    conn.commit()
    print(f"Loaded {loaded} votes as {args.source!r}.")
    if errors:
        print(f"{len(errors)} records without an answer: {errors[:10]}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    requests = sub.add_parser("requests")
    requests.add_argument("--model", default="jev-1.14.0")
    requests.add_argument(
        "--chars",
        type=int,
        default=MODEL_INPUT_CHARS,
        help="how much of the document's start to send",
    )
    load = sub.add_parser("load")
    load.add_argument("--run", required=True)
    load.add_argument("--source", required=True)
    args = parser.parse_args()
    {"requests": cmd_requests, "load": cmd_load}[args.command](args)


if __name__ == "__main__":
    main()
