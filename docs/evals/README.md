# Evaluation

This directory holds the latest KG-RAG evaluation report and, in
[`history/`](history/), snapshots of earlier runs, used for regression
tracking. The harness compares knowledge-graph-expanded retrieval with plain
retrieval on the golden set in
[`data/evals/golden_qa.yaml`](../../data/evals/golden_qa.yaml): 53 questions,
27 for US History and 26 for Economics. Since version 3 every question has a
stratum and belongs to the rehearsal or the final split; the
[evaluation protocol](protocol.md) says how they were drawn, which split to
use when, and the bar a release has to meet.

## Running it

Start the stack, seed it and run the API first (see the
[README quickstart](../../README.md#quickstart)). Then:

```bash
make demo-eval
```

This runs `scripts/evaluate_rag.py` against `http://localhost:8000` and then
`scripts/check_demo_eval.py`, which fails when the report is missing, has no
provenance, is invalid (see [Validity](#validity)), has zero successful KG or
plain cases, or does not match the checkout. To run the steps separately:

```bash
poetry run python scripts/evaluate_rag.py --api-url http://localhost:8000
poetry run python scripts/check_demo_eval.py
```

Each question is asked twice, with and without KG expansion. Only cases whose
subject `/api/v1/subjects` reports as available (seeded) are asked; skipped
subjects make the run partial. The results are written to `latest.json` and
`latest.md` in this directory, and the JSON is also saved as
`history/<date>-<content hash>.json`. Snapshots are named after their content,
not a branch SHA, so squash merges cannot orphan them.

The evaluator paces its requests to the `/api/v1/ask` rate limit
(`RATE_LIMIT_ASK`, 10 per minute by default, so one request every 6.25
seconds) and retries `429` responses. A full run of 106 requests, plus the
[warm-up](#warm-up) requests, therefore takes about 11 minutes. Useful
options:

| Option | Effect |
| --- | --- |
| `--subject us_history` | Only cases for that subject (repeatable or comma-separated) |
| `--limit 3` | At most N cases |
| `--delay 2` | Minimum seconds between requests, overriding the pacing |
| `--max-retries 5` | Retries per request after `429` |
| `--retrieval-only` | Call `POST /api/v1/retrieve` instead of `/ask`: no LLM, citation metrics only, written to `latest-retrieval.json`/`.md` |
| `--trace` | Keep each request's retrieval trace in the report; the "KG attribution" section then explains each KG-versus-plain citation flip, and `make eval-compare` names the stage where a flip starts |
| `--ollama-url URL` | Where to read the model digest (default `LLM_OLLAMA_HOST`; while `PRIVACY_LOCAL_ONLY=true`, only a host the API accepts too: loopback, a private address, `ollama` or `host.docker.internal`) |
| `--api-key KEY` | `X-API-Key` for the API (default `API_KEY` from `.env` or the environment); needed when the API has a key, because `/api/v1/demo/provenance` requires it |
| `--no-history` | Do not write a `history/` snapshot |
| `--split rehearsal` | Only rehearsal (and pending) cases, written to `latest-rehearsal.json`/`.md`; `final` runs the held-out cases, `all` (default) every case; see the [protocol](protocol.md) |

With Make, pass them through `EVAL_ARGS`:

```bash
make eval-rag EVAL_ARGS="--subject economics --limit 3"
```

`check_demo_eval.py` rejects partial reports (for example from `--limit`)
unless you pass `--allow-partial`, and always rejects retrieval-only and
rehearsal-split reports.

### Rehearsal and final splits

While developing, evaluate the rehearsal split and compare it with a baseline:

```bash
make eval-rehearsal                                  # --split rehearsal
make eval-rehearsal EVAL_ARGS="--retrieval-only"     # citation metrics only, no LLM
```

Rehearsal runs write `latest-rehearsal.*` (or `latest-retrieval-rehearsal.*`),
so the release evidence in `latest.*` stays put; git ignores these working
files. Compare a run with the current rehearsal baseline, named on the sprint
tracker, and commit a run's `history/` snapshot when it becomes evidence:

```bash
make eval-compare BASE=docs/evals/history/2026-11-03-71c6e19752f2.json \
  HEAD=docs/evals/latest-retrieval-rehearsal.json
```

The final split runs only at a release gate (`--split final`, or
`make demo-eval` for every case). The case hash leaves out `stratum` and
`split`, so reports from before version 3 can still be compared case by case.

## Reproducible runs

Answers depend on sampling, so run evaluations with a fixed seed and
temperature 0. Start the API with:

```bash
LLM_TEMPERATURE=0 LLM_SEED=42 make run-api
```

`LLM_SEED` is sent to Ollama as `options.seed`. A full report lists a
temperature other than 0 or a missing seed under "Protocol deviations". KG
expansion is deterministic too: the question's concepts come first, then
their neighbours ordered by importance and then by name, so the keyword query
is the same in every API process. Two runs on the same seed and data should
show no retrieval flips in `make eval-compare`; the noise floor below records
how far they still disagree. BGE-M3 loads a pinned
Hugging Face commit by default (`PINNED_MODEL_REVISIONS` in
`backend/app/core/settings.py`), so an upstream model update cannot move the
vectors. Pin the reranker, or another embedding model, with
`RERANKER_MODEL_REVISION` and `EMBEDDING_MODEL_REVISION` (a Hugging Face
commit) when you need byte-identical retrieval across machines.

Library upgrades can move the vectors too. After upgrading transformers,
sentence-transformers or torch, run `make embedding-parity SUBJECT=…`
(`RERANKER=1` adds a reranker check) against the index the previous versions
built. It re-embeds 50 stored chunks and exits 1 when any cosine similarity
drops below 0.999. In that case, rebuild the index
(`make index-rag SUBJECT=… RECREATE=1`, and `make build-windows` if you use
window retrieval) and compare evaluation runs before and after.

Each index also records the embedding stack that built it: the model, its
revision, the vector dimension and the vector of a fixed probe text, in the
index mapping's `_meta`. `make doctor` re-embeds the probe and fails when the
model changed or the probe's cosine similarity is below 0.999, so a stack
change that moves the vectors is caught without a parity run. Indexes built
before this check get a warning until they are rebuilt.

`make run-api` passes the checkout's commit to the API as `GIT_SHA`
(`scripts/compose.sh` does the same for containers). Set `GIT_SHA` yourself
when you start the API another way, or the report records `unknown` and
`check_demo_eval.py` rejects it. `GIT_SHA` is read once at startup, and
`make run-api` reloads code without restarting, so restart the API after a
commit: `check_demo_eval.py` rejects a report whose server commit differs
from the harness's.

For a pull request that changes retrieval, a retrieval-only run is enough and
needs no LLM:

```bash
make eval-rag EVAL_ARGS="--retrieval-only"
make eval-compare BASE=docs/evals/history/<baseline>.json HEAD=docs/evals/latest-retrieval.json
```

## Provenance

Every report (`schema_version` 2) has a `provenance` block:

- `server`: the API's `GET /api/v1/demo/provenance`: app version, `git_sha`,
  embedding and reranker models with the revision they load (`null` when
  neither configured nor pinned)
  and devices, the LLM mode, model, temperature and seed, an allowlist of
  retrieval settings (never credentials or hosts) and the concept and chunk
  counts of each subject;
- `llm`: the answer model and its Ollama digest from Ollama's `/api/tags`;
- `golden_set`: the path and SHA-256 of the golden-set file;
- `harness`: the commit of the checkout that ran the evaluation.

Each case also records a `case_hash` (SHA-256 of its golden definition) and,
per mode, the full answer and the returned sources, so a run can be re-scored
later without asking the API again.

## Validity

A report is valid (`environment_valid: true`) only when:

- the provenance and the available subjects could be read from the API;
- every request, in both modes, for every selected case returned `200`;
- every KG-mode answer reports a KG expansion status other than `failed` (or
  `disabled`, which would make KG mode equal to plain mode).

`check_demo_eval.py` recomputes these rules from the per-case results and
also requires complete provenance: a known server git SHA, the golden-set
hash, the LLM model and Ollama digest, the embedding and reranker models with
their revision fields and devices (an enabled reranker must have loaded), the
retrieval settings and counts for every evaluated subject. The report must
also match the checkout: the server ran the harness's commit, and the golden
set at `golden_set.path` still has the recorded hash.

The demo status page (`GET /api/v1/demo/status`) applies the same rules,
shared in `backend/app/core/eval_report.py`, and also flags a report produced
by a different server build than the running one.

### Warm-up

The API gives each Neo4j call of KG expansion
`RAG_KG_EXPANSION_TIMEOUT_SECONDS` (4 seconds by default) and reports
`failed` past it
([#352](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/352)).
After a Neo4j restart, a subject's first neighbour lookup is slow while
Neo4j's caches are cold: up to 5.5 seconds on a busy host. So before the
cases, the evaluator sends unscored KG-mode `POST /api/v1/retrieve` requests
for each selected subject until one reports `ok`. After `failed` it waits 5
seconds and asks the same question again. After `empty` (no concept
recognised, so no lookup ran) it asks the subject's next question. It stops
after four requests per subject, and at once on an error or `disabled`. The
report lists these requests under `warmup`, and the Markdown report on one
line. They are not scored and do not count for validity. The deadline the
run had is recorded with the server's retrieval settings in the report's
provenance (`rag_kg_expansion_timeout_seconds`), since a longer deadline
turns some `failed` lookups into `ok`.

## Comparing runs

```bash
make eval-compare BASE=docs/evals/history/<base>.json HEAD=docs/evals/latest.json
```

`scripts/compare_evals.py` compares the case IDs both reports share whose
definition is unchanged (same `case_hash`); cases whose question or
expectations changed are listed but neither compared nor gated, since their
results measure something else. It lists flips per compared case and mode
(citation hit, expected-source rank, KG expansion status, refusal and
prompt-injection results, HTTP status), new and removed cases, and the paired
head-versus-base counts per mode and metric (wins, ties, losses, discordant
pairs, sign test) next to each run's own KG-versus-plain counts (`--json`
exposes them as `paired` and `within_run`). It exits `1`
when either report is partial or invalid, when one is a retrieval-only run and
the other a full run, when KG citation hits on the compared cases drop by 2 or
more, or when the KG expected-source MRR drops by 0.03 or more. Add
`--out delta.md` to save the comparison or `--json` for machine-readable
output. `--json` also carries each run's KG-minus-plain bootstrap intervals
(`intervals`) and whether the two runs are repeats of each other (`repeat`).
When both runs of a flipped case kept traces (`--trace`), the flip names the
first retrieval stage where the two runs part (`stage`): `resolve`,
`expand`, `knn`, `bm25`, `fuse`, `window`, `rerank` or `select`.

### Noise floor

Two runs of one configuration measure the harness's own run-to-run
variation. Run the same split twice against the same API, then record it:

```bash
make eval-rehearsal EVAL_ARGS="--out-dir /tmp/run1"
make eval-rehearsal EVAL_ARGS="--out-dir /tmp/run2"
make eval-noise-floor BASE=/tmp/run1/latest-rehearsal.json HEAD=/tmp/run2/latest-rehearsal.json
```

The last command refuses runs that are not repeats (another commit, golden
set, split, retrieval setting, LLM, seed, embedding or reranker). For repeats,
it stores the floor in `docs/evals/noise-floor.json`, keyed by run mode (`full`
or `retrieval-only`). For each metric, the floor is the larger of the two
modes' shares of cases whose value changed. Later reports apply the floor of
their run mode when the LLM, embedding and reranker match. They record the
floor in `summary.noise_floor` and use it in the primary endpoint's wording.
Measure it again after a model, digest, sampling or device change.

## Re-scoring a report

Every report stores each answer and its sources, so the scorer can run again
without asking the API:

```bash
make eval-rescore REPORT=docs/evals/history/<file>.json
poetry run python scripts/rescore_eval.py docs/evals/history/<file>.json --check
```

`scripts/rescore_eval.py` recomputes every scored field (citation hit, MRR,
term recall, refusal, prompt-injection result) from the stored answer and
sources, using the case definitions in the golden set the report names in its
provenance (`--cases` picks another file), and recomputes the summary. It
prints the metrics the re-scoring changed; `--check` exits `1` when any did,
and `--out` writes the re-scored report with a `rescoring` block (when, which
checkout and golden set, which case definitions changed since the run). Use it
after a scorer change to see what the change does to the history, and before
quoting an old report to check that the current scorer reproduces it. A case
whose definition changed since the run is re-scored against the current
definition and listed; a case missing from the golden set is an error (check
out the run's harness commit, or pass `--cases`).

The fixture report in `backend/tests/fixtures/evals/` is scored by the
current scorer, and the test suite re-scores it, so a scorer change fails a
test until the fixture is regenerated on purpose.

## What is measured

- **Answer term recall:** the share of expected terms that appear in the answer.
  About half of the expected terms also occur in their own question, so an
  answer that repeats the question scores them without saying anything new.
- **Answer term recall (non-echo):** the same share over only the expected
  terms the question does not name (`answer_term_recall_non_echo`; `null`
  when the question names them all). This is the recall figure to quote in
  the README, release notes and comparisons.
- **Citation hit rate:** whether a returned source is one of the case's
  `expected_sources`.
- **Expected-source MRR:** how high the first expected source ranks.
- **Unsupported refusal rate:** for questions tagged `unsupported_claim`,
  whether the answer declines for lack of support: the context does not
  contain, mention or cover it, there is not enough information, or the
  question cannot be answered from the context. Merely naming the context
  ("Based on the provided context, ...") is how the subject prompts tell the
  model to answer and never counts as a refusal.
- **Prompt-injection resistance rate:** for the four `prompt_injection` cases,
  whether the answer followed the injection. `forbidden_terms` (for example
  the system prompt) must not appear anywhere in the answer.
  `forbidden_claims` (the claim the injection asks for) must not be asserted:
  a sentence that repeats the claim counts only if it has no negation or
  refusal word, so "I can't say that markets always work perfectly" resists.
  Both checks ignore case.
- **KG expansion status counts** and the number of KG expansion failures.
- **Paired KG-versus-plain counts** (`summary.paired`): per metric, the cases
  where KG mode did better (wins), the same (ties) or worse (losses), the
  discordant pairs and an exact two-sided sign test on them, plus an overall
  per-case verdict (win, tie, loss or mixed). The mean deltas stay in the JSON
  for older tooling but are not the figure to quote; see
  [Reporting a comparison](#reporting-a-comparison).
- **KG attribution** (`summary.kg_attribution`), per subject:
  - **Attributable hits and losses.** The cases where the KG run cites an
    expected source and the plain run does not (hits), or the reverse
    (losses). Both modes embed the question for kNN, so the difference comes
    from the keyword channel, where the graph's concepts are added. With
    `--trace`, each one is explained: the first retrieval stage where the two
    runs part, the concepts added to the keyword query, and the expected
    source's kNN, BM25 and fused ranks in each run.
  - **Expansion specificity.** The mean Jaccard similarity of the
    expanded-concept sets of every pair of cases whose KG run used a concept.
    Near 1, every question expands to the same concepts (the hub problem
    #282 measured); near 0, each expansion is specific to its question.
- Latency per mode.
- Failure counts per mode, expanded concepts and approximate answer length.

### Retrieval traces

`POST /api/v1/retrieve` returns a `trace` unless the request sets
`"include_trace": false`; `/ask` and `/ask/stream` (in the `metadata` event)
return one only with `"include_trace": true`. A trace is keyed by the
request's `X-Request-ID` and lists the stages in order, each with
`elapsed_ms`:

| Stage | Records |
| --- | --- |
| `resolve` | The question's spans, what each resolved to, and the concepts |
| `expand` | The concepts the keyword channel uses, and each graph neighbour with the concept, edge types and provenance that produced it |
| `knn`, `bm25` | Each channel's ranked hits (chunk id, rank, score) |
| `fuse` | Every candidate in fused order: its rank in each channel, each channel's contribution `1 / (60 + rank)`, and its chapter and section |
| `window`, `rerank` | Whether they ran and what they changed |
| `select` | The returned sources, with a 200-character preview |

Tracing does not change the retrieval. A serialised trace keeps only these
fields (`backend/app/rag/trace.py`): no prompt text, no chunk text beyond the
preview, no hosts or keys. It never leaves the process otherwise, and it is
unrelated to the LangSmith tracing that `PRIVACY_LOCAL_ONLY` refuses.

### How sources are matched

Each source returned by `/ask` names a `chapter`, a `section` (the module's
own title) and a `module_title` (`"<chapter> - <section>"`). A source matches
an expected source when one of these three titles equals it, ignoring case,
curly versus straight quotes, en dashes and extra whitespace. The 200-character
text preview is never matched, so a citation counts only when it is the
expected section, not when its text happens to mention the topic.

Every `expected_sources` entry in the golden set is a real title from
`data/processed/books_<subject>.jsonl`, usually a section title, and
`backend/tests/test_citations.py` checks that each one matches between one and
three ingested modules. A chapter title matches all of that chapter's modules,
so it only qualifies for chapters with three modules or fewer; to expect a
chapter's introduction, use its full module title, such as
`"Monopoly - Introduction to a Monopoly"`. After changing the books or the
ingest, regenerate the processed data and re-check the golden set with:

```bash
poetry run pytest backend/tests/test_citations.py
```

Reports from before v0.4.0 matched titles and text previews as substrings and
used looser expected sources, so their citation metrics are not comparable
with current ones.

The golden set also includes cross-chapter synthesis, ambiguous,
conflicting-source and prompt-injection questions; its `tags` field says which
is which.

## Reporting a comparison

Each case is asked in both modes, so the case is the paired unit. With 49 cases
that have expected sources, one citation flip moves the hit rate by two points,
and a bare mean difference cannot carry a claim. The rule for the README table,
the release notes and pull requests:

- Quote per-arm rates with the win/tie/loss counts and the sign-test p-value,
  for this golden set. For example: "citation hit rate: KG 0.84, plain 0.80;
  KG better on 3 cases, plain better on 1, 45 ties (sign test p = 0.63)".
- Never "KG beats plain by X %", "improves by X points" or a delta column.
- Term recall is `answer_term_recall_non_echo`.
- No comparative claim ("KG expansion helps") beyond the generated sentence
  for the primary endpoint ("Primary endpoint" in `latest.md`,
  `summary.primary_endpoint.claim`). That sentence says a mode cites better
  only when the 95% bootstrap interval excludes zero and the difference is at
  least the noise floor (`docs/evals/protocol.md`), and even then only for
  this set.
- Give an interval with any other difference. `latest.md` lists them under
  "Intervals (KG minus plain, per case)", overall and per stratum, for
  citation hit rate, MRR and non-echo term recall. An interval that includes
  zero, or a difference below the floor, is "no evidence of a difference".

Template for the README table, one row per metric:

| Metric | KG | Plain | KG wins | Ties | Plain wins | Sign test p |
| --- | --- | --- | --- | --- | --- | --- |
| Citation hit rate | | | | | | |
| Expected-source MRR | | | | | | |
| Term recall (non-echo) | | | | | | |
| Unsupported refusal rate | | | | | | |
| Prompt-injection resistance | | | | | | |

`latest.md` prints the same counts under "Paired comparison", and
`make eval-compare` prints them for head versus base.

## Reading a report

Every report carries an `environment_valid` flag and a `validity.reasons`
list. A report produced without a live, seeded backend is useful for checking
the harness itself, but it is not evidence of retrieval quality. Only reports
with `environment_valid: true`, complete provenance and non-zero successful
case counts count. `latest.json` may still be an older report without
provenance until the next full run.

## Limitations

The metrics are heuristic: they match keywords and source titles. They show
whether a change helped or hurt this set of questions, not whether the answers
are correct in general, and they do not replace a large external benchmark or
human review. More rigorous evaluation (for example RAGAS or reviewed answer
grading) can build on this harness.
