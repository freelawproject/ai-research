# Reproducing the case-name evaluation set

Commands for each step, in order. The method, the numbers and the results are
in [`../readme.md`](../readme.md). Paths are relative to `case_name_eval/`.

## 0. Get the existing data

The data is at `s3://flp-ai-private/Golden-DO-NOT-DELETE/case-law/case-name-eval/`,
not in the repository. To work with the finished set, skip steps 1 to 3.

```bash
aws sso login --profile dev-env
./sync_data.sh pull     # S3 -> data/
./sync_data.sh push     # data/ -> S3, after a change
```

Nothing is deleted on either side. Local safety copies in `data/backups/` are
not uploaded.

## 1. Pull the sample

Both queries read the CourtListener replica and write nothing to it. They run
from the Django shell in the `cl-django` container.

```bash
docker cp sampling/. cl-django:/opt/courtlistener/case_name_sampling/

# Candidates per stratum. Adjust the quotas in pull_sample.sql if needed.
docker exec -e STEP=counts cl-django python manage.py shell -c \
    "exec(open('case_name_sampling/run_in_django.py').read())"

# The sample.
docker exec -e STEP=pull cl-django python manage.py shell -c \
    "exec(open('case_name_sampling/run_in_django.py').read())"
mkdir -p data
docker cp cl-django:/opt/courtlistener/case_name_sampling/sample_2k.csv data/
```

- The runner uses the container's default database connection. Add `-e DB_ALIAS=replica` for another Django database alias.
- After editing a query, repeat the first `docker cp`. The `/.` makes it overwrite.
- The two SQL files repeat the candidate and stratum rules. Change both together.
- Change `seed` in `pull_sample.sql` for a different draw.

`data/sample_2k.csv` columns (on S3 as `sample_2k.csv`):

| Column | Meaning |
|---|---|
| `cluster_id`, `opinion_id`, `docket_id`, `recap_document_id` | Identifiers |
| `court_id`, `jurisdiction`, `docket_number`, `nature_of_suit`, `date_created`, `extracted_by_ocr` | Metadata for slicing results |
| `stratum`, `in_quota` | Sampling stratum, and whether the row filled a quota or topped one up |
| `current_case_name`, `current_case_name_full` | Names on the cluster when the sample was pulled |
| `docket_case_name`, `docket_case_name_full` | Names on the docket |
| `pre_update_case_name`, `pre_update_case_name_full`, `first_update_at` | Cluster names before the cluster's first change. Empty if it never changed. |
| `llm_input` | First 2,000 characters of the text |
| `plain_text_length`, `plain_text` | Full text |

## 2. Build the gold names

All commands run from `annotator/`. Model calls need `OPENAI_KEY`, which
`conda run -n citator` provides.

```bash
# Load the sample, assign the splits, set the document types
uv run python load_sample.py
uv run python doc_types.py

# Opus pass: write 40 batches of 50 records, run one sub-agent per batch
# following ../preannotation_brief.md, then check and load the outputs
uv run python make_batches.py
#   reads  ../data/preannotate/batches/batch_NNN.json
#   writes ../data/preannotate/outputs/batch_NNN.json
uv run python collect_preannotations.py

# GPT-6.2 Sol on the records where Opus and production differ, then on the
# short names still unlabeled (export, submit, wait, fetch for each run)
conda run -n citator uv run python gpt_batch.py export --run sol_disagreements --select full
conda run -n citator uv run python gpt_batch.py submit --run sol_disagreements
conda run -n citator uv run python gpt_batch.py wait   --run sol_disagreements
conda run -n citator uv run python gpt_batch.py fetch  --run sol_disagreements
#   repeat with: --run sol_short --select short

# Wider read for captions missing or cut off at 2,000 characters
uv run python window_rerun.py batches        # then one sub-agent per batch
uv run python window_rerun.py collect
#   repeat the gpt_batch steps with: --run sol_wide --select wide
(cd ../prod_replay && conda run -n citator uv run python replay_prod.py \
    --wide-set --run gpt-4o-mini_prod-prompt_8k --max-tokens 2000)
uv run python load_suggestions.py \
    --file ../data/prod_replay/gpt-4o-mini_prod-prompt_8k.jsonl \
    --source "GPT-4o-mini (8K window)"

# Review what the sources did not settle
uv run uvicorn app:app --port 8215          # http://127.0.0.1:8215

# Check the labels against the guidelines, then export
uv run python check_gold.py
uv run python export_gold.py                # ../data/gold/{validation,test}.jsonl
```

