"""Send the production prompt to a candidate replacement model on Bedrock.

    uv run --no-project --with boto3 --with openai python run_candidates.py --model luna --limit 1
    uv run --no-project --with boto3 --with openai python run_candidates.py --model haiku --chars 8000
    uv run --no-project --with boto3 --with openai python run_candidates.py --model luna --chars 4000 --prompt guidelines

Each request holds the production system prompt and the first `--chars`
characters of the document (default 2,000, as in production). The model
answers through a tool whose two fields, `case_name_full` and `case_name`,
are both required; production's reply format leaves them optional, which is
how the short name went missing. Run it from this folder.

`--prompt guidelines` swaps the production prompt for the instructions the
GPT-6.2 Sol and Claude Opus scoring runs read (../annotator/gpt_batch.py: the
answer rules plus today's annotation guidelines) and their reply format. The
answers then go to ../data/candidates/<model>_guidelines_<chars>.jsonl.

`--prompt guidelines_v2` adds prompts/checks_v2.md after those instructions: a
list of the most common mistakes of the first guidelines run, each with
invented examples. `guidelines_v3` adds prompts/checks_v3.md, which also says
what the short name drops. `lean_v4` sends prompts/lean_v4.md alone: the same
rules and the v2 checks merged into one shorter text, without the notes that
only an annotator needs. `trim_v5` is `guidelines_v2` with the guideline text
swapped for prompts/guidelines_model.md, a copy without the notes for
annotators (flags, ruling dates, the 2,000 and 8,000 character steps); every
rule, example and check is unchanged. `production_v6` sends
prompts/production_v6.md alone: the `guidelines_v2` text with the wording for
annotators rewritten for production use (flags become `notes` and
`caption_in_input`, 2,000 and 8,000 become the 4,000 characters sent), sentence
for sentence, nothing removed. `production_v7` is `production_v6` with a
reply of the two names only: no `caption_in_input`, no `notes`. Answers go to <model>_<prompt>_<chars>.jsonl.

Reads records from ../data/annotations.db in sample order. Appends one JSON
line per record to ../data/candidates/<model>_<chars>.jsonl and skips records
already there. `to_predictions` in ../scoring reads these files. Needs an AWS
session: aws sso login --profile dev-env.
"""

import argparse
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3
from prod_code.system import CASE_NAME_EXTRACT_SYSTEM

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "annotator"))

import gpt_batch  # noqa: E402  (lives in ../annotator)

DATA_DIR = HERE.parent / "data"
OUT_DIR = DATA_DIR / "candidates"
AWS_PROFILE = "dev-env"
AWS_REGION = "us-west-2"
MAX_TOKENS = 2000  # room for a reasoning model's thinking plus the answer
TOOL_NAME = "CaseNameExtractionResponse"
# Text added after the guideline instructions, per --prompt value.
CHECKS = {
    "guidelines": None,
    "guidelines_v2": HERE / "prompts" / "checks_v2.md",
    "guidelines_v3": HERE / "prompts" / "checks_v3.md",
}
# Prompts that stand alone, with no guideline text before them. Same reply format.
STANDALONE = {
    "lean_v4": HERE / "prompts" / "lean_v4.md",
    "production_v6": HERE / "prompts" / "production_v6.md",
    "production_v7": HERE / "prompts" / "production_v7.md",
}
# Prompts whose reply holds the two names only (the TOOL above).
TWO_FIELDS = {"production", "production_v7"}
# Answer rules, then a guideline file, then a checks file.
COMPOSED = {
    "trim_v5": (HERE / "prompts" / "guidelines_model.md", HERE / "prompts" / "checks_v2.md")
}

# Bedrock model ids. `temperature` is left out where the model rejects it.
MODELS = {
    "luna": {"id": "us.openai.gpt-6-luna", "temperature": None},
    "haiku": {"id": "us.anthropic.claude-haiku-5-5", "temperature": None},
    "mistral": {"id": "mistral.ministral-3-14b-instruct", "temperature": 0.0},
}

TOOL = {
    "toolSpec": {
        "name": TOOL_NAME,
        "description": "Return the case name extracted from the document.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "case_name_full": {
                        "type": "string",
                        "description": "The full case name. Empty when the document has none.",
                    },
                    "case_name": {
                        "type": "string",
                        "description": "The short case name. Empty when the document has none.",
                    },
                },
                "required": ["case_name_full", "case_name"],
            }
        },
    }
}


