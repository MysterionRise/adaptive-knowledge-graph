# 5-Minute Demo Script

A short version of the OpenStax demo, with the local model (the default) or a
hosted one. It shows a pilot prototype, not a production certification
product.

## Before the demo

```bash
make demo-client-prep
make run-api
```

In another terminal:

```bash
cd frontend
npm run dev
```

Then:

```bash
make demo-eval
make demo-client-check
```

The check asks this script's question and quiz topic and checks what the
answers say ([scripted_questions.yaml](scripted_questions.yaml)).

Decide which model answers before `make run-api` (see the
[Model section of the 30-minute script](CLIENT_DEMO_30MIN.md#model)); the
evaluation above runs in local mode either way. The opening below has a line
for each model.

## 0:00–0:45: What it is

Open `http://localhost:3000` and `/demo-status`.

With the local model (`LLM_MODE=local`, the default), say:

> This is a local demo of AI over approved course content: citations,
> graph-aware retrieval, generated quizzes with a mastery estimate and
> measurable quality checks over OpenStax material.

With a hosted model (`LLM_MODE=remote`), do not call the demo local. Say
instead, with the model and the provider that `/demo-status` names:

> This is a demo of AI over approved course content: citations, graph-aware
> retrieval, generated quizzes with a mastery estimate and measurable quality
> checks over OpenStax material. Today the answers come from [model] via
> [provider]: the questions, the quiz topics and the retrieved textbook
> excerpts go to that provider, and the learner profiles stay on this
> machine.

With the local model and a hosted fallback (`LLM_MODE=hybrid`), do not call
the demo local either. Say the hosted line, with its second sentence as:

> Today a local model answers, with [model] via [provider] as the fallback:
> when the local model fails, the questions, the quiz topics and the retrieved
> textbook excerpts go to that provider, and the learner profiles stay on this
> machine.

## 0:45–1:35: Knowledge graph

Open the **Graph** (`/graph`).

Show:

- the US History concept graph
- the details of a selected concept
- prerequisite and related-concept edges

Say:

> The graph drives query expansion and remediation. It is not just a visual.

## 1:35–2:45: KG-RAG chat

Open the **AI Tutor** (`/chat`).

Ask:

```text
What was the Stamp Act and how did it lead to colonial resistance?
```

Show:

- citations
- the graph concepts used for retrieval and the related ones
- the KG expansion toggle

Say:

> The system shows what it retrieved and why, and the evaluation compares the
> KG path with plain retrieval.

## 2:45–3:50: Quiz practice

Open **Assessment** (`/assessment`).

Generate a quiz for `The American Revolution` and show:

- a question and its explanation
- the mastery update
- the direction of the recommendations

Say:

> The quiz prompt asks for a difficulty band taken from a mastery estimate.
> Neither the delivered difficulty nor the estimate is validated, so this is
> not adaptive practice yet. A production pilot would add reviewed question
> banks and calibration on learner responses.

The interface still labels the quiz mode "Adaptive";
[docs/adaptivity/README.md](../adaptivity/README.md) says what has to pass
before the project uses the word.

## 3:50–5:00: Evidence and next steps

Show `/demo-status` and `docs/evals/latest.md`. With a hosted model, say that
the evaluation was run with the local model, not with the one answering today.

Say:

> A sensible next step is a 4–6 week pilot on one approved content slice, with
> success metrics for citation quality, learner usefulness, author review
> effort, refusal behaviour and latency.
