"""Ask Claude Opus, through Bedrock batch inference, whether selected records are opinions.

    conda run -n citator uv run --no-project --with boto3 python opus_batch.py select
    conda run -n citator uv run --no-project --with boto3 python opus_batch.py submit
    conda run -n citator uv run --no-project --with boto3 python opus_batch.py status
    conda run -n citator uv run --no-project --with boto3 python opus_batch.py fetch
    conda run -n citator uv run --no-project --with boto3 python opus_batch.py retry

`select` writes the batch input. It takes every record on which the decision models disagree about
opinion or not, plus a fixed-seed sample of the records on which they all
agree. Each request holds the first 2,000 characters of the document, the
same text the decision models saw.

`fetch` stores Opus's answer per record in the `opinion_votes` table of the
label store, next to the decision models' votes. `retry` asks again, with one
direct call each, for the records whose batch reply held no answer.

Needs an AWS session (aws sso login --profile dev-env) and the batch settings
CITATOR_S3_BUCKET and CITATOR_BATCH_ROLE_ARN, which the citator conda
environment provides. The submit and status calls follow
citator-pipeline/utils/batch_utils.py. Bedrock batch needs at least 100
records per job.
"""

import argparse
import hashlib
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

import boto3

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
DB = DATA / "annotations.db"
RUN_DIR = DATA / "decision_model" / "opus"
PROMPT = HERE / "opinion_v1.json"

MODEL_ID = "us.anthropic.claude-opus-5"
SOURCE = "Opus 5"
ANTHROPIC_VERSION = "bedrock-2023-05-31"
MAX_TOKENS = 4000  # includes the model's thinking
AWS_PROFILE = "dev-env"
AWS_REGION = "us-west-2"
S3_PREFIX = "Citator/runs/case-name-eval-opinion"
DECISION_SOURCES = ("Jev 1.14", "mammoth-1", "Drex Max v1.2")
AGREED_SAMPLE = 200
SEED = "opinion-opus-v1"
RETRY_ATTEMPTS = 3

TOOL_NAME = "record_document_type"


def build_request(text: str, prompt: dict) -> dict:
    """One Messages request that asks both questions and answers through a tool."""
    opinion = prompt["questions"]["is_opinion"]
    kind = prompt["questions"]["kind"]
    system = (
        "You classify documents filed in United States federal district and "
        "bankruptcy courts. You are given the first 2,000 characters of one "
        "document.\n\n"
        "Question 1: is the document an opinion?\n"
        + "\n".join(f"- {k}: {v}" for k, v in opinion["criteria"].items())
        + "\n\nQuestion 2: what kind of document is it?\n"
        + "\n".join(f"- {k}: {v}" for k, v in kind["criteria"].items())
        + f"\n\nAnswer by calling the {TOOL_NAME} tool once."
    )
    tool = {
        "name": TOOL_NAME,
        "description": "Record whether the document is an opinion and what kind it is.",
        "input_schema": {
            "type": "object",
            "properties": {
                "is_opinion": {"type": "string", "enum": list(opinion["criteria"])},
                "kind": {"type": "string", "enum": list(kind["criteria"])},
                "reason": {
                    "type": "string",
                    "description": "One short sentence naming what in the text decided it.",
                },
            },
            "required": ["is_opinion", "kind", "reason"],
        },
    }
    return {
        "anthropic_version": ANTHROPIC_VERSION,
        "max_tokens": MAX_TOKENS,
        "system": system,
        "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}],
        "tools": [tool],
        # Thinking is on, so the tool cannot be forced; the prompt asks for it.
        "thinking": {"type": "adaptive"},
        "tool_choice": {"type": "auto"},
    }


