"""Write extraction-model requests for the records classed as opinions.

    python3 make_requests.py --design direct
    python3 make_requests.py --design parties --split validation

Reads the gold class from ../data/gold/{validation,test}.jsonl (`is_opinion`)
and the text from ../data/annotations.db. Writes one request per opinion to
../data/extraction_model/requests/<design>_<chars>.jsonl. The state is the
first `--chars` characters of the document (default 4,000); the fields come
from fields_v2.json. Sends nothing; run_clairic.py sends. Standard library only.
"""

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
DB = DATA / "annotations.db"
OUT = DATA / "extraction_model" / "requests"
PROMPT = HERE / "fields_v2.json"
SPLITS = ("validation", "test")
DEFAULT_CHARS = 4000


def opinion_ids(splits: tuple[str, ...]) -> list[tuple[int, str]]:
    ids = []
    for split in splits:
        with (DATA / "gold" / f"{split}.jsonl").open(encoding="utf-8") as lines:
            for line in lines:
                record = json.loads(line)
                if record["is_opinion"]:
                    ids.append((record["cluster_id"], split))
    return ids


def main() -> None:
    raw = PROMPT.read_bytes()
    prompt = json.loads(raw)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--design", required=True, choices=list(prompt["designs"]))
    parser.add_argument("--split", choices=SPLITS, help="default: both splits")
    parser.add_argument("--chars", type=int, default=DEFAULT_CHARS)
    args = parser.parse_args()

    fields = prompt["designs"][args.design]["fields"]
    conn = sqlite3.connect(DB)
    OUT.mkdir(parents=True, exist_ok=True)
    name = f"{args.design}_{args.chars}" + (f"_{args.split}" if args.split else "")
    path = OUT / f"{name}.jsonl"
    ids = opinion_ids((args.split,) if args.split else SPLITS)
    with path.open("w", encoding="utf-8") as out:
        for cluster_id, split in ids:
            (text,) = conn.execute(
                "SELECT substr(plain_text, 1, ?) FROM records WHERE cluster_id = ?",
                (args.chars, cluster_id),
            ).fetchone()
            record = {
                "key": str(cluster_id),
                "meta": {"split": split, "chars": len(text)},
                "prompt": f"{prompt['version']}:{args.design}",
                "prompt_sha": hashlib.sha256(raw).hexdigest()[:12],
                "body": {
                    "model": "clairic",
                    "state": text,
                    "fields": fields,
                    "options": {"return_state_text": True},
                },
            }
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"{len(ids)} requests -> {path}")


if __name__ == "__main__":
    main()