- **Auto-acceptance** runs inside `collect_preannotations.py`, `gpt_batch.py fetch` and `window_rerun.py collect`. It never changes a field that already has a label.
- **Re-running a `gpt_batch.py export`** under a new `--run` name retries only the records without an answer.
- **Opinion or not:** the "Opinion or not" tab confirms whether each record is an opinion. It starts from a guess based on the heading type and shows that type and the document's length. Keys `1` opinion, `2` not opinion, `d` confirms. The document-type filter on "All records" narrows the queue to one heading type.
- **Opinion class:** a record's class is the majority answer of the models that read it (three decision models on 8,000 characters; Opus on 2,000 characters for 434 records). The "No model majority" tab holds the records tied two to two. It lists every model's answer, probability and document kind. "Agree" on a row picks that answer; `1` / `2` pick a value and `d` confirms. Nothing is picked in advance. A person's label goes to `doc_type_labels` and overrides the majority.
- **Gold re-check:** the "Gold to re-check" tab lists gold values questioned after a model run, each with the reason and the model's answer beside the gold value. `d` accepts the value in the field, so an unchanged field keeps the gold value; the model's "Use" button or an edit changes it. `python gold_checks.py load --file LIST.json --answers PREDICTIONS.jsonl --source NAME` (in `annotator/`) fills the tab and changes no label.
- **Review keys:** `d` accept and next, `x` no case name, `s` skip, `j` / `k` next / previous, `e` edit, `1`–`9` take a source's value. In the field, Cmd+Enter accepts and Esc leaves it.

**Store.** `data/annotations.db` (on S3 as `annotations.db`) keeps each kind of value in its own table:

| Table | Holds |
|---|---|
| `records` | The sampled clusters, their split and document type |
| `preannotations` | The Opus value of each record |
| `suggestions` | Other sources' values, one row per record and source |
| `field_labels` | The accepted value of each name, with status `auto`, `reviewed` or `skipped` |
| `doc_type_labels` | Whether a person confirmed the record as `opinion` or `not opinion`. `records.doc_type` keeps the finer type from the heading rules. |
| `opinion_votes` | Each model's opinion-or-not answer, one row per record and source |
| `gold_checks` | Gold values put up for a second look: reason, the model's answer, and when a person re-checked it |
| `review_holds` | Fields put back in the review queue, with the reason |

The store is copied to `data/backups/` each time the app starts.

## 3. Class each record as opinion or not

Commands run from `decision_model/`. The decision-model keys are read from the
environment (`TYPESAFE_API_KEY`, `MAMMOTH_API_KEY`, `DREX_API_KEY`); the Opus
batch needs the AWS session and `conda run -n citator`.

```bash
# Requests: one file per model, at 2,000 and at 8,000 characters
python3 opinion_votes.py requests --model jev-1.14.0
python3 opinion_votes.py requests --model jev-1.14.0 --chars 8000
#   repeat with: --model decision-models/baseten-mammoth-27b-latest
#                --model drex-max-v1.2

# Send them, then load the answers into the label store
uv run --no-project --with "httpx>=0.27" python run_systemone.py run \
    --name jev_opinion_8k --requests ../data/decision_model/requests/jev-1.14.0_opinion_8k.jsonl
#   mammoth: --base-url https://inference.baseten.co --api-key-env MAMMOTH_API_KEY --auth-scheme Api-Key
#   Drex:    --base-url https://console.nace.ai --api-key-env DREX_API_KEY
python3 opinion_votes.py load --run jev_opinion_8k --source "Jev 1.14 (8K)"
#   sources: "Jev 1.14", "mammoth-1", "Drex Max v1.2", and the same with " (8K)"

# Opus on the 2,000-character splits plus 200 agreed records (Bedrock batch)
conda run -n citator uv run --no-project --with boto3 python opus_batch.py select
conda run -n citator uv run --no-project --with boto3 python opus_batch.py submit
conda run -n citator uv run --no-project --with boto3 python opus_batch.py fetch
conda run -n citator uv run --no-project --with boto3 python opus_batch.py retry

# Label the ties in the app ("No model majority" tab), then export and score
(cd ../annotator && uv run python export_gold.py)
(cd ../scoring && python3 score_opinion.py)       # ../results/opinion_models.json
```

`opus_batch.py select` picks its records from the 2,000-character answers, so
those must be loaded first.

## Extraction-model trial (stopped after five records)

```bash
cd extraction_model
python3 make_requests.py --design sides          # also: direct, parties
uv run --no-project --with "httpx>=0.27" python run_clairic.py run \
    --name sides_5 --requests ../data/extraction_model/requests/sides_4000.jsonl --limit 5
```

Needs `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` in the environment.
The result is in the readme under "Extraction-model trial".

## 4. Replay the production call

`prod_replay/replay_prod.py` sends the production request and records the raw
reply. Library versions are pinned to CourtListener's lock file.

```bash
cd prod_replay
conda run -n citator uv run python replay_prod.py --limit 100
```

## 5. Score

```bash
cd scoring
python3 -m unittest test_score.py                             # metric tests
python3 score.py --production                                 # names on the clusters
python3 score.py --predictions preds.jsonl --name my-model    # any other model
```

A predictions file has one JSON object per line: `cluster_id`,
`case_name_full`, `case_name`. The summary goes to `results/<name>.json` and
the per-record scores to `data/scores/<name>_records.jsonl`. Run
`./sync_data.sh push` afterwards to store the scores on S3.

