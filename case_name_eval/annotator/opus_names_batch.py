"""Claude Opus answers for every validation record, for scoring (Bedrock batch).

    conda run -n citator uv run --with boto3 python opus_names_batch.py select --chars 4000
    conda run -n citator uv run --with boto3 python opus_names_batch.py submit --chars 4000
    conda run -n citator uv run --with boto3 python opus_names_batch.py status --chars 4000
    conda run -n citator uv run --with boto3 python opus_names_batch.py fetch  --chars 4000
    conda run -n citator uv run --with boto3 python opus_names_batch.py retry  --chars 4000

Each request holds the same instructions as the GPT-6.2 Sol scoring run
(gpt_batch.py: the answer rules plus today's annotation guidelines) and the
first `--chars` characters of the document. The answers go to
../data/candidates/opus_<chars>.jsonl, in the format scoring/score.py reads.
Nothing is written to the label store, so the values that built the gold set
stay as they were.

`retry` asks again, with one direct call each, for records whose batch reply
held no answer. Needs an AWS session (aws sso login --profile dev-env) and
CITATOR_S3_BUCKET and CITATOR_BATCH_ROLE_ARN, which the citator conda
environment provides. Bedrock batch needs at least 100 records per job.
"""

import argparse
import json
import os
from datetime import datetime
from pathlib import Path

import boto3

import gpt_batch
import store

MODEL_ID = "us.anthropic.claude-opus-5"
ANTHROPIC_VERSION = "bedrock-2023-05-31"
MAX_TOKENS = 6000  # includes the model's thinking
AWS_PROFILE = "dev-env"
AWS_REGION = "us-west-2"
S3_PREFIX = "Citator/runs/case-name-eval-names"
RETRY_ATTEMPTS = 3
TOOL_NAME = "case_names"


def run_dir(chars: int) -> Path:
    path = store.DATA_DIR / "opus_batch" / f"validation_{chars}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def build_request(text: str, chars: int) -> dict:
    return {
        "anthropic_version": ANTHROPIC_VERSION,
        "max_tokens": MAX_TOKENS,
        "system": gpt_batch.system_prompt(chars)
        + f"\n\nAnswer by calling the {TOOL_NAME} tool once.",
        "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}],
        "tools": [
            {
                "name": TOOL_NAME,
                "description": "Record the two case names of the document.",
                "input_schema": gpt_batch.SCHEMA["schema"],
            }
        ],
        # Thinking is on, so the tool cannot be forced; the prompt asks for it.
        "thinking": {"type": "adaptive"},
        "tool_choice": {"type": "auto"},
    }


def read_meta(chars: int) -> dict:
    path = run_dir(chars) / "meta.json"
    return json.loads(path.read_text()) if path.exists() else {}


def write_meta(chars: int, meta: dict) -> None:
    (run_dir(chars) / "meta.json").write_text(json.dumps(meta, indent=1))


def cmd_select(args) -> None:
    conn = store.connect()
    rows = conn.execute(
        "SELECT cluster_id, substr(plain_text, 1, ?) FROM records "
        "WHERE split = 'validation' ORDER BY position",
        (args.chars,),
    ).fetchall()
    path = run_dir(args.chars) / "input.jsonl"
    with path.open("w", encoding="utf-8") as out:
        for cluster_id, text in rows:
            record = {
                "recordId": str(cluster_id),
                "modelInput": build_request(text, args.chars),
            }
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    write_meta(args.chars, {"model": MODEL_ID, "chars": args.chars, "requests": len(rows)})
    print(f"{len(rows)} requests -> {path}")


def batch_settings() -> tuple[str, str]:
    bucket = os.environ.get("CITATOR_S3_BUCKET", "")
    role = os.environ.get("CITATOR_BATCH_ROLE_ARN", "")
    if not bucket or not role:
        raise SystemExit(
            "CITATOR_S3_BUCKET and CITATOR_BATCH_ROLE_ARN are not set "
            "(run through `conda run -n citator`)."
        )
    return bucket, role


def aws(service: str):
    return boto3.Session(profile_name=AWS_PROFILE).client(service, region_name=AWS_REGION)