def cmd_select(_args) -> None:
    conn = sqlite3.connect(DB)
    marks = ",".join("?" * len(DECISION_SOURCES))
    votes: dict[int, dict[str, str]] = {}
    for cluster_id, source, is_opinion in conn.execute(
        f"SELECT cluster_id, source, is_opinion FROM opinion_votes WHERE source IN ({marks})",
        DECISION_SOURCES,
    ):
        votes.setdefault(cluster_id, {})[source] = is_opinion
    complete = {c: v for c, v in votes.items() if len(v) == len(DECISION_SOURCES)}
    if len(complete) < len(votes):
        print(
            f"{len(votes) - len(complete)} records lack a vote from every model; left out."
        )

    disputed = sorted(c for c, v in complete.items() if len(set(v.values())) > 1)
    agreed = sorted(
        (c for c, v in complete.items() if len(set(v.values())) == 1),
        key=lambda c: hashlib.md5(f"{c}|{SEED}".encode()).hexdigest(),
    )
    sample = sorted(agreed[:AGREED_SAMPLE])

    prompt = json.loads(PROMPT.read_text())
    texts = dict(conn.execute("SELECT cluster_id, llm_input FROM records"))
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    with (RUN_DIR / "input.jsonl").open("w", encoding="utf-8") as out:
        for cluster_id in disputed + sample:
            record = {
                "recordId": str(cluster_id),
                "modelInput": build_request(texts[cluster_id], prompt),
            }
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    meta = {
        "model": MODEL_ID,
        "disputed": disputed,
        "agreed_sample": sample,
        "agreed_total": len(agreed),
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    (RUN_DIR / "meta.json").write_text(json.dumps(meta, indent=1))
    print(
        f"{len(disputed)} disputed + {len(sample)} of {len(agreed)} agreed "
        f"= {len(disputed) + len(sample)} requests -> {RUN_DIR / 'input.jsonl'}"
    )


def aws_clients():
    session = boto3.Session(profile_name=AWS_PROFILE)
    return (
        session.client("s3", region_name=AWS_REGION),
        session.client("bedrock", region_name=AWS_REGION),
    )


def batch_settings() -> tuple[str, str]:
    bucket = os.environ.get("CITATOR_S3_BUCKET", "")
    role = os.environ.get("CITATOR_BATCH_ROLE_ARN", "")
    if not bucket or not role:
        raise SystemExit(
            "CITATOR_S3_BUCKET and CITATOR_BATCH_ROLE_ARN are not set "
            "(run through `conda run -n citator`)."
        )
    return bucket, role


def read_meta() -> dict:
    return json.loads((RUN_DIR / "meta.json").read_text())


def cmd_submit(_args) -> None:
    meta = read_meta()
    if meta.get("job_arn"):
        raise SystemExit(f"Already submitted: {meta['job_arn']}")
    bucket, role = batch_settings()
    s3, bedrock = aws_clients()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = f"{S3_PREFIX}/{stamp}"
    s3.upload_file(str(RUN_DIR / "input.jsonl"), bucket, f"{prefix}/input.jsonl")
    response = bedrock.create_model_invocation_job(
        jobName=f"case-name-eval-opinion-{stamp}",
        modelId=MODEL_ID,
        roleArn=role,
        inputDataConfig={
            "s3InputDataConfig": {
                "s3Uri": f"s3://{bucket}/{prefix}/input.jsonl",
                "s3InputFormat": "JSONL",
            }
        },
        outputDataConfig={
            "s3OutputDataConfig": {"s3Uri": f"s3://{bucket}/{prefix}/output/"}
        },
    )
    meta.update(job_arn=response["jobArn"], s3_prefix=prefix, submitted=stamp)
    (RUN_DIR / "meta.json").write_text(json.dumps(meta, indent=1))
    print(f"Submitted {response['jobArn']}")


def job_status(bedrock, meta: dict) -> str:
    job = bedrock.get_model_invocation_job(jobIdentifier=meta["job_arn"])
    return f"{job['status']} {job.get('message', '')}".strip()


def cmd_status(_args) -> None:
    _, bedrock = aws_clients()
    print(job_status(bedrock, read_meta()))


def answer_of(model_output: dict) -> dict | None:
    """The tool input of a Messages response, or None when the tool was not called."""
    for block in model_output.get("content") or []:
        if block.get("type") == "tool_use" and block.get("name") == TOOL_NAME:
            return block.get("input")
    return None


def save_vote(conn, cluster_id: int, answer: dict) -> None:
    conn.execute(
        """
        INSERT INTO opinion_votes VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(cluster_id, source) DO UPDATE SET
            is_opinion = excluded.is_opinion,
            probability = excluded.probability, kind = excluded.kind,
            created_at = excluded.created_at
        """,
        (
            cluster_id,
            SOURCE,
            answer["is_opinion"],
            None,  # Opus returns a choice, not a probability
            answer.get("kind", ""),
            datetime.now().isoformat(timespec="seconds"),
        ),
    )


def cmd_fetch(_args) -> None:
    meta = read_meta()
    bucket, _ = batch_settings()
    s3, bedrock = aws_clients()
    status = job_status(bedrock, meta)
    if not status.startswith("Completed"):
        raise SystemExit(f"Job is not finished: {status}")

    lines = []
    pages = s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=f"{meta['s3_prefix']}/output/"
    )
    for page in pages:
        for item in page.get("Contents", []):
            if item["Key"].endswith(".jsonl.out"):
                body = s3.get_object(Bucket=bucket, Key=item["Key"])["Body"].read()
                lines += body.decode("utf-8").splitlines()
    (RUN_DIR / "output.jsonl").write_text("\n".join(lines) + "\n")

    conn = sqlite3.connect(DB)
    loaded, problems, tokens = 0, [], {"input": 0, "output": 0}
    for line in lines:
        row = json.loads(line)
        output = row.get("modelOutput") or {}
        usage = output.get("usage") or {}
        tokens["input"] += usage.get("input_tokens", 0)
        tokens["output"] += usage.get("output_tokens", 0)
        answer = answer_of(output)
        if not answer or "is_opinion" not in answer:
            problems.append(
                (row.get("recordId"), row.get("error") or output.get("stop_reason"))
            )
            continue
        save_vote(conn, int(row["recordId"]), answer)
        loaded += 1
    conn.commit()
    print(f"Loaded {loaded} votes as {SOURCE!r}.")
    print(f"Tokens: {tokens['input']:,} input, {tokens['output']:,} output.")
    if problems:
        print(f"{len(problems)} records without an answer: {problems[:10]}")


