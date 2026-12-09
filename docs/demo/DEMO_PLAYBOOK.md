# Technical Demo Playbook

Use this for engineering audiences: engineering leads, AI platform teams and
technical founders. For a general audience, use the
[30-minute script](CLIENT_DEMO_30MIN.md).

Goal: show a working KG-RAG learning prototype and the engineering decisions
behind it. It is not production-ready certification infrastructure, and the
walkthrough says so.

## Before the demo

Run before the rehearsal (see [README.md](README.md)):

```bash
make demo-client-prep
make run-api
```

In another terminal:

```bash
cd frontend
npm run dev
```

Then generate live evidence and run the strict gate:

```bash
make demo-eval
make demo-client-check
```

The gate asks the questions and quiz topics below and checks what the answers
say; they are listed, with the rules, in
[scripted_questions.yaml](scripted_questions.yaml). Change a question there
when you change it here.

Open:

- `http://localhost:3000`
- `http://localhost:3000/demo-status`
- `http://localhost:3000/graph`
- `http://localhost:3000/chat`
- `http://localhost:3000/comparison`
- `http://localhost:3000/assessment`
- `http://localhost:8000/docs`

## 30-minute technical flow

### 0–3 min: What it is

With the local model (`LLM_MODE=local`, the default), say:

> This is a local KG-RAG prototype over OpenStax textbooks. The interesting
> parts are graph-aware retrieval, a local-first LLM that can be swapped for a
> hosted one by configuration, streaming UX, generated quizzes with a mastery
> estimate, live readiness checks and clearly stated production boundaries.

With a hosted model (`LLM_MODE=remote`), say instead, with the model and the
provider that `/demo-status` names:

> This is a KG-RAG prototype over OpenStax textbooks. Today the answers come
> from [model] via [provider], which receives the questions and the retrieved
> excerpts; by default the LLM runs locally. The interesting parts are
> graph-aware retrieval, the swappable LLM, streaming UX, generated quizzes
> with a mastery estimate, live readiness checks and clearly stated production
> boundaries.

With the local model and a hosted fallback (`LLM_MODE=hybrid`), say the hosted
line, with its second sentence as "Today a local model answers, with [model]
via [provider] as the fallback, which receives the questions and the retrieved
excerpts when the local model fails."

Show:

- the project [README](../../README.md)
- `/demo-status`
- [ARCHITECTURE.md](../ARCHITECTURE.md)

### 3–8 min: Architecture

Talking points:

- FastAPI coordinates the RAG, graph, quiz and learner-profile workflows.
- Neo4j stores concepts and modules with prerequisite, related-concept and
  coverage relationships.
- OpenSearch provides hybrid BM25 + vector retrieval.
- Ollama is the local inference path; `PRIVACY_LOCAL_ONLY=true` makes the API
  refuse any remote LLM mode. `LLM_MODE=remote` with `PRIVACY_LOCAL_ONLY=false`
  sends the same prompts to an OpenAI-compatible endpoint instead (see the
  [Model section of the 30-minute script](CLIENT_DEMO_30MIN.md#model)); nothing
  else in the pipeline changes.
- SQLite stores synthetic learner mastery.
- `/health/ready` and `/api/v1/demo/status` separate service health from demo
  readiness.

### 8–13 min: Graph

Open the **Graph** (`/graph`).

Actions:

1. Select US History.
2. Show concept and relationship counts.
3. Click a high-importance node.
4. Explain prerequisite and related-concept relationships.

Framing:

> The graph is not decoration. It drives query expansion, learning-path
> explanations and remediation or advancement recommendations.

### 13–18 min: KG-RAG chat

Open the **AI Tutor** (`/chat`).

Ask:

```text
What was the Stamp Act and how did it lead to colonial resistance?
```

(A second question from the same chapter, "Why did colonists protest with the
Boston Tea Party?", also gets a cited answer. The chat answers each question on
its own, without the earlier messages, so every question names its topic. Do not
ask a broad question about the causes of the American Revolution: retrieval
misses the 1763-1774 passages today and the answer is hedged
([#340](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/340)).)

Show:

- streaming tokens
- KG expansion on and off
- the graph concepts used for retrieval and the related ones
- citations and scores

Framing:

> KG-RAG is not claimed to win every query. The point is that retrieval
> behaviour is inspectable and evaluated against plain retrieval.

### 18–23 min: Assessment

Open **Assessment** (`/assessment`).

Actions:

1. Use `The American Revolution` or `The Constitution`.
2. Generate a quiz with **Adaptive Mode** on (the default).
3. Answer one item.
4. Show how mastery and recommendations change.

Say:

> The quiz prompt asks for a difficulty band taken from a mastery estimate.
> BKT with fixed, unfitted parameters updates that estimate from answers
> graded in the browser. Neither the delivered difficulty nor the estimate is
> validated, so this is not adaptive yet. It is not a validated psychometric
> exam or certification engine.

### 23–26 min: Evaluation

Show:

- `docs/evals/latest.md`
- `data/evals/golden_qa.yaml`
- `scripts/evaluate_rag.py`
- `scripts/check_demo_eval.py`

Explain:

- answer term recall (quote the non-echo variant)
- citation hit rate
- expected-source MRR
- unsupported-question refusal rate
- KG versus plain retrieval deltas
- latency
- the limits of heuristic metrics

### 26–30 min: Hardening roadmap

Show the known gaps (see [ROADMAP.md](../../ROADMAP.md)):

- per-learner identity and tenant isolation
- server-side quiz grading
- async graph and search clients
- OpenTelemetry traces
- a reviewed question bank and an assessment attempt ledger
- LMS or LTI integration
- production deployment controls

Close with:

> A pilot should constrain scope to one content slice, approved source
> material, synthetic or consented users, human review and agreed success
> metrics.

## 5-minute variant

Use the [5-minute script](DEMO_5MIN.md).

## Fallbacks

- **Neo4j unavailable:** show the architecture, API docs and evaluation
  harness.
- **OpenSearch unavailable:** show the graph and explain the retrieval
  dependency.
- **Hosted model unavailable:** set `LLM_MODE=local` and
  `PRIVACY_LOCAL_ONLY=true`, restart the API, continue locally and say so.
- **Ollama unavailable (local mode):** show `/demo-status`, the API contracts
  and the docs. Switch to a hosted model only if the audience accepts that
  questions and excerpts leave the machine, and say which model answers.
- **Frontend unavailable:** demo with `/docs` and `curl` requests against
  `/api/v1/ask`, `/api/v1/graph/stats` and `/health/ready`.

## Claims to avoid

- Production-ready.
- Any regulatory compliance or certification (FERPA, COPPA, GDPR). The
  accurate statement is "designed so learner data stays on the machine; no
  compliance certification" (see [COMPLIANCE.md](../COMPLIANCE.md)).
- Certification-grade.
- Adaptive quizzes or practice. The interface still labels the mode
  "Adaptive"; [docs/adaptivity/README.md](../adaptivity/README.md) says what
  has to pass before the project uses the word.
- Full IRT or psychometric validation.
- A teacher authoring workflow (none is implemented).
- Remote LLM calls as privacy-preserving.