GUIDELINES_TOOL = {
    "toolSpec": {
        "name": gpt_batch.SCHEMA["name"],
        "description": "Record the two case names of the document.",
        "inputSchema": {"json": gpt_batch.SCHEMA["schema"]},
    }
}


def call(client, model: dict, text: str, system: str, tool: dict) -> dict:
    """One request. Returns the two names, the raw reply and the token counts."""
    config = {"maxTokens": MAX_TOKENS}
    if model["temperature"] is not None:
        config["temperature"] = model["temperature"]
    try:
        response = client.converse(
            modelId=model["id"],
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": text}]}],
            inferenceConfig=config,
            toolConfig={
                "tools": [tool],
                "toolChoice": {"tool": {"name": tool["toolSpec"]["name"]}},
            },
        )
    except Exception as e:  # the outcome of every record is recorded, including failures
        return {"error": f"{type(e).__name__}: {e}"[:600]}
    blocks = response["output"]["message"]["content"]
    answer = next((b["toolUse"]["input"] for b in blocks if "toolUse" in b), None)
    usage = response.get("usage", {})
    return {
        "error": None if answer else "no tool call in the reply",
        "case_name_full": (answer or {}).get("case_name_full"),
        "case_name": (answer or {}).get("case_name"),
        "stop_reason": response.get("stopReason"),
        "raw_text": " ".join(b["text"] for b in blocks if "text" in b),
        "input_tokens": usage.get("inputTokens"),
        "output_tokens": usage.get("outputTokens"),
        "usage": usage,
        "latency_ms": response.get("metrics", {}).get("latencyMs"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", required=True, choices=list(MODELS))
    parser.add_argument("--chars", type=int, default=2000)
    parser.add_argument("--split", default="validation")
    parser.add_argument("--prompt", choices=["production", *CHECKS, *STANDALONE, *COMPOSED], default="production")
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument(
        "--run", type=int, default=1,
        help="repeat number; runs after the first add _r<N> to the output name "
        "(a split other than validation adds _<split> before it)",
    )
    args = parser.parse_args()

    model = MODELS[args.model]
    guidelines = args.prompt != "production"
    system = CASE_NAME_EXTRACT_SYSTEM
    if args.prompt in STANDALONE:
        system = STANDALONE[args.prompt].read_text().replace("{window}", f"{args.chars:,}")
    elif args.prompt in COMPOSED:
        rules, checks = COMPOSED[args.prompt]
        system = (
            gpt_batch.INSTRUCTIONS.format(window=args.chars, wide_note="")
            + rules.read_text()
            + "\n"
            + checks.read_text()
        )
    elif guidelines:
        system = gpt_batch.system_prompt(args.chars)
        if CHECKS[args.prompt]:
            system += "\n" + CHECKS[args.prompt].read_text()
    tool = TOOL if args.prompt in TWO_FIELDS else GUIDELINES_TOOL
    label = f"{args.model}_{args.prompt}" if guidelines else args.model
    suffix = "" if args.split == "validation" else f"_{args.split}"
    suffix += f"_r{args.run}" if args.run > 1 else ""
    path = OUT_DIR / f"{label}_{args.chars}{suffix}.jsonl"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    done = set()
    if path.exists():
        with path.open(encoding="utf-8") as lines:
            done = {r["cluster_id"] for r in map(json.loads, lines) if not r["error"]}
    conn = sqlite3.connect(DATA_DIR / "annotations.db")
    rows = [
        row
        for row in conn.execute(
            "SELECT cluster_id, substr(plain_text, 1, ?) FROM records "
            "WHERE split = ? ORDER BY position",
            (args.chars, args.split),
        )
        if row[0] not in done
    ][: args.limit]
    client = boto3.Session(profile_name=AWS_PROFILE).client(
        "bedrock-runtime", region_name=AWS_REGION
    )

    def one(row) -> dict:
        cluster_id, text = row
        return {"cluster_id": cluster_id, "model": model["id"], **call(client, model, text, system, tool)}

    errors = 0
    with ThreadPoolExecutor(args.workers) as pool, path.open("a", encoding="utf-8") as out:
        for result in pool.map(one, rows):
            errors += bool(result["error"])
            out.write(json.dumps(result, ensure_ascii=False) + "\n")
    print(f"{label}: {len(rows)} sent, {errors} errors -> {path}")


if __name__ == "__main__":
    main()
