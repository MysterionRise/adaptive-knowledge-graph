# Scripted demo

This folder holds the material for a guided, scripted demo of Adaptive
Knowledge Graph: presenter scripts, a readiness gate, slides, a pilot outline
and a case study. None of it is needed for a normal local setup; for that,
follow the [Quickstart](../../README.md#quickstart).

## Demo scope

- **Content:** OpenStax material only (US History and Economics), unless the
  audience provides sample content together with written permission to use it.
- **Learners:** synthetic profiles only. No real student data.
- **Runtime:** the local stack (Neo4j, OpenSearch, Ollama, FastAPI and Next.js)
  on one machine.
- **Evidence:** live readiness checks plus the golden-set evaluation report.
- **Boundaries:** no LMS or LTI integration, no tenant model, no compliance
  certification and no psychometrically calibrated IRT.

## What the demo shows

| Area | Current state |
| --- | --- |
| Grounded tutoring | KG-aware answers with citations, source snippets, the graph concepts used and related, and streaming |
| Knowledge graph | Neo4j concepts and modules with prerequisite, related-concept and coverage edges |
| Retrieval | OpenSearch hybrid BM25 + vector retrieval with an optional reranker |
| Local-first LLM | Ollama by default; with `PRIVACY_LOCAL_ONLY=true` remote providers cannot be used. A hosted model (`LLM_MODE=remote`, `PRIVACY_LOCAL_ONLY=false`, `OPENROUTER_BASE_URL` pointing at any OpenAI-compatible endpoint) shows on `/demo-status` as the model that answers; the evaluation evidence is still produced in local mode and describes the local model, which `/demo-status` points out |
| Quiz practice | LLM-generated quizzes, synthetic mastery state, a target difficulty band requested by prompt, and recommendations. Neither the delivered difficulty nor the mastery estimate is validated, so the demo scripts do not present it as adaptive; the interface still labels the mode "Adaptive" ([docs/adaptivity/README.md](../adaptivity/README.md)) |
| Demo operations | `/demo-status` page, strict `make demo-client-check`, reset script, Node version pinned in `.node-version` |
| Evaluation | 57 OpenStax golden cases comparing KG-expanded retrieval with plain retrieval |

## Workflow

Install the [prerequisites](../../README.md#1-install-the-prerequisites) and
pull the Ollama model first.

1. Check Ollama and the spaCy model, start the databases and seed the OpenStax
   data. If there is no `.env` yet, this creates one from `.env.demo.example`:

   ```bash
   make demo-client-prep
   ```

2. Start the API:

   ```bash
   make run-api
   ```

3. Start the frontend in another terminal:

   ```bash
   cd frontend
   npm ci
   npm run dev
   ```

4. Generate the live evaluation report, then run the strict readiness gate:

   ```bash
   make demo-eval
   make demo-client-check
   ```

   If the API has an `API_KEY`, the evaluation sends it (from `.env` or the
   environment), because `/api/v1/demo/provenance` requires it. Restart the
   API after a commit: the gate rejects a report whose server commit differs
   from the checkout's.

   The gate also asks the scripted chat questions, every US History chat
   starter and the scripted quiz topics, and checks what the answers say. It
   fails on a refusal or hedge, a missing expected term or section, sources of
   which half or more are "Further Reading" or review questions, and a quiz
   question that misses its topic or refers to "the text". Each failure names
   the question and the rule. The questions and the rules are in
   [scripted_questions.yaml](scripted_questions.yaml); when a script changes a
   question, change it there in the same commit.

   The evaluation runs with the local model (the gate requires its digest). To
   answer with a hosted model during the demo, switch `.env` afterwards (see
   the [Model section of the 30-minute script](CLIENT_DEMO_30MIN.md#model))
   and restart the API; `/demo-status` then names that model, and its Latest
   Evaluation card warns that the evaluated model is a different one. Say so
   when you show the results.

5. Between rehearsals, reset the synthetic learner state:

   ```bash
   make demo-client-reset
   ```

   This resets the API's `default` learner, which the curl calls and the
   demo gate use. The web interface sends a random learner ID per browser
   ([#350](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/350)),
   so a reset from the command line does not reach it: click **Reset Profile
   (Demo)** on the Assessment page, or present from a private window, which
   starts with no progress.

Pages to have open:

- Frontend: <http://localhost:3000>
- Demo readiness: <http://localhost:3000/demo-status>
- API docs (development mode): <http://localhost:8000/docs>
- Backend readiness: <http://localhost:8000/health/ready>

After `make demo-client-check` passes, capture screenshots and a short
walkthrough with the [asset capture checklist](DEMO_ASSET_CAPTURE.md).

## Warm-up checklist (45 minutes before a live demo)

1. `make up`, then start Ollama even when a hosted model answers: `make doctor`
   and the local fallback need it.
2. Set the model in `.env` (local or hosted), `make run-api`, and check that
   `/demo-status` names the expected model. A hosted model gets a small test
   request: a rejected key or an unknown model shows as not ready, with the
   setting to fix.
3. Serve the production frontend build, not the dev server:
   `cd frontend && npm run build && npm run start`.
4. `make demo-client-check`.
5. Open `/`, `/demo-status`, `/graph`, `/chat`, `/assessment` and `/docs`; ask
   one question to warm the caches, then clear it with **New conversation**
   (the chat keeps its conversation for the browser tab, reloads included);
   `make demo-client-reset`, and **Reset Profile (Demo)** on `/assessment` if
   you answered a quiz question in this browser.
6. Have the screenshots and the recording from the asset checklist open as a
   backup, close DevTools, mute notifications, set the browser zoom to 125%.

## Evaluation caveat

`docs/evals/latest.json` and `docs/evals/latest.md` only count as evidence after
a live, seeded run succeeds and `environment_valid` is `true`. The demo gate
deliberately fails when the latest report is missing or invalid, or has zero
successful KG or plain cases.

## Documents in this folder

| Document | Use it for |
| --- | --- |
| [CLIENT_DEMO_30MIN.md](CLIENT_DEMO_30MIN.md) | 30-minute presenter script with fallback paths |
| [DEMO_5MIN.md](DEMO_5MIN.md) | 5-minute version of the same demo |
| [DEMO_PLAYBOOK.md](DEMO_PLAYBOOK.md) | Technical walkthrough for engineering audiences |
| [DEMO_PLAN.md](DEMO_PLAN.md) | 15-minute talk with the [slides](../../demo-slides/index.html) and live API calls |
| [DEMO_ASSET_CAPTURE.md](DEMO_ASSET_CAPTURE.md) | Screenshot and recording checklist |
| [CLIENT_LEAVE_BEHIND.md](CLIENT_LEAVE_BEHIND.md) | One-page project brief |
| [CLIENT_PILOT_PROPOSAL.md](CLIENT_PILOT_PROPOSAL.md) | Outline for a 4–6 week pilot |
| [TRUST_AND_PRIVACY.md](TRUST_AND_PRIVACY.md) | Data posture, privacy caveats and claims to avoid |
| [PORTFOLIO_CASE_STUDY.md](PORTFOLIO_CASE_STUDY.md) | Case study: problem, design decisions, evidence and gaps |
| [scripted_questions.yaml](scripted_questions.yaml) | The questions and quiz topics the scripts use, and what `make demo-client-check` requires of their answers |
