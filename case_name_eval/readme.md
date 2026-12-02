# Case-name evaluation set

Evaluation data and metrics for `classify_case_name_by_llm` in CourtListener
([courtlistener#8325](https://github.com/freelawproject/courtlistener/issues/8325)).
Gold set built 2026-11-20 to 2026-11-23. Replacement models compared, 15 gold
records corrected and the instructions tuned on 2026-12-01 and 2026-12-02.

## Terms

- **Record:** one opinion imported from a RECAP document, with its text.
- **Full caption** (`case_name_full`): the case name as the document prints it, with every party.
- **Short name** (`case_name`): the Bluebook-style short form, such as `Crawford v. Patterson`.
- **Production:** the names stored on the opinion cluster today, written by `gpt-4o-mini` with the production prompt.
- **Gold:** the accepted correct name for a record.
- **Model input:** the first 2,000 characters of the document text. This is all the production model reads.
- **Guideline instructions:** `annotation_guidelines.md` given to a model as its instructions, in place of the production prompt.
- **Checks:** a section added after the guideline instructions that lists the model's most common mistakes, each with examples (`prod_replay/prompts/checks_v2.md`).
- **Opinion:** a document in which a judge explains the reasoning for a decision or a recommendation. Every record is classed as opinion or not opinion.

## Bottom line

**The gold set is complete, production scores near zero on short names, and one
low-cost model beats production on both names on the held-out test split.**

- **Test result:** GPT-6 Luna with the production prompt matches 96% of full captions and 92% of short names on the 1,000 test records. Production matches 73% and 7%. See "Test result".

- **Gold set:** 2,000 records with both names, split into 1,000 validation and 1,000 test. It is stored on S3; see "Where the data is".
- **Full caption:** production matches gold on an estimated 91% of imported opinions.
- **Short name:** production matches gold on under 1%, because the model leaves the short name out of its reply.
- **Opinion or not:** each record also carries a document class. 1,754 are opinions and 246 are not; the 246 hold most of the records whose case name is missing or outside the model input.
- **Best replacement so far:** GPT-6 Luna with the guideline instructions, the checks and 4,000 characters of text. On validation it matches 96% of full captions and 92% to 93% of short names, against 74% and 5% for production, at about $0.53 per 1,000 opinions. See "Replacement models" and "Tuning the instructions".
- **Three changes carry the gain:** the guideline instructions (short names 58% → 89%), the checks (89% → 92.5%), and reading 4,000 characters in place of 2,000 (captions that run past 2,000 characters 10% → 70% or more).
- **Shortening the instructions lowers quality.** Two shorter versions both scored lower on short names.
- **Use:** tune and compare replacement models on the validation split. Report final numbers on the test split. Two replacement runs have been made on the test split, with nothing tuned on it.

## Where the data is

The data is in a private S3 bucket, not in the repository. `./sync_data.sh pull`
copies it into `data/`; the paths below are relative to
`s3://flp-ai-private/Golden-DO-NOT-DELETE/case-law/case-name-eval/`.

| Path | Contents |
|---|---|
| `gold/validation.jsonl` | 1,000 gold records for tuning prompts and comparing models |
| `gold/test.jsonl` | 1,000 gold records held out for final results |
| `sample_2k.csv` | The 2,000 sampled records with their text and metadata |
| `annotations.db` | The label store: every source's value and how each name was accepted |
| `preannotate/`, `window_8k/` | Claude Opus inputs and outputs, at 2,000 and 8,000 characters |
| `gpt_batch/` | GPT-6.2 Sol requests and replies |
| `prod_replay/` | `gpt-4o-mini` replies to the production call |
| `scores/` | Per-record scores for each scored model, and the missed records of the best replacement run |
| `candidates/` | Each replacement model's answers on the validation split, one file per model, instructions and text length |
| `opus_batch/` | Claude Opus 5 requests and replies of the scoring runs |
| `gold_checks/` | The gold values put up for a second look on 2026-12-02, with the reasons |
| `decision_model/` | Requests and replies of the opinion-or-not runs |
| `extraction_model/` | Requests and replies of the extraction-model trial |

Each line of a gold file is one record:

| Field | Meaning |
|---|---|
| `cluster_id` | CourtListener opinion cluster |
| `llm_input` | The model input |
| `case_name_full`, `case_name` | The gold names. Both are empty when the document has no case name. |
| `flags` | See "Flags on gold records" below |
| `full_accepted_by`, `short_accepted_by` | `auto` when two sources agreed, `human` when the reviewer saved it |
| `court_id`, `jurisdiction`, `stratum`, `extracted_by_ocr` | For breaking results down |
| `doc_type` | Document type from heading rules. Not checked by hand. |
| `is_opinion` | `true` when the document is an opinion, `false` when it is not; `null` when the models are tied and no person has decided |
| `is_opinion_source` | `model majority`: most of the models gave that answer. Three decision models read the first 8,000 characters of every record; a fourth, larger model read the first 2,000 characters of 434 records. `human`: a person decided, which overrides the models. |
| `model_votes_for_opinion` | Models that answered "opinion" out of the models that read the record, such as `3 of 4` |
| `docket_case_name` | The docket's name, for reference |
| `notes` | Reviewer or acceptance notes |

## What is evaluated

When a RECAP document is imported as an opinion, the new cluster copies its
names from the docket. `classify_case_name_by_llm` then reads the document and
overwrites `case_name_full` and `case_name`.

| Setting | Value |
|---|---|
| Model | `gpt-4o-mini`, called through `instructor` |
| Prompt | `CASE_NAME_EXTRACT_SYSTEM` in `cl/corpus_importer/prompts/system.py` |
| Input | Model input only: no docket name, no metadata |
| Limits | Temperature 0, 300 output tokens |
| Courts | Federal district courts (civil dockets) and bankruptcy courts |

`gpt-4o-mini` is being retired, so replacement models need a labeled set to be
compared on.

## How the records were selected

The sample is 2,000 records drawn from every cluster the task could have
processed. It is stratified, so the cases that break the model are well
represented.

**Pool.** Clusters with source RECAP, created on or after 2025-10-15, with
opinion text. The task took its current form on 2025-10-14.

**Strata.** Each cluster falls in one stratum. The first matching rule wins.

| Stratum | Rule | Pool | Sampled | Why it is there |
|---|---|---:|---:|---|
| `bankruptcy` | Bankruptcy court | 4,095 | 300 | "In re" captions and lawsuits inside a bankruptcy |
| `social_security` | Nature of suit, or "Commissioner of Social Security" in the model input | 10,984 | 300 | Claimants named by first name and initial |
| `in_re_or_consolidated` | Docket name starts "In re", or "consolidated" in the model input | 2,368 | 250 | More than one case in a caption |
| `long_caption` | Production full caption of 250 or more characters | 6,268 | 250 | Long captions hit the output limit |
| `name_unchanged` | Cluster names still equal the docket names | 597 | 250 | The model wrote nothing |
| `general` | Everything else | 150,460 | 650 | The ordinary case |
| **Total** | | **174,772** | **2,000** | |

Pool sizes were counted with a start date of 2025-10-03, twelve days earlier
than the sample's. The `name_unchanged` pool is the most overstated by this.

- **Court spread.** Within a stratum, records are taken one court at a time, so busy courts do not dominate.
- **Reproducible.** The order comes from a hash of the cluster id and a fixed seed.
- **Splits.** Records are ordered by stratum and hash, then assigned alternately. Each split holds exactly half of every stratum.

## What the sample looks like

The sample covers 180 courts and 13 months, and most captions are short and
hold one case.

| Property | Value | What it means |
|---|---|---|
| Courts | 180: 93 district, 87 bankruptcy | Nearly every court in scope appears |
| Records per court | Median 10, largest 77 (S.D.N.Y.) | No court exceeds 4% of the sample |
| Court type | 1,700 district, 300 bankruptcy | Bankruptcy is oversampled; it is 2% of the pool |
| Created | 2025-10-15 to 2026-11-20 | 294 in 2025 Q4; 340, 326, 662 and 378 in the four quarters of 2026 |
| Document length | Median 17,455 characters | The model input is the first 11% of a typical document |
| Shorter than the model input | 37 records | These are read whole |
| Text flagged as OCR | 1,297 of 2,000 | The flag is set on 65% of records, so it does not mark poor scans |

**Document type.** Types come from text rules that look at the headings. They
have not been checked by hand.

| Type | Records |
|---|---:|
| Opinion | 813 |
| Order | 607 |
| Report and recommendation | 266 |
| Other | 110 |
| Judgment | 95 |
| Standing order | 63 |
| Letter to the court | 28 |
| Minutes | 15 |
| Letter from the court | 3 |

**Gold captions.** The gold names show how varied the task is.

| Property of the gold name | Records | What it means |
|---|---:|---|
| No case name in the document | 32 | Standing orders, minutes and some letters. The right answer is empty. |
| One case in the caption | 1,720 | The usual form |
| Two or more cases | 240 | Consolidated cases, counterclaims and bankruptcy lawsuits |
| Full caption starts with "In re" | 353 | Bankruptcy and multi-district matters |
| Full caption has "et al." | 478 | The caption itself abbreviates the parties |
| Full caption over 300 characters | 235 | 37 exceed 1,000 characters; the longest is 3,539 |
| Short name ends in "(In re Debtor)" | 153 | Lawsuits inside a bankruptcy |

Full captions have a median length of 67 characters, and short names 29. The
counts in this section date from 2026-11-23; the corrections of 2026-12-02
changed 15 records and move a count by 3 at most.

**Where the caption sits.** The production model cannot fully see 156 captions.

| Segment | Records | Meaning |
|---|---:|---|
| Answerable | 1,812 | The whole caption is inside the model input |
| Beyond the model input | 156 | The caption starts after 2,000 characters (74) or runs past them (82) |
| No case name | 32 | The document has no case name |

## How the gold names were created

Each gold name is a value on which two independent sources agree, or one a
reviewer saved. Three models and one reviewer took part.

| Source | What it produced | Input it saw |
|---|---|---|
| Claude Opus, run as sub-agents | Both names for all 2,000 records, following `annotation_guidelines.md` | Model input only |
| Production | Names already on the cluster | Model input only |
| Original docket name | The docket's `case_name` | Not from the document |
| GPT-6.2 Sol, batch API | Both names for 1,330 records, following the same guidelines | Model input, or 8,000 characters for the wider read |
| `gpt-4o-mini`, production prompt | Full caption for 183 records | First 8,000 characters |
| Reviewer | Every name the sources did not settle | Full text, all of the above |

**Acceptance rule.** The Opus value is the starting value for every record. It
is accepted without review when a second source gives the same name, ignoring
capitalization, spacing and punctuation.

| Field | How the name was accepted | Records |
|---|---|---:|
| Full caption | Opus matches production | 1,437 |
| Full caption | Opus matches GPT-6.2 Sol | 312 |
| Full caption | Opus matches `gpt-4o-mini` on 8,000 characters | 50 |
| Full caption | Saved by the reviewer | 209 |
| Short name | Opus matches the original docket name | 862 |
| Short name | Opus matches GPT-6.2 Sol | 1,064 |
| Short name | Saved by the reviewer | 78 |

In the first review the reviewer saved the Opus value unchanged on 187 of 201
full captions and 63 of 74 short names. The three auto-accepted rows count the
records as first accepted; 8 of those full captions and 4 of those short names
were later re-read and saved by the reviewer (see "Gold corrections"). The reviewer worked in a local app that shows the document
beside each source's value, with the differing words marked.

**Wider read.** Opus found no caption, or a cut-off one, in the model input of
183 records. All three models then read the first 8,000 characters of those
records.

| Result at 8,000 characters | Records |
|---|---:|
| Caption complete | 148 |
| Caption still cut off | 9 |
| No caption | 26 |

Gold names taken from the wider read carry a flag, so scoring can report them
apart from records the model input can answer.

**Flags on gold records.**

| Flag | Records | Meaning |
|---|---:|---|
| `caption_cut_off` | 82 | The caption runs past the model input |
| `caption_beyond_input` | 74 | The caption starts after the model input |
| `no_caption` | 32 | The document has no case name |
| `ocr_error` | 13 | The text has a scanning error, copied as it is |
| `garbled_text` | 3 | The text cannot be read |

**Rules.** `annotation_guidelines.md` holds the full rules. The ones that shape
the gold most:

- **Full caption:** copy the text exactly, scanning errors included. Keep every party, every case and everything printed about a party.
- **Left out of the full caption:** court name, case numbers, stand-alone role labels such as "Plaintiff", and identification numbers such as inmate numbers.
- **Short name:** Bluebook Rule 10.2.1, with no word abbreviations. A lawsuit inside a bankruptcy is written `Taylor v. Vanderpool (In re Vanderpool)`.
- **Letters:** the case name is the one after "Re:". Every other document type needs a formal caption.

**Checks.** `annotator/check_gold.py` tests every label against these rules and
against the other name of the same record. It runs 24 checks; the two
remaining hits are a word joined across a line break and one caption the
reviewer chose to keep as a single case.

**Gold corrections, 2026-12-02.** The misses of the best replacement model
were read against the documents, and 17 gold values on 16 validation records
were put up for a second look. The reviewer changed 16 of them, on 15 records.

| Correction | Fields | Example: before, then after |
|---|---:|---|
| A scanning error that gold had corrected is restored as printed | 9 | `In re: Ruston Charles Welch; …` → `Tn re: Ruston Charles Welch; …` |
| Short name brought in line with the short-name rules | 5 | `Marroquin v. Warden` → `Marroquin v. Warden, Otero County Processing Center` |
| Full caption brought in line with the caption rules | 2 | A member case printed under "This document relates to" is added; a vessel's identification number is removed |

- **11 of the 16 changed values had been auto-accepted.** Two models had agreed on them and no reviewer had read them.
- **Only validation records were re-read.** The test split has had no such pass.
- **Effect on scores:** under one point for every model. Production's validation full-caption match went from 0.744 to 0.738.

**Cost.** The model runs cost about $30 to $45 at API rates.

| Run | Tokens | Estimated cost | Basis |
|---|---|---|---|
| Claude Opus sub-agents, 48 runs | About 6.2 million | $25 to $40 | $4 input and $20 output per million; the input and output split was not recorded |
| GPT-6.2 Sol, 4 batches | 3.29 million input, 0.15 million output | $2 to $4 | $2 input and $10 output per million, halved for batch. Rates are from third-party pages, not confirmed. |
| `gpt-4o-mini`, 283 calls | Small | Under $0.10 | |

## How predictions are scored

`scoring/score.py` compares a model's names with the gold names, one field at
a time.

| Metric | What counts |
|---|---|
| **Match** | The predicted name equals the gold name, ignoring capitalization, spacing and punctuation. An empty gold name is matched by an empty prediction. |
| **Strict match** | The predicted name equals the gold name character for character, after collapsing spaces. |
| **Word overlap** | The share of words the two names have in common, from 0 to 1. It gives part credit to a name that is nearly right. |
| **Character n-gram similarity** | How close the predicted text is to the gold text, from 0 to 1. Both names are cut into overlapping three-character pieces, and the score is the share of pieces they have in common (F1). It sees the order of the words, and a word that is one letter off loses little. |
| **Returned** | The prediction is not empty. |

Higher is better for all five. Match is the headline metric. Strict match adds
capitalization and punctuation on top of it. The two partial-credit metrics
say how far a wrong name is from the right one:

| Predicted, against gold `Smith v. Jones` | Match | Word overlap | Character n-gram similarity |
|---|---:|---:|---:|
| `Smith v. Jones, Inc.` | 0 | 0.86 | 0.85 |
| `Smith v. Jonse` (one letter off) | 0 | 0.67 | 0.82 |
| `Jones v. Smith` (sides swapped) | 0 | 1.00 | 0.64 |
| *(empty)* | 0 | 0.00 | 0.00 |

## Production against gold

Production gets the full caption right for most ordinary cases and returns
almost no short names.

**Overall, on the stratified sample.** These rates describe the sample, which
oversamples hard cases.

| Metric | Validation, 1,000 records | Test, 1,000 records | What it means |
|---|---:|---:|---|
| Full caption: match | 0.738 | 0.729 | About 3 in 4 sampled captions are right |
| Full caption: strict match | 0.644 | 0.648 | 1 in 10 is right apart from capitalization or punctuation |
| Full caption: word overlap | 0.864 | 0.856 | Wrong captions still share most of their words with gold |
| Full caption: returned | 0.875 | 0.875 | 1 in 8 sampled clusters has no full caption |
| Short name: match | 0.053 | 0.068 | About 1 in 17 short names is right |
| Short name: returned | 0.141 | 0.144 | 6 in 7 clusters have an empty short name |
| Both names match | 0.000 | 0.000 | No record has both names right |

**Estimated for all imported opinions.** Weighting each stratum by its pool
size gives the rate over the whole pool. The figures are approximate, because
the pool sizes use the earlier start date.

| Metric | Validation | Test | What it means |
|---|---:|---:|---|
| Full caption: match | 0.91 | 0.91 | About 9 in 10 imported opinions have the right full caption |
| Full caption: returned | 1.00 | 1.00 | The model writes a full caption almost every time |
| Short name: match | 0.002 | 0.005 | Fewer than 1 in 200 has the right short name |
| Short name: returned | 0.03 | 0.03 | About 3 in 100 clusters have any short name |

**By segment.** Production cannot answer what it cannot see.

| Segment | Validation records | Full caption match, validation | Test records | Full caption match, test | What it means |
|---|---:|---:|---:|---:|---|
| Answerable | 915 | 0.781 | 897 | 0.795 | The fair test of the model |
| Beyond the model input | 67 | 0.090 | 89 | 0.045 | A wider input, not a better model, fixes these |
| No case name | 18 | 0.944 | 14 | 0.857 | Production is right when it leaves the name empty |

**By stratum.**

| Stratum | Records per split | Full caption match, validation | Full caption match, test | Short name returned, validation | What it means |
|---|---:|---:|---:|---:|---|
| `general` | 325 | 0.923 | 0.929 | 0.028 | Strong on ordinary cases |
| `social_security` | 150 | 0.980 | 0.960 | 0.007 | Strong; these captions are short and regular |
| `in_re_or_consolidated` | 125 | 0.880 | 0.848 | 0.024 | Some captions lose a case |
| `long_caption` | 125 | 0.704 | 0.664 | 0.024 | Long party lists are cut or reworded |
| `bankruptcy` | 150 | 0.507 | 0.547 | 0.000 | Plain "In re" captions are right; lawsuits inside a bankruptcy are mostly wrong |
| `name_unchanged` | 125 | 0.136 | 0.096 | 1.000 | The model wrote nothing; the short name is the docket's |

**Why the short name is empty.** The model's reply leaves the short name out,
and the task saves an empty string in its place. A replay of the production
call on 100 validation records returned a short name once.

- **Cause:** both names are optional in the response schema, so a reply with only a full caption passes validation.
- **Effect on readers:** pages fall back to the full caption, so the gap is not visible on the site.
- **Short names that are present** come from the `name_unchanged` stratum, where the cluster still holds the docket name.

**Where the full caption goes wrong.** Of 915 answerable validation records,
200 do not match gold.

| Cause | Records | Example: production, then gold |
|---|---:|---|
| No full caption written | 72 | *(empty)* → `Phelps Mineral Holdings, LLC v. Continental Resources, Inc.` |
| Small wording difference, including a corrected scanning error | 44 | `… Robert G. Doucette, Jr., TD Bank …` → `… Robert G. Doucette, Jr, and TD Bank …` |
| Fewer cases than the caption prints | 34 | `National Loan Acquisitions Company v. Jerome W.H. Niswonger …` → `In re: Jerome W.H. Niswonger …; National Loan Acquisitions Company v. …` |
| Bankruptcy and lawsuit merged | 31 | `In re: Karen Lee Bishop v. Gary Bishop …` → `In re: Karen Lee Bishop; Gary Bishop … v. Karen Lee Bishop` |
| Parties or wording left out | 11 | `Farnam Street Financial, Inc. v. …` → `Farnam Street Financial, Inc., a Minnesota corporation v. …` |
| Extra wording | 8 | `Abdullah Dilsoz v. Respondent` → `Abdullah Dilsoz v.` |

The 72 empty captions are sampled on purpose through `name_unchanged`. They are
about 0.3% of the pool.

## Document type: opinion or not

Every gold record also says whether the document is an opinion. The class
comes from a vote of four models, and a person decided the ties.

**Definition.** An opinion is a document in which a judge explains the
reasoning for a decision or a recommendation. A "Memorandum and Order" and a
report and recommendation are opinions. A document that only announces a
result or directs a step is not: a short order, a judgment that only enters
the result, a standing order, court minutes, a letter. The heading does not
decide it; a document headed only "Order" is an opinion when it gives
background and analysis. The full wording is in `decision_model/opinion_v1.json`.

### How the class was compiled

1. **First pass, 2,000 characters.** Three decision models (Jev 1.14, mammoth-1, Drex Max v1.2) answered "opinion" or "not opinion" for all 2,000 records from the model input. They agreed on 1,766 records and split on 234.
2. **A larger model on the hard records.** Claude Opus 5 answered the same question, from the same 2,000 characters, for 434 records: the 234 splits and 200 records sampled from the 1,766 agreements.
3. **Second pass, 8,000 characters.** The three decision models answered again from the first 8,000 characters. A long caption can fill the first 2,000 characters, so the shorter read often shows no reasoning at all. With the longer read the three agree on 1,946 records and split on 54.
4. **Majority vote.** The voters are the three 8,000-character answers, plus the Opus answer on the 434 records it read. The majority is the class.
5. **A person decides the rest.** Ten records tied two to two, and a reviewer labeled each one. A reviewer's label overrides the vote wherever one exists.

| How the class was set | Records | Meaning |
|---|---|---|
| Model majority | 1,973 | Most models gave this answer; no person read the record for this purpose |
| Reviewer, tie | 10 | The models tied two to two |
| Reviewer, other | 17 | Labeled during review; 4 of these go against the model majority |

| Class | Validation | Test | All |
|---|---|---|---|
| Opinion | 885 | 869 | 1,754 |
| Not opinion | 115 | 131 | 246 |

About one record in eight (12%) is not an opinion. The sample over-represents
some kinds of record, so this is not the share among all imported opinions.

### Document type and the case name

The class predicts whether the case name is easy to find. Nearly every
opinion has its full caption inside the model input; only about half of the
other documents do.

| Class | Records | Full caption inside 2,000 characters | Cut off at 2,000 | Starts after 2,000 | No case name |
|---|---|---|---|---|---|
| Opinion | 1,754 | 1,675 (95%) | 69 | 6 | 4 |
| Not opinion | 246 | 137 (56%) | 13 | 68 | 28 |

- **Opinions fail in one way:** a long caption runs past 2,000 characters (69 records).
- **Other documents fail in two ways:** the name starts later, as in a letter that opens with a letterhead (68 records), or there is no name at all, as in a standing order for all cases (28 records).

### Models against the gold class

`scoring/score_opinion.py` scores each source's answers against the gold
class. The class "not opinion" is the rare one, so it carries the detail:
**precision** is the share of a source's "not opinion" answers that are right,
and **recall** is the share of the real non-opinions it finds. Higher is
better for every column.

Test split, 1,000 records (131 not opinion):

| Source | Text read | Accuracy | Not opinion: precision | Not opinion: recall | Opinions found |
|---|---|---|---|---|---|
| Drex Max v1.2 | 8,000 | 0.995 | 1.000 | 0.962 | 1.000 |
| Jev 1.14 | 8,000 | 0.990 | 0.992 | 0.931 | 0.999 |
| mammoth-1 | 8,000 | 0.988 | 0.922 | 0.992 | 0.987 |
| Drex Max v1.2 | 2,000 | 0.929 | 0.665 | 0.924 | 0.930 |
| mammoth-1 | 2,000 | 0.895 | 0.557 | 0.977 | 0.883 |
| Jev 1.14 | 2,000 | 0.863 | 0.488 | 0.916 | 0.855 |
| Heading rules | whole text | 0.639 | 0.246 | 0.847 | 0.608 |

Validation scores are within 0.02 of these for the 8,000-character rows, except
Jev's recall of non-opinions (0.843). All rows are in `results/opinion_models.json`.

- **Reading more text matters more than the choice of model.** At 2,000 characters the best model is right on 93 of 100 records; at 8,000 all three are right on 99 of 100.
- **The 2,000-character errors run one way.** Every model finds over 90% of the non-opinions but also sends 7% to 15% of real opinions there. Example: a caption with thirty parties fills the input, so the document looks like it has no reasoning.
- **The heading rules are not usable.** They are right on 64 of 100 records, because many opinions carry the heading "Order".
- **The 8,000-character rows are not independent.** Those three answers are the votes that set the class, so each model is scored against a label it helped form. The rows show how often each model sides with the majority, not accuracy against a separate reference.
- **Claude Opus 5 is not in the table.** It read 434 records chosen to be hard, so its score (0.917 accuracy on those records, from 2,000 characters) cannot be compared with the rows above. On the same 434 records and the same text, the decision models score 0.908 (Drex Max), 0.714 (mammoth-1) and 0.532 (Jev).

Cost of all runs: under $1.50 for the three decision models across both
passes (about 12 million input tokens), plus one Opus batch of 745,000 input
and 92,000 output tokens.

## Replacement models

**GPT-6 Luna with the guideline instructions and 4,000 characters of text is
the best low-cost replacement found so far.** It beats production on both
names at about the same cost, and the checks described under "Tuning the
instructions" raise it further. Two larger models set the ceiling at 14 to 52
times the cost.

All runs use the validation split, 1,000 records, scored against the gold as
corrected on 2026-12-02.

**Set-up.**

| Choice | Options compared |
|---|---|
| Model | GPT-6 Luna and Claude Haiku 5.5 (low cost); GPT-6.2 Sol and Claude Opus 5 (reference) |
| Instructions | The production prompt, or the guideline instructions |
| Text read | The first 2,000 or 4,000 characters |
| Reply format | Both names are required. Production's format leaves them optional, which is how the short name goes missing. |

Luna and Haiku were called one request at a time, as production calls its
model. Sol and Opus ran as batch jobs.

### Scores

| Model | Instructions | Text read | Full caption match | Short name match | Cost per 1,000 opinions |
|---|---|---:|---:|---:|---:|
| Production (`gpt-4o-mini`) | Production prompt | 2,000 | 0.738 | 0.053 | about $0.37 |
| GPT-6 Luna | Production prompt | 2,000 | 0.851 | 0.566 | $0.32 |
| GPT-6 Luna | Production prompt | 4,000 | 0.868 | 0.577 | $0.37 |
| GPT-6 Luna | Guidelines | 4,000 | 0.938 | 0.889 | $0.42 |
| **GPT-6 Luna** | **Guidelines + checks** | **4,000** | **0.958** | **0.925** | **$0.53** |
| Claude Haiku 5.5 | Production prompt | 2,000 | 0.605 | 0.608 | $0.44 |
| Claude Haiku 5.5 | Production prompt | 4,000 | 0.583 | 0.597 | $0.51 |
| GPT-6.2 Sol | Guidelines | 2,000 | 0.902 | 0.945 | $6.37 |
| GPT-6.2 Sol | Guidelines | 4,000 | 0.948 | 0.978 | $7.38 |
| Claude Opus 5 | Guidelines | 2,000 | 0.932 | 0.929 | $24.55 |
| Claude Opus 5 | Guidelines | 4,000 | 0.976 | 0.961 | $27.81 |

Match is the share of records whose name equals gold, ignoring capitalization,
spacing and punctuation; higher is better. Cost is the list price for
one-at-a-time calls, applied to the tokens each run used; batch calls cost
half. The production cost is an estimate, since its token counts were not
recorded. The "Guidelines + checks" row is the average of three runs; every
other row is one run. All rows are in `results/comparison_validation.json`.

- **Luna beats production with no change but the model and the reply format.** Full captions go from 74 to 85 right in 100, and short names from 5 to 57.
- **The guideline instructions close most of the short-name gap.** Same model, same text: 58 → 89 short names right in 100. Full captions rise from 87 to 94.
- **Haiku is not a candidate.** It is below production on full captions at both text lengths. It often returns a bankruptcy lawsuit without its "In re" case.
- **Sol and Opus are the ceiling.** Sol gets 95 and 98 right in 100, Opus 98 and 96. Both score somewhat high, because the gold names grew out of their earlier answers.
- **Speed:** Luna's median reply takes 1.5 seconds (19 in 20 within 5.3 seconds). Haiku's takes 0.6 seconds.

### What 4,000 characters adds

On the 67 validation records whose caption starts or ends after 2,000
characters, full-caption match rises from about 0.10 to 0.70 or more.

| Model | Instructions | At 2,000 | At 4,000 |
|---|---|---:|---:|
| GPT-6 Luna | Production prompt | 0.104 | 0.701 |
| GPT-6 Luna | Guidelines | not run | 0.806 |
| GPT-6.2 Sol | Guidelines | 0.090 | 0.806 |
| Claude Opus 5 | Guidelines | 0.119 | 0.866 |
| Claude Haiku 5.5 | Production prompt | 0.045 | 0.119 |

The longer text adds about 15% to the cost of a call. On records whose caption
fits in 2,000 characters, scores stay within one point for Sol and Opus; Luna
with the production prompt drops from 0.907 to 0.882 on full captions.

### Opinions and other documents

Luna with the guideline instructions, before the checks, by document class
(with the checks: see "Tuning the instructions"):

| Class | Records | Full caption match | Short name match | Both names right |
|---|---:|---:|---:|---:|
| Opinion | 885 | 0.939 | 0.880 | 0.833 |
| Not opinion | 115 | 0.930 | 0.957 | 0.887 |

Full captions are equally good on both classes. Short names are weaker on
opinions, where the Social Security and bankruptcy cases sit. The non-opinion
row rests on 115 records, so one record moves a score by almost a point.
`scoring/by_opinion.py` writes this table.

### Where Luna with the guideline instructions goes wrong

A larger model sorted the 174 missed records of that run into patterns, before the
gold corrections. It read about 50 of them against the document text and
judged the rest from the names alone; the counts below are its own and were
not re-checked by a person. After the corrections, 161 records are missed.

| Field | Pattern | Records | Example: gold, then Luna |
|---|---|---:|---|
| Short name | Dropped `Inc.`, `LLC`, `Ltd.` or `L.P.` from a name with no other business word | 36 | `Adaptive Avenue Associates, Inc. v. eBay Inc.` → `Adaptive Avenue Associates v. eBay` |
| Short name | A first name and initial cut to the initial | 24 | `Ricky W. v. Commissioner of the Social Security Administration` → `W. v. Commissioner of the Social Security Administration` |
| Short name | Lawsuit inside a bankruptcy written in the wrong form | 12 | `Owens v. Lowe (In re Lowe)` → `In re Lowe` |
| Full caption | Dropped a party description | 14 | `individually and on behalf of all others similarly situated` left out |
| Full caption | Dropped a printed `et al.` or a listed party | 13 | `Daniel McCabe, et al. v. Ford Motor Company` → `Daniel McCabe v. Ford Motor Company` |
| Full caption | Caption runs past 4,000 characters | 8 | A caption with about 90 defendants |
| Full caption | Names added from outside the caption | 7 | The case list attached to a transfer order read as part of the caption |

- **How serious:** the larger model judged 57 of the 174 misses as substantively wrong, 79 as a style slip that leaves the case identifiable, and 38 as acceptable. The acceptable ones led to the gold corrections.
- **Most patterns break a rule the guidelines already state.** The model read the rule and did not apply it, which points to examples in the instructions as the next step.
- **Non-opinions miss in a different way.** Six of their 8 full-caption misses come from not finding where the caption ends.

### What has not been done

- **Two runs were made on the test split,** both GPT-6 Luna: the production prompt, and before it version 2 of the instructions; see "Test result". The other models and prompts were run on validation only.
- **Luna with the guideline instructions was run at 4,000 characters only.**
- **One sample was run on a third low-cost model** (Ministral 3 14B), which is too few to score.
- **Prices come from third-party pages**, and the Opus price is the one listed for the next Opus version.

## Tuning the instructions

**Adding a short list of checks to the guideline instructions is the best
prompt found. Shortening the instructions lowers quality.** All runs are GPT-6
Luna on the validation split with 4,000 characters of text.

### The checks

The error patterns of the first guidelines run became four checks, placed
after the guidelines under "Check before you answer". Each check restates one
rule and adds a table of right and wrong answers. The guideline text is
unchanged.

| Check | What it says | Misses before | Misses after |
|---|---|---:|---:|
| Business endings | Drop `Inc.` or `LLC` only after one of eight listed words (`Co.`, `Company`, `Companies`, `Corp.`, `Corporation`, `Bank`, `Ass'n`, `Association`) | 34 | 5 |
| First name and initial | Keep the whole name as printed: `Marta L.`, never `L.` | 23 | 0 |
| Lawsuit inside a bankruptcy | Always one lawsuit plus the debtor in parentheses | 12 | 9 |
| Full caption | Keep `et al.`, every party and every description | 13 | 0 |

"Before" is the guidelines run and "after" is the first run with the checks.
The before count for the full caption is the larger model's.

- **The business-ending rule was unclear, not ignored.** The guidelines say "a business word such as `Co.`, `Corp.`, `Bank`". Luna counted `Services`, `Holdings` and `Group` as business words too. The validation gold drops the ending only after the eight listed words, so the check gives that closed list.
- **Every example in the checks is invented.** None is copied from a gold record, so the model cannot score by repeating an example.
- **The checks come from validation misses only.**

### Versions compared

| Version | What changed | Prompt tokens | Runs | Full caption match | Short name match | Both names right | Cost per 1,000 opinions |
|---|---|---:|---:|---:|---:|---:|---:|
| Guidelines | Starting point | 2,330 | 1 | 0.938 | 0.889 | 0.839 | $0.42 |
| **Guidelines + checks (version 2)** | **Four checks added** | **3,462** | **3** | **0.958** | **0.925** | **0.893** | **$0.53** |
| Version 3 | A fifth check on what the short name drops; more examples | 4,130 | 1 | 0.955 | 0.933 | 0.898 | $0.59 |
| Trimmed | Version 2 without the notes for annotators (flags, ruling dates, the 8,000-character steps) | 3,073 | 3 | 0.959 | 0.909 | 0.881 | $0.49 |
| Lean | Rules and checks merged into one text, each rule stated once | 1,723 | 1 | 0.943 | 0.789 | 0.747 | $0.33 |
| Production wording | Version 2 with every sentence written for annotators rewritten for production use; same four reply fields | 3,346 | 1 | 0.962 | 0.905 | 0.878 | $0.51 |
| **Production wording, two names** | **The same, with a reply of the two names only** | **3,272** | **1** | **0.968** | **0.916** | **0.892** | **$0.50** |

Scores with three runs are averages. Prompt tokens exclude the document, which
adds about 1,000.

- **Version 2 is the working prompt.** It adds 2 points on full captions and 3.6 on short names over the guidelines alone, for 11 cents per 1,000 opinions.
- **Version 3 shows no real gain.** Its short-name score is inside the range of version 2's three runs (0.918 to 0.931).
- **The trimmed version loses 1.6 points on short names.** Its best run (0.915) is below version 2's worst (0.918), so the loss is not chance. Only notes for annotators were removed, and which line matters is not known.
- **The lean version loses 14 points on short names.** With the business-ending rule reduced to one table row, the dropped endings came back (69 records). A rule with its own heading and several contrasting examples is followed; the same rule as one line is not.

### Wording for production

Version 2 was written for building the gold set: it speaks of an evaluation
set, of flags to tick and of rulings by date, and its reply carries two fields
the names do not need (`caption_in_input` and `notes`). The production wording
(`prod_replay/prompts/production_v7.md`) rewrites each of those sentences in
place and removes none, and its reply holds the two names only.

| Version 2 | Production wording |
|---|---|
| "You label court-document captions for an evaluation set. A person reviews every answer." | "You extract case names from court-document captions for a public legal database. The names are published as returned, so every answer must be exact." |
| "(ruling of 2026-11-23)" | "(settled rule)" |
| "record the complete caption from the first 8,000 characters and set the *cut off* flag" | "record the part of the caption that is visible. Do not complete the missing part from memory." |
| "leave both fields empty and set the *no case name in the document* flag" | "leave both fields empty" |

- **The two-name production wording is level with version 2.** Both names are right on 0.892 of records, against 0.893. Its full caption is a point higher and its short name a point lower, and its short-name score (0.916) is just under the range of version 2's three runs (0.918 to 0.931).
- **It is one run.** The comparison is within the run-to-run change described below, so it shows no loss, not a gain.
- **Rewriting kept what trimming lost.** The trimmed version removed the same annotator sentences and lost 1.6 points on short names. Rewriting them in place did not.
- **A document with no case name:** the model returns both names empty on 17 of the 18 such validation records, and never returns an empty name for a document that has one.
- **On the test split** it scores 0.956 and 0.922; see "Test result".

### How much the score moves between identical runs

GPT-6 Luna does not accept a fixed temperature, so the same prompt gives
different answers on some records each time. Version 2, three runs:

| Measure | Full caption | Short name |
|---|---:|---:|
| Scores of the three runs | 0.960, 0.958, 0.956 | 0.926, 0.931, 0.918 |
| Records right in every run | 932 | 876 |
| Records wrong in every run | 22 | 35 |
| Records that change between runs | 46 | 89 |

A difference under about 1.5 points on the short name, or 0.5 on the full
caption, between two single runs is not a finding. `scoring/average_runs.py`
writes this table.

### Version 2 by document class

Average of three runs:

| Class | Records | Full caption match | Short name match |
|---|---:|---:|---:|
| Opinion | 885 | 0.960 | 0.922 |
| Not opinion | 115 | 0.945 | 0.945 |

### What is left

The short names wrong in every run are many small patterns: `ex rel.` dropped
for a suit on behalf of a minor, "In re … Litigation" cut short, a title kept
before a surname, "Estate of" dropped, a place kept after a county. No single
one covers more than about 7 records.

## Test result

**On the held-out test split, GPT-6 Luna with the production prompt gets both
names right on 89 of 100 records. Production gets both right on none.**

The run uses the production prompt (`prod_replay/prompts/production_v7.md`),
the first 4,000 characters, and a reply that holds the two names, both
required. Nothing was tuned on the test split. It is one run: on validation,
repeated runs of one prompt moved by about 0.5 points on the full caption and
1.5 on the short name.

### Luna against production

Test split, 1,000 records. Production is the names stored on the clusters,
from `gpt-4o-mini` reading 2,000 characters.

| Metric | Production | GPT-6 Luna, production prompt | What it means |
|---|---:|---:|---|
| Full caption: match | 0.729 | 0.956 | 96 of 100 captions right, up from 73 |
| Full caption: strict match | 0.648 | 0.865 | 86 of 100 are right to the character |
| Full caption: character n-gram similarity | 0.855 | 0.990 | Luna's captions are almost the gold text on average, wrong ones included |
| Short name: match | 0.068 | 0.922 | 92 of 100 short names right, up from 7 |
| Short name: character n-gram similarity | 0.111 | 0.977 | Production's short names are mostly empty; Luna's wrong ones are near misses |
| Short name: returned | 0.144 | 0.985 | Luna leaves the short name empty on the 14 documents with no case name and on one other |
| Both names match | 0.000 | 0.889 | |

**How wrong the wrong names are.** Among the names that do not match gold,
the similarity shows whether the name is a near miss or a different name.

| Names that do not match | Count | Average similarity | Near miss (0.9 or more) | Far off (under 0.5) |
|---|---:|---:|---:|---:|
| Production, full caption | 271 | 0.46 | 60 | 129 |
| Luna, full caption | 44 | 0.78 | 20 | 6 |
| Production, short name | 932 | 0.05 | 13 | 886 |
| Luna, short name | 78 | 0.70 | 22 | 14 |

Record by record:

| Field | Luna right, production wrong | Production right, Luna wrong | Both wrong |
|---|---:|---:|---:|
| Full caption | 242 | 15 | 29 |
| Short name | 857 | 3 | 75 |

**Weighted to all imported opinions.** Each stratum is weighted by its pool
size, as in "Production against gold":

| Metric | Production | GPT-6 Luna, production prompt |
|---|---:|---:|
| Full caption: match | 0.91 | 0.98 |
| Short name: match | 0.005 | 0.94 |

### By segment, stratum and class

| Segment | Records | Production: full caption | Luna: full caption | Luna: short name | What it means |
|---|---:|---:|---:|---:|---|
| Answerable | 897 | 0.795 | 0.974 | 0.926 | The caption fits in 2,000 characters; the gain is the model and its instructions |
| Beyond the model input | 89 | 0.045 | 0.764 | 0.865 | The gain is the 4,000 characters |
| No case name | 14 | 0.857 | 1.000 | 1.000 | Luna leaves both names empty every time |

| Stratum | Records | Production: full caption | Luna: full caption | Luna: short name |
|---|---:|---:|---:|---:|
| `general` | 325 | 0.929 | 0.988 | 0.938 |
| `social_security` | 150 | 0.960 | 1.000 | 0.953 |
| `in_re_or_consolidated` | 125 | 0.848 | 0.952 | 0.880 |
| `long_caption` | 125 | 0.664 | 0.880 | 0.920 |
| `bankruptcy` | 150 | 0.547 | 0.953 | 0.907 |
| `name_unchanged` | 125 | 0.096 | 0.904 | 0.904 |

| Class | Records | Production: full caption | Luna: full caption | Luna: short name |
|---|---:|---:|---:|---:|
| Opinion | 869 | 0.771 | 0.969 | 0.924 |
| Not opinion | 131 | 0.450 | 0.870 | 0.908 |

- **Luna is ahead in every stratum and both classes.**
- **Bankruptcy gains the most among real model errors.** Of 68 test captions that hold a lawsuit inside a bankruptcy, production has 8 full captions right and Luna has 63.
- **The `name_unchanged` rows show what production never wrote.** Luna fills them at the same rate as the rest.
- **Non-opinions are Luna's weakest group** on the full caption (0.870), as on validation: the caption is harder to find in letters, transfer orders and short orders.

### Test against validation

| Split | Full caption match | Short name match | Both names right |
|---|---:|---:|---:|
| Validation, one run | 0.968 | 0.916 | 0.892 |
| Test, one run | 0.956 | 0.922 | 0.889 |

The two splits agree within the run-to-run change. The test full caption is a
point lower, which fits two differences between the splits:

- **The gold was corrected on validation only.** Fifteen validation records were fixed after a model exposed them; the test gold has had no such pass, so a correct answer can still be scored wrong there.
- **The test split is slightly harder.** It has 89 captions beyond 2,000 characters against 67, and 131 non-opinions against 115.

**An earlier run on the test split.** Before the prompt was reworded for
production, version 2 of the instructions was run once on the test split and
scored 0.943 on the full caption, 0.913 on the short name and 0.876 on both
(`results/luna_guidelines_v2_4000_test.json`). The two runs differ by about a
point, within the run-to-run change. Neither prompt was tuned on the test
split.

### Cost and speed

- **Cost:** $0.50 per 1,000 opinions at list price, from 4,171 input and 162 output tokens per record. Production is estimated at about $0.37.
- **Speed:** the median reply takes 1.2 seconds; 19 in 20 arrive within 4.4 seconds.
- **Errors:** one request in 1,000 ran out of output tokens and returned no answer; it answered on a second try.

Files: `results/luna_production_v7_4000_test.json`, `results/comparison_test.json`
and `results/luna_production_v7_4000_test_by_opinion.json`.

## Extraction-model trial

**An extraction model does not work for this task.** Clairic, a "System One"
extraction model, was tried on opinion records on 2026-12-01 and stopped after
five records.

An extraction model does not write text. It copies pieces of the document into
named fields. The trial sent the first 4,000 characters of an opinion and
asked for the caption in three ways (`extraction_model/fields_v2.json`):

| Design | Fields | Result |
|---|---|---|
| Direct | The full caption and the short name, as two text fields | 1 record. The full caption stopped at "v." and held one side only. The short name was a party name copied from the body, with no "v.". |
| Parties | A list of parties for each side | 1 record. One item per side, each cut at the first line break. About six times the cost of text fields. |
| Sides | One text field per side, plus the "In re" line; a rule joins them | 5 records, below. The best of the three. |

Sides design, five opinion records. "Usable" means the gold full caption can be
rebuilt from the fields by removing caption box characters, fixing
capitalization and joining the sides with "v.".

| Record | What came back | Usable |
|---|---|---|
| Social security case; the plaintiff's surname sits on its own line after an empty line | First side lost the surname ("Ramon Manuel Rodríguez", gold "… Rodríguez Jimenez"). Second side complete. | No |
| Foreclosure with six defendants | First side complete. Second side held the first defendant only. | No |
| Bankruptcy, "In re: Amber Saenz" | The debtor's name came back in all three fields, without "In re". | Only if the rule guesses "In re" |
| Social security case, one party per side | Both sides complete. | Yes |
| Two parties per side, joined by "and" | Both sides complete. | Yes |

Two of five full captions are usable, and a third needs a guess. Production
matches gold on four of the same five records, and on 77% of the 1,754
sampled opinion records.

Why the approach fails:

- **A field is one unbroken piece of text.** A caption is laid out in lines and columns. A name split by an empty line is cut, and a list of defendants spread over several lines returns its first entry.
- **The short name is not in the document.** `Jimenez v. Bisignano` appears nowhere in the text, so it cannot be copied. A rule would have to pick the first party on each side and its surname, which is the hard part of the task.
- **The fields cannot say what kind of caption it is.** For an "In re" caption the same name fills every field.
- **It is not cheaper.** The model makes 9 to 24 passes over the document per request and bills each one: 3,500 to 6,400 input tokens for a document of about 1,000 tokens.

The trial cost about $0.02 (85,000 billed tokens, 9 requests). Five records is
a small sample; the failures are structural, so a larger run was not made.
Requests and replies are in `extraction_model/` on S3.

## Limits

- **The gold favors the sources that built it.** 1,437 full captions were accepted because Opus and production agreed, and no reviewer read them. A shared mistake would be counted as correct.
- **Opus wrote the starting value for every record.** A future Claude model may match the gold's style choices more often than another model family.
- **Pool sizes use the earlier start date.** The weighted estimates move slightly when the strata are recounted from 2025-10-15.
- **Corrections cannot be fully checked.** A model that silently fixed a scanning error leaves a label that differs from the text. The check finds this only when the corrected word appears nowhere in the document.
- **The heading types (`doc_type`) are unverified.** Letters are detected reliably; the opinion and order types are not. Use `is_opinion` for opinion or not.
- **The opinion class is a model vote.** A reviewer read 27 of the 2,000 records for it. A mistake shared by the models would be counted as correct.
- **Gold corrections followed one model's misses.** The 15 corrected records were found by reading the best Luna run's errors, so that run gained most from them (13 records). Errors that no model exposed are still in the gold.
- **The checks were tuned on the validation split.** The validation scores of the tuned prompt are therefore somewhat optimistic; the test split gives the clean number.
- **The test result is one run of one model.** A second run would differ by about a point, and the test gold has not had the correction pass the validation gold had.
- **The error patterns are a model's reading.** A person checked the 17 flagged gold values, not the pattern counts.
- **Third-party models built part of the gold.** A replacement model from the same family as a gold source needs this stated beside its score.

## Conclusion

- **Full captions are close to production quality already.** A replacement model has to beat 0.78 match on answerable records and 0.91 across the pool.
- **A low-cost replacement exists.** GPT-6 Luna with the guideline instructions, the checks and 4,000 characters matches 96% of full captions and 92% to 93% of short names on validation, for about $0.53 per 1,000 opinions. With the production prompt it matches 96% and 92% on the test split, against 73% and 7% for production.
- **The prompt should stay long.** Both attempts to shorten it lowered the short-name score, and the saving on offer was 4 to 20 cents per 1,000 opinions.
- **Compare prompts on repeated runs.** One run of this model is good to about 1.5 points on the short name.
- **Short names are the gap.** Any model that returns a correct short name beats production. The docket name alone matches the gold short name on 42% of sampled validation records.
- **Three fixes are independent of the model:** require the short name in the response schema, raise the 300-token output limit, and widen the input. In the sample, 156 of 2,000 captions sit beyond 2,000 characters.
- **Bankruptcy lawsuits need a prompt rule.** Production matches gold on 7 of 74 validation captions that hold a lawsuit inside a bankruptcy, against 69 of 75 plain "In re" captions.
- **An extraction model is not an option.** A model that only copies text cannot rebuild a caption laid out over several lines or write the short name; see "Extraction-model trial".
- **Dependence on an external model remains.** A retirement, a price change or a silent update forces a new run of this evaluation.

## Files

Code and documentation in this folder. The data paths are listed under "Where the data is".

| Path | Purpose |
|---|---|
| `annotation_guidelines.md` | Rules for the two gold names |
| `docs/reproduce.md` | Commands for every step |
| `sync_data.sh` | Copies `data/` to and from the S3 location |
| `scoring/score.py` | Scores predictions against gold; `test_score.py` tests the metrics |
| `results/production.json` | Production scores by split, segment, stratum and document type |
| `prod_replay/run_candidates.py` | Sends the production prompt, the guideline instructions or a tuned version to a replacement model |
| `prod_replay/prompts/` | `production_v7.md` (the prompt worded for production, with a two-name reply), `production_v6.md` (the same with four reply fields), `checks_v2.md` (the working checks), and `checks_v3.md`, `guidelines_model.md`, `lean_v4.md`, kept as recorded versions |
| `scoring/average_runs.py` | Averages repeated runs of one prompt and counts the records that change; `results/average_*.json` |
| `annotator/gpt_batch.py`, `annotator/opus_names_batch.py` | GPT-6.2 Sol and Claude Opus 5 scoring runs on the validation split |
| `scoring/compare_models.py` | Side-by-side scores and cost per 1,000 opinions; `results/comparison_validation.json` |
| `scoring/by_opinion.py` | One model's scores by document class, and its missed records |
| `scoring/export_sources.py` | Writes the gold-building answers of Opus and Sol as prediction files |
| `annotator/gold_checks.py` | Fills the review app's "Gold to re-check" tab |
| `scoring/score_opinion.py` | Scores opinion-or-not answers against the gold class |
| `results/opinion_models.json` | Opinion-or-not scores of each model, by split |
| `decision_model/` | Opinion-or-not question, decision-model runner and the Opus batch script |
| `extraction_model/` | Extraction-model trial: field designs, request builder and runner |
| `annotator/` | Review app, label store scripts and `check_gold.py` |
| `sampling/` | Replica queries |
| `prod_replay/` | Production call replay |