## 6. Compare replacement models

Every run uses the validation split. Answers go to
`data/candidates/<name>.jsonl`; `<name>` holds the model, the instructions and
the text length, such as `luna_guidelines_4000`.

```bash
# Low-cost models, one request at a time (Bedrock; aws sso login --profile dev-env)
cd prod_replay
uv run --no-project --with boto3 --with openai python run_candidates.py \
    --model luna --chars 4000 --limit 1000 --workers 8                 # production prompt
uv run --no-project --with boto3 --with openai python run_candidates.py \
    --model luna --chars 4000 --prompt guidelines --limit 1000 --workers 8

# GPT-6.2 Sol with the guideline instructions (OpenAI batch)
cd ../annotator
conda run -n citator uv run python gpt_batch.py export --run sol_validation_4000 --select validation --chars 4000
conda run -n citator uv run python gpt_batch.py submit --run sol_validation_4000
conda run -n citator uv run python gpt_batch.py wait   --run sol_validation_4000
conda run -n citator uv run python gpt_batch.py fetch  --run sol_validation_4000
conda run -n citator uv run python gpt_batch.py retry  --run sol_validation_4000   # unanswered records

# Claude Opus 5 with the same instructions (Bedrock batch)
conda run -n citator uv run --with boto3 python opus_names_batch.py select --chars 4000
#   then: submit, status, fetch, retry

# Score each run, then compare
cd ../scoring
python3 export_sources.py        # gold-building answers -> opus_building_2000, sol_building_2000
python3 score.py --predictions ../data/candidates/luna_guidelines_4000.jsonl \
    --name luna_guidelines_4000 --split validation
python3 compare_models.py --names production luna_4000 luna_guidelines_4000 sol_4000 opus_4000
python3 by_opinion.py --name luna_guidelines_4000 --chars 4000
```

- **Instructions.** `--prompt guidelines`, `gpt_batch.py` and `opus_names_batch.py` all send the same text: the answer rules in `gpt_batch.py` plus `annotation_guidelines.md` as it stands when the requests are built.
- **Scoring runs do not touch the label store.** Their answers go to `data/candidates/` only.
- **After a change to the gold**, run `export_gold.py`, then score every model again; `compare_models.py` reads the per-record scores.
- **`by_opinion.py`** also writes the missed records, with the text the model read, to `data/scores/<name>_misses.jsonl`.

## 7. Tune the instructions

`run_candidates.py --prompt` picks the instructions. Each value writes its own
answer file, `data/candidates/luna_<prompt>_4000.jsonl`.

| `--prompt` | Instructions sent |
|---|---|
| `production` | The production prompt |
| `guidelines` | The answer rules plus `annotation_guidelines.md` |
| `guidelines_v2` | The same plus `prompts/checks_v2.md` (the working prompt) |
| `guidelines_v3` | The same plus `prompts/checks_v3.md` |
| `trim_v5` | The answer rules, `prompts/guidelines_model.md` and `prompts/checks_v2.md` |
| `lean_v4` | `prompts/lean_v4.md` alone |
| `production_v6` | `prompts/production_v6.md` alone: `guidelines_v2` reworded for production, four reply fields |
| `production_v7` | `prompts/production_v7.md` alone: the same with a reply of the two names only |

```bash
cd prod_replay
# three runs of one prompt; --run 2 and 3 add _r2 and _r3 to the file name
for r in 1 2 3; do
  uv run --no-project --with boto3 --with openai python run_candidates.py \
      --model luna --chars 4000 --prompt guidelines_v2 --limit 1000 --workers 8 --run $r
done

cd ../scoring
for n in luna_guidelines_v2_4000 luna_guidelines_v2_4000_r2 luna_guidelines_v2_4000_r3; do
  python3 score.py --predictions ../data/candidates/$n.jsonl --name $n --split validation
done
python3 average_runs.py --label v2 --names luna_guidelines_v2_4000 \
    luna_guidelines_v2_4000_r2 luna_guidelines_v2_4000_r3      # ../results/average_v2.json
```

The model has no fixed temperature, so compare two prompts on the average of
repeated runs. Examples added to a prompt are invented, never copied from a
gold record.

**Test split.** Add `--split test` to the runner; the answers go to
`luna_<prompt>_4000_test.jsonl`. Nothing is tuned on this split.

```bash
cd prod_replay
uv run --no-project --with boto3 --with openai python run_candidates.py \
    --model luna --chars 4000 --prompt guidelines_v2 --split test --limit 1000 --workers 8
cd ../scoring
python3 score.py --predictions ../data/candidates/luna_guidelines_v2_4000_test.jsonl \
    --name luna_guidelines_v2_4000_test --split test
python3 compare_models.py --split test --names production luna_guidelines_v2_4000_test
python3 by_opinion.py --name luna_guidelines_v2_4000_test --split test --chars 4000
```
