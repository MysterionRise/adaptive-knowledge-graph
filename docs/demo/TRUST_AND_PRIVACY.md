# Trust and Privacy Notes for the Demo

This page supports the demo with the local model (the default) and, under
[Hosted model](#hosted-model), with a hosted one. It is not a legal compliance
certification.
The full data-handling description is in
[docs/COMPLIANCE.md](../COMPLIANCE.md), and the threat model is in
[SECURITY.md](../../SECURITY.md).

## Demo data posture

- The demo uses OpenStax content only.
- Demo learner profiles are synthetic.
- No real student data is needed.
- Local-only LLM mode is the default: with `PRIVACY_LOCAL_ONLY=true` the API
  refuses to start in a remote LLM mode, with a remote or cloud Ollama, or with
  LangSmith tracing on.
- **Pseudonymous learner IDs only** until per-learner identity lands
  ([#73](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/73)).
  The frontend's API key is public, so anyone who can load the frontend can
  read or change any learner profile. Never use names, emails or student
  numbers as learner IDs.
- **A random learner ID per browser.** The interface draws one the first time
  it is used and keeps it in the browser's localStorage, so visitors do not
  see each other's progress
  ([#350](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/350)).
  It is not an account: anyone who knows the ID can read or change that
  learner, and it is sent in request URLs, so it can appear in access logs.
  Clearing the site's data or a private window starts a new learner.
- Remote LLM providers are not part of the default demo. A hosted model
  answers only when you configure one; see [Hosted model](#hosted-model).

## Data flow

With the local model (`LLM_MODE=local`, the default):

```text
Browser
  -> FastAPI
      -> Neo4j for the concept graph and prerequisite traversal
      -> OpenSearch for lexical and vector retrieval
      -> Ollama for local answer and quiz generation
      -> SQLite for synthetic learner mastery
```

## Hosted model

With `LLM_MODE=remote` (which needs `PRIVACY_LOCAL_ONLY=false`), a hosted
provider at `OPENROUTER_BASE_URL` writes the answers and quizzes instead of
Ollama. `LLM_MODE=hybrid` asks Ollama first and the provider when Ollama
fails, and sends graph queries (`/graph/query`) to the provider directly.

```text
Browser
  -> FastAPI
      -> Neo4j for the concept graph and prerequisite traversal
      -> OpenSearch for lexical and vector retrieval
      -> the hosted provider for answer and quiz generation
      -> SQLite for synthetic learner mastery
```

- The provider receives the prompts: each question or quiz topic with the
  retrieved textbook excerpts, the concept names of the recommendations and,
  for graph queries, the question, the graph schema and the query results. A
  quiz prompt carries the requested difficulty band; the learner profiles
  stay in SQLite.
- `/demo-status` names the model and the provider's host, and so does the
  About page outside `APP_ENV=production`. Name both to the audience.
- The provider's own terms, logging and retention apply. Use a hosted model
  only with the audience's approval; real student data needs the contractual
  review below first.
- Do not call the demo local or privacy-preserving while a hosted model
  answers.

## Education privacy caveats

- The project is designed so learner data stays on the machine, but it has no
  compliance certification. Readiness for FERPA, COPPA, GDPR or similar rules
  requires a legal and security review of the specific deployment; see
  [COMPLIANCE.md](../COMPLIANCE.md).
- A production pilot needs role boundaries, tenant isolation, a retention
  policy, a deletion workflow, audit logs and a documented list of
  subprocessors.
- Student data should not be sent to remote model providers without explicit
  approval and a contractual review.

## AI safety controls in the demo

- The prompt instructs the model to use only the retrieved source context.
- Every answer returns its citations.
- The golden evaluation set includes unsupported claims and prompt-injection
  attempts.
- `/demo-status` reports whether the latest evaluation is valid before a
  rehearsal.

## Accessibility target

The target is WCAG 2.2 AA. Treat the current UI as a prototype until keyboard
navigation, contrast, screen-reader behaviour and responsive layouts have been
formally audited.

## Claims that are accurate

- Local demo, with the local model (`LLM_MODE=local`, the default).
- With a hosted model: a demo whose answers come from the model and provider
  that `/demo-status` names.
- OpenStax-based prototype.
- Synthetic learner data.
- Local-first architecture: designed so learner data stays on the machine.
- Evaluation-backed KG-RAG experiment.

## Claims to avoid

- Any regulatory compliance or certification (FERPA, COPPA, GDPR). There is
  no compliance certification.
- Production-ready.
- Certification-grade assessment.
- Psychometrically validated difficulty.
- Hallucination-free answers.
- A local or privacy-preserving demo while a hosted model answers.
