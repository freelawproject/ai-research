"""Put scored models side by side on one split.

    python3 compare_models.py --names production luna_2000 haiku_2000 opus_building_2000 sol_building_2000
    python3 compare_models.py --names production luna_2000 haiku_2000 --common-to sol_building_2000

Reads the per-record scores score.py wrote to ../data/scores/<name>_records.jsonl.
`--common-to NAME` keeps only the records NAME has a prediction for, so a
source that answered part of the split is compared on the same records.
Prints one row per model and segment and writes ../results/comparison[_NAME].json.

Each model also gets its average tokens per record and a cost per 1,000
opinions, from the token counts saved with its answers in
../data/candidates/<name>.jsonl and the list prices in PRICES. The cost is the
real-time (on-demand) rate, which is how production calls the model; batch
calls cost half. Standard library only.
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCORES = HERE.parent / "data" / "scores"
RESULTS = HERE.parent / "results"
CANDIDATES = HERE.parent / "data" / "candidates"
SEGMENTS = ("all", "answerable", "beyond_2k", "no_case_name")
# List prices in dollars per million input and output tokens, on demand,
# as found in December 2026. Keyed by the start of a model's name.
PRICES = {
    "production": (0.15, 0.60),
    "luna": (0.10, 0.50),
    "haiku": (0.10, 0.50),
    "sol": (2.00, 10.00),
    "opus": (4.00, 20.00),
}
INPUT_KEYS = ("inputTokens", "cacheWriteInputTokens", "cacheReadInputTokens", "input_tokens", "prompt_tokens")
OUTPUT_KEYS = ("outputTokens", "output_tokens", "completion_tokens")


def cost(name: str) -> dict | None:
    """Average tokens per record and dollars per 1,000 opinions, when usage was saved."""
    path = CANDIDATES / f"{name}.jsonl"
    price = next((p for key, p in PRICES.items() if name.startswith(key)), None)
    if not path.exists() or price is None:
        return None
    usages = []
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            usage = json.loads(line).get("usage")
            if usage:
                usages.append(usage)
    if not usages:
        return None
    tokens_in = sum(u.get(k) or 0 for u in usages for k in INPUT_KEYS) / len(usages)
    tokens_out = sum(u.get(k) or 0 for u in usages for k in OUTPUT_KEYS) / len(usages)
    dollars = (tokens_in * price[0] + tokens_out * price[1]) / 1e6 * 1000
    return {
        "input_tokens": round(tokens_in),
        "output_tokens": round(tokens_out),
        "dollars_per_1000": round(dollars, 2),
    }

METRICS = (
    ("full", "match"), ("full", "strict"), ("full", "char_ngram"),
    ("short", "match"), ("short", "strict"), ("short", "char_ngram"), ("short", "returned"),
)


def load(name: str, split: str) -> dict[int, dict]:
    rows = {}
    with (SCORES / f"{name}_records.jsonl").open(encoding="utf-8") as lines:
        for line in lines:
            row = json.loads(line)
            if row["split"] == split:
                rows[row["cluster_id"]] = row
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--names", nargs="+", required=True)
    parser.add_argument("--split", default="validation")
    parser.add_argument("--common-to")
    args = parser.parse_args()

    keep = None
    if args.common_to:
        keep = {c for c, r in load(args.common_to, args.split).items() if r.get("predicted")}
    report = {}
    print(f"{'model':<16}{'segment':<14}{'n':>5}" + "".join(f"{f[:5]+' '+m:>16}" for f, m in METRICS))
    for name in args.names:
        buckets = defaultdict(list)
        for cluster_id, row in load(name, args.split).items():
            if keep is None or cluster_id in keep:
                buckets["all"].append(row)
                buckets[row["segment"]].append(row)
        report[name] = {}
        for seg in SEGMENTS:
            rows = buckets.get(seg, [])
            if not rows:
                continue
            means = {
                f"{field}_{metric}": round(sum(r[field][metric] for r in rows) / len(rows), 3)
                for field, metric in METRICS
            }
            report[name][seg] = {"n": len(rows), **means}
            print(f"{name:<16}{seg:<14}{len(rows):>5}" + "".join(f"{v:>16}" for v in means.values()))
    print()
    for name in args.names:
        spend = cost(name)
        if spend:
            report[name]["cost"] = spend
            print(
                f"{name:<16}{spend['input_tokens']:>7} in {spend['output_tokens']:>6} out"
                f"   ${spend['dollars_per_1000']:.2f} per 1,000 opinions"
            )
    suffix = f"_{args.common_to}" if args.common_to else ""
    out = RESULTS / f"comparison_{args.split}{suffix}.json"
    out.write_text(json.dumps(report, indent=1) + "\n")
    print(f"\n-> {out}")


if __name__ == "__main__":
    main()
