# Adaptive Knowledge Graph Frontend

The Next.js (App Router) interface for Adaptive Knowledge Graph: KG-RAG chat
with citations, graph exploration, a KG-versus-plain comparison, adaptive
assessment over synthetic learner state, and a demo readiness page.

## Prerequisites

- Node.js 24 LTS, pinned in the repository's [`.node-version`](../.node-version)
  (fnm, mise) and [`.nvmrc`](../.nvmrc) (nvm).
  `package.json` accepts Node `^22.13.0 || >=24`, and `npm ci` enforces that
  range (`engine-strict=true` in `.npmrc`), so an unsupported Node version
  fails early.
- npm
- The FastAPI backend running on `http://localhost:8000`. See the
  [README quickstart](../README.md#quickstart).

## Quick start

```bash
npm ci
npm run dev
```

Open <http://localhost:3000>.

## Environment

No environment file is needed for local development. To change the defaults,
copy `.env.example` to `.env.local`:

```env
NEXT_PUBLIC_API_URL=http://localhost:8000

# Optional. Sent as X-API-Key when the backend has API_KEY set.
NEXT_PUBLIC_API_KEY=
```

Next.js compiles every `NEXT_PUBLIC_*` value into the JavaScript bundle, so
anyone who can load the app can read `NEXT_PUBLIC_API_KEY`. It is a convenience
for local and demo setups, not a secret; see [SECURITY.md](../SECURITY.md).
Restart the dev server after changing environment variables.

## Routes

| Route | Purpose |
| --- | --- |
| `/` | Home page with the graph summary |
| `/chat` | KG-aware tutor with citations and the graph concepts behind each answer |
| `/graph` | Cytoscape.js knowledge graph explorer |
| `/comparison` | KG-expanded retrieval versus plain retrieval |
| `/assessment` | Adaptive quiz and mastery workflow |
| `/demo-status` | Readiness of services, seeded data and the latest evaluation |
| `/about` | Project overview, the model that answers, the app version and attribution |

A shared navigation bar (Graph, AI Tutor, Compare, Assessment, Demo Status,
About) appears on every page. Below 768 px the links and the subject picker
open from a **Menu** button. Unknown URLs show a "Page not found" page, and an
unexpected error shows an error page with **Try again**.

## Key UI surfaces

- **Subject picker** lists the configured subjects. Subjects without seeded
  data are marked "Coming soon" and cannot be selected. The choice is saved in
  the browser (`localStorage` key `akg-preferences`) and survives a reload.
- **AI Tutor** (`/chat`) streams answers and shows citations, a retrieval
  summary, the graph concepts used for retrieval, their related concepts (not
  searched) and a KG expansion toggle. Each subject's conversation is kept for
  the browser tab (`sessionStorage` key `akg-chat`, the last 40 messages per
  subject), so it survives navigation, Back and a reload. An answer cut off by
  leaving or reloading the page is marked as interrupted, with **Retry**.
  **New conversation** clears the current subject's conversation. A question
  in the URL (`/chat?question=...`, from the concept links) is asked once and
  then taken out of the URL, so a reload or Back does not ask it again.
- **Graph** colours edges by relationship type (`PREREQ`, `RELATED` and
  `COVERS`) and sizes nodes by importance.
- **Assessment** generates topic-based questions, updates synthetic mastery
  and requests recommendations. Those endpoints need `NEXT_PUBLIC_API_KEY` when
  the backend has an API key.
- **Demo status** calls `GET /api/v1/demo/status` and reports Neo4j,
  OpenSearch, the language model (Ollama or the hosted model), subject data
  and the validity of the latest evaluation.
- **About** calls `GET /api/v1/demo/deployment` and names the model that
  answers and the app version. With `APP_ENV=production` the API says only
  whether the model is local or hosted, and the page says just that.

## Scripts

```bash
npm run dev               # development server
npm run build             # production build
npm run start             # serve the production build
npm run lint              # ESLint (eslint .)
npm run type-check        # TypeScript checks (tsc --noEmit)
npm test                  # Jest unit tests
npm run test:coverage     # Jest with coverage
npm run test:e2e          # Playwright end-to-end tests (Chromium, API stubbed, no backend needed)
npm run test:integration  # Playwright tests against a live, seeded stack
```

`npm run test:e2e` builds and starts the app itself (or reuses a server that is
already running outside CI) on port 3000; set `E2E_PORT` to use another port.

The checks CI runs:

```bash
npm run lint
npm run type-check
npm test -- --ci
npm run build
```

## Project structure

```text
frontend/
├── app/            # routes: page.tsx, chat/, graph/, comparison/, assessment/, demo-status/, about/
├── components/     # KnowledgeGraph, Quiz, LearningPath, SubjectPicker, ...
├── lib/
│   ├── api-client.ts
│   ├── store.ts
│   └── types.ts
├── tests/
│   ├── unit/         # Jest + React Testing Library
│   ├── integration/  # Playwright against live services
│   └── e2e/          # Playwright with a stubbed API
└── types/          # type declarations for Cytoscape plugins
```

## Backend contract

The app needs a running backend. It does not fall back to mock data; unit tests
mock the API client explicitly. Useful endpoints:

- `GET /health/ready`
- `GET /api/v1/demo/status` and `GET /api/v1/demo/deployment`
- `GET /api/v1/subjects`
- `GET /api/v1/graph/stats` and `GET /api/v1/graph/data`
- `POST /api/v1/ask` and `POST /api/v1/ask/stream`
- `POST /api/v1/quiz/generate` and `POST /api/v1/quiz/generate-adaptive`
- `GET /api/v1/student/profile`

## Troubleshooting

- **The app cannot reach the API.** Check `curl http://localhost:8000/health`,
  then `NEXT_PUBLIC_API_URL` in `.env.local`, and restart the dev server.
- **Student or recommendation calls return 401.** The backend has `API_KEY`
  set; put the same value in `NEXT_PUBLIC_API_KEY`.
- **The graph is empty.** The data is not seeded. Run `make seed` in the
  repository root.
- **`npm ci` fails with an engine error.** Switch to the Node version in
  `.node-version`: `fnm use --install-if-missing`, or `nvm install` (it reads
  `.nvmrc`), from the repository root.