def cmd_retry(_args) -> None:
    """Ask again, one direct call each, for the batch records without an answer."""
    conn = sqlite3.connect(DB)
    have = {
        row[0]
        for row in conn.execute(
            "SELECT cluster_id FROM opinion_votes WHERE source = ?", (SOURCE,)
        )
    }
    runtime = boto3.Session(profile_name=AWS_PROFILE).client(
        "bedrock-runtime", region_name=AWS_REGION
    )
    with (RUN_DIR / "input.jsonl").open(encoding="utf-8") as lines, (
        RUN_DIR / "retry_output.jsonl"
    ).open("a", encoding="utf-8") as out:
        for line in lines:
            record = json.loads(line)
            cluster_id = int(record["recordId"])
            if cluster_id in have:
                continue
            answer = None
            for attempt in range(1, RETRY_ATTEMPTS + 1):
                response = runtime.invoke_model(
                    modelId=MODEL_ID, body=json.dumps(record["modelInput"])
                )
                output = json.loads(response["body"].read())
                out.write(
                    json.dumps({"recordId": record["recordId"], "modelOutput": output})
                    + "\n"
                )
                answer = answer_of(output)
                if answer and "is_opinion" in answer:
                    break
                answer = None
            if answer:
                save_vote(conn, cluster_id, answer)
                print(f"{cluster_id}: {answer['is_opinion']} ({answer.get('kind')}), attempt {attempt}")
            else:
                print(f"{cluster_id}: no answer after {RETRY_ATTEMPTS} attempts")
    conn.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["select", "submit", "status", "fetch", "retry"])
    args = parser.parse_args()
    commands = {
        "select": cmd_select,
        "submit": cmd_submit,
        "status": cmd_status,
        "fetch": cmd_fetch,
        "retry": cmd_retry,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
