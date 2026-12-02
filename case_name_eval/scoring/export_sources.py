"""Write the gold sources' own 2,000-character answers as prediction files.

    python3 export_sources.py

Claude Opus and GPT-6.2 Sol supplied values while the gold names were built.
This writes what each returned from the first 2,000 characters to
../data/candidates/opus_building_2000.jsonl and ../data/candidates/sol_building_2000.jsonl, in
the format score.py reads, so they can be scored beside candidate models.
Opus answered every record; Sol answered only the records sent to it. Their
scores are inflated: a name both agreed on became gold without review.
Standard library only.
"""

import json
import sqlite3
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
OUT = DATA / "candidates"
SOL = "GPT-6.2 Sol"
SOL_SCORING = SOL + " (scoring only)"  # answers collected after the gold was finished
WIDE_NOTE = "8,000-character window.%"

# Records re-read at 8,000 characters keep their 2,000-character answer in the *_2k tables.
QUERIES = {
    "opus_building_2000": (
        """
        SELECT cluster_id, case_name_full, case_name FROM preannotations WHERE window = 2000
        UNION ALL
        SELECT cluster_id, case_name_full, case_name FROM preannotations_2k
        """,
        (),
    ),
    "sol_building_2000": (
        """
        SELECT cluster_id, case_name_full, case_name FROM suggestions
        WHERE source IN (?, ?) AND note NOT LIKE ?
        UNION ALL
        SELECT cluster_id, case_name_full, case_name FROM suggestions_2k WHERE source = ?
        """,
        (SOL, SOL_SCORING, WIDE_NOTE, SOL),
    ),
}


def main() -> None:
    conn = sqlite3.connect(DATA / "annotations.db")
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (query, params) in QUERIES.items():
        rows = conn.execute(query, params).fetchall()
        with (OUT / f"{name}.jsonl").open("w", encoding="utf-8") as out:
            for cluster_id, full, short in rows:
                item = {"cluster_id": cluster_id, "case_name_full": full, "case_name": short}
                out.write(json.dumps(item, ensure_ascii=False) + "\n")
        print(f"{name}: {len(rows)} records")


if __name__ == "__main__":
    main()