def cmd_submit(args) -> None:
    meta = read_meta(args.chars)
    if meta.get("job_arn"):
        raise SystemExit(f"Already submitted: {meta['job_arn']}")
    bucket, role = batch_settings()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = f"{S3_PREFIX}/{stamp}"
    aws("s3").upload_file(
        str(run_dir(args.chars) / "input.jsonl"), bucket, f"{prefix}/input.jsonl"
    )
    response = aws("bedrock").create_model_invocation_job(
        jobName=f"case-name-eval-names-{stamp}",
        modelId=MODEL_ID,
        roleArn=role,
        inputDataConfig={
            "s3InputDataConfig": {
                "s3Uri": f"s3://{bucket}/{prefix}/input.jsonl",
                "s3InputFormat": "JSONL",
            }
        },
        outputDataConfig={"s3OutputDataConfig": {"s3Uri": f"s3://{bucket}/{prefix}/output/"}},
    )
    meta.update(job_arn=response["jobArn"], s3_prefix=prefix, submitted=stamp)
    write_meta(args.chars, meta)
    print(f"Submitted {response['jobArn']}")


def job_status(meta: dict) -> str:
    job = aws("bedrock").get_model_invocation_job(jobIdentifier=meta["job_arn"])
    return f"{job['status']} {job.get('message', '')}".strip()


def cmd_status(args) -> None:
    print(job_status(read_meta(args.chars)))


def answer_of(model_output: dict) -> dict | None:
    """The tool input of a Messages response, or None when the tool was not called."""
    for block in model_output.get("content") or []:
        if block.get("type") == "tool_use" and block.get("name") == TOOL_NAME:
            answer = block.get("input") or {}
            if "case_name_full" in answer and "case_name" in answer:
                return answer
    return None


def answers_path(chars: int) -> Path:
    folder = store.DATA_DIR / "candidates"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"opus_{chars}.jsonl"


def as_row(cluster_id: int, output: dict) -> dict | None:
    answer = answer_of(output)
    if answer is None:
        return None
    return {
        "cluster_id": cluster_id,
        "model": MODEL_ID,
        **answer,
        "usage": output.get("usage"),
    }


def cmd_fetch(args) -> None:
    meta = read_meta(args.chars)
    bucket, _ = batch_settings()
    status = job_status(meta)
    if not status.startswith("Completed"):
        raise SystemExit(f"Job is not finished: {status}")
    s3 = aws("s3")
    lines = []
    pages = s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=f"{meta['s3_prefix']}/output/"
    )
    for page in pages:
        for item in page.get("Contents", []):
            if item["Key"].endswith(".jsonl.out"):
                body = s3.get_object(Bucket=bucket, Key=item["Key"])["Body"].read()
                lines += body.decode("utf-8").splitlines()
    (run_dir(args.chars) / "output.jsonl").write_text("\n".join(lines) + "\n")

    written, problems = 0, []
    with answers_path(args.chars).open("w", encoding="utf-8") as out:
        for line in lines:
            item = json.loads(line)
            output = item.get("modelOutput") or {}
            row = as_row(int(item["recordId"]), output)
            if row is None:
                problems.append(
                    (item["recordId"], item.get("error") or output.get("stop_reason"))
                )
                continue
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            written += 1
    print(f"{written} of {meta['requests']} answers -> {answers_path(args.chars)}")
    if problems:
        print(f"{len(problems)} without an answer: {problems[:10]}")


def cmd_retry(args) -> None:
    path = answers_path(args.chars)
    with path.open(encoding="utf-8") as lines:
        have = {json.loads(line)["cluster_id"] for line in lines}
    runtime = aws("bedrock-runtime")
    with (run_dir(args.chars) / "input.jsonl").open(encoding="utf-8") as requests, (
        path.open("a", encoding="utf-8")
    ) as out:
        for line in requests:
            record = json.loads(line)
            cluster_id = int(record["recordId"])
            if cluster_id in have:
                continue
            row = None
            for _attempt in range(RETRY_ATTEMPTS):
                response = runtime.invoke_model(
                    modelId=MODEL_ID, body=json.dumps(record["modelInput"])
                )
                row = as_row(cluster_id, json.loads(response["body"].read()))
                if row:
                    break
            if row:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"{cluster_id}: {'answered' if row else 'no answer'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["select", "submit", "status", "fetch", "retry"])
    parser.add_argument("--chars", type=int, default=4000)
    args = parser.parse_args()
    {
        "select": cmd_select,
        "submit": cmd_submit,
        "status": cmd_status,
        "fetch": cmd_fetch,
        "retry": cmd_retry,
    }[args.command](args)


if __name__ == "__main__":
    main()
