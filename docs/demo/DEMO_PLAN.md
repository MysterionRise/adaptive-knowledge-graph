# Demo Plan: 15-Minute Talk

A talk-style demo that combines the [slides](../../demo-slides/index.html) with
live API calls. For the standard workflow and readiness gate, see
[README.md](README.md).

## Pre-demo checklist

| Service | URL | Status command |
| --- | --- | --- |
| Neo4j | <http://localhost:7474> | `docker compose -f infra/compose/compose.yaml ps neo4j` |
| OpenSearch | <http://localhost:9200> | `curl localhost:9200` |
| Ollama | <http://localhost:11434> | `curl localhost:11434/api/tags` |
| FastAPI | <http://localhost:8000/docs> | `curl localhost:8000/health` |
| Frontend | <http://localhost:3000> | `cd frontend && npm run dev` |

### Quick start

```bash
# 1. Start Neo4j and OpenSearch
make up

# 2. Check that Ollama has llama3.1:8b-instruct-q4_K_M
curl http://localhost:11434/api/tags

# 3. In .env, enable the features the talk shows:
#    RERANKER_ENABLED=true
#    STUDENT_BKT_ENABLED=true
#    RERANKER_DEVICE=cpu
#    (.env.demo.example keeps RERANKER_ENABLED=false; enable the reranker only
#    when its model is already cached and warmed up, otherwise leave it off)

# 4. Start the API (restart it after changing .env)
make run-api

# 5. Reset the API's default learner, the one the curl calls below use.
#    The web interface has its own learner per browser: start it fresh with
#    Reset Profile (Demo) on the Assessment page, or in a private window.
curl -X POST http://localhost:8000/api/v1/student/reset

# 6. Start the frontend
cd frontend && npm run dev
```

### Data available

US History and Economics are seeded, with about 16,600 chunks in total. For the
current concept, module and relationship counts, call
`curl http://localhost:8000/api/v1/graph/stats` (they change whenever the
knowledge-graph pipeline changes).

---

## Demo flow (15 minutes)

### Slides 1–3: Problem, KG-aware RAG, architecture (3 min)

Open `demo-slides/index.html` in a browser and walk through slides 1–3.

Talking points per slide:

- **Slide 1:** why: expensive APIs, generic answers, privacy concerns.
- **Slide 2:** how: regular RAG (5 steps) compared with KG-aware RAG, which
  adds concept extraction, graph traversal and cross-encoder reranking.
- **Slide 3:** architecture, all local: Next.js, FastAPI, Neo4j, OpenSearch
  and Ollama, with two seeded subjects. With a hosted model (`LLM_MODE=remote`
  or `hybrid`), do not present it as all local: name the model and the
  provider that `/demo-status` shows, and say that the questions and the
  retrieved excerpts go to that provider.

### Step 1: Ask a question (3 min)

Switch to the live app at <http://localhost:3000>.

**Recommended question:** "What was the Stamp Act and how did it lead to
colonial resistance?"

> This question works well because the retriever finds relevant chunks and the
> LLM produces a substantive answer with citations. A broad question about the
> causes of the American Revolution does not work today: retrieval misses the
> 1763-1774 passages and the answer is hedged
> ([#340](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/340)).
> Do not ask it live.

`make demo-client-check` asks the recommended question and checks what the
answer says ([scripted_questions.yaml](scripted_questions.yaml)).

What happens behind the scenes:

1. Concept extraction identifies key terms in the question.
2. The recognised concepts join the keyword query; graph traversal finds their
   related concepts in Neo4j for display.
3. OpenSearch retrieves 20 candidate chunks (hybrid kNN + BM25).
4. **The BGE cross-encoder reranks** the 20 candidates and keeps the top 5.
5. Ollama (llama3.1:8b) generates an answer with source citations.

**Response fields to highlight:**

- `retrieved_count: 20` confirms that 20 chunks were fetched for reranking.
- `sources` shows the 5 reranked chunks sent to the LLM.
- `expanded_concepts` lists the graph concepts added to the keyword query, and
  `related_concepts` their neighbours, which are not searched.
- `model` shows the model that produced the answer, running locally.

**API call** (if you show a terminal):

```bash
curl -X POST http://localhost:8000/api/v1/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"What was the Stamp Act and how did it lead to colonial resistance?","subject":"us_history","top_k":5}'
```

The API log shows `Reranked 20 chunks, kept top 5`.

**Economics example:**

```bash
curl -X POST http://localhost:8000/api/v1/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"How does supply and demand determine market prices?","subject":"economics","top_k":5}'
```

### Step 2: Explore the knowledge graph (2 min)

Open the graph page and show:

- concept nodes and the edges between them
- a clicked concept and its connections
- how the graph structure informs the query expansion from step 1

**Graph data API:**

```bash
curl 'http://localhost:8000/api/v1/graph/data?subject=us_history&limit=50'
# Returns the nodes and edges used by the Cytoscape.js view
```

### Step 3: Take a quiz (3 min)

Generate a quiz. The endpoint takes **query parameters**, not a JSON body:

```bash
# Check the target difficulty band (a fresh learner has a 0.30 mastery estimate, so "easy")
curl 'http://localhost:8000/api/v1/student/target-difficulty?concept=The+Civil+War'
# -> {"concept":"The Civil War","mastery_level":0.3,"target_difficulty":"easy","decision":{...}}
#    "decision" holds the record of the band-v1 policy (the action, the mastery it read) with its record_id and decided_at

# Generate a quiz; the prompt asks the LLM for that band
curl -X POST 'http://localhost:8000/api/v1/quiz/generate-adaptive?topic=The+Civil+War&subject=us_history&num_questions=3'
```

- The requested band is "easy" (default mastery estimate 0.30). It is a prompt
  instruction; the delivered difficulty is not checked.
- The quiz returns multiple-choice questions with options, the correct answer
  and an explanation.
- After each answer, the mastery update sets the band requested for the next
  quiz. Neither the delivered difficulty nor the mastery estimate is
  validated, so do not present the quiz as adaptive; see
  [docs/adaptivity/README.md](../adaptivity/README.md).

### Step 4: BKT mastery progression (3 min)

Show Bayesian mastery updates live. The curl calls name no `student_id`, so
they update the API's `default` learner; the web interface keeps a learner per
browser and does not show these answers.

```bash
# Answer 1 (correct): 0.30 -> 0.615, a large Bayesian jump
curl -X POST http://localhost:8000/api/v1/student/mastery \
  -H 'Content-Type: application/json' \
  -d '{"concept":"The Civil War","correct":true}'
# -> {"previous_mastery":0.3,"new_mastery":0.615,"target_difficulty":"medium","total_attempts":1,"bkt_p_known":0.6146,"correct_attempts":1,"mastery_band":"in_progress"}

# Answer 2 (correct): 0.615 -> 0.855
# Answer 3 (correct): 0.855 -> 0.956
# Answer 4 (incorrect): 0.956 -> 0.748, a clear drop
curl -X POST http://localhost:8000/api/v1/student/mastery \
  -H 'Content-Type: application/json' \
  -d '{"concept":"The Civil War","correct":false}'

# Answer 5 (correct): 0.748 -> 0.916, and the band becomes "mastered"
```

**Recorded trace** from a test run (`backend/tests/test_student_calibration.py`
replays it):

```text
Answer 1 (correct): 0.300 → 0.615 | bkt=0.6146 | difficulty=medium | band=in_progress
Answer 2 (correct): 0.615 → 0.855 | bkt=0.8546 | difficulty=hard | band=in_progress
Answer 3 (correct): 0.855 → 0.956 | bkt=0.9558 | difficulty=hard | band=in_progress
Answer 4 (incorrect): 0.956 → 0.748 | bkt=0.7476 | difficulty=hard | band=in_progress
Answer 5 (correct): 0.748 → 0.916 | bkt=0.9160 | difficulty=hard | band=mastered
```

**Talking points:**

- The earlier model was linear (+0.15 / −0.10) and could not model guessing or
  slipping.
- BKT uses four parameters: P(L) starts at 0.3, P(Transit) = 0.02,
  P(Slip) = 0.1 and P(Guess) = 0.25, one over the four options (a blind pick
  is right one time in four).
- The response includes `bkt_p_known`, the Bayesian probability that the
  learner knows the skill, and the answers it rests on (`total_attempts` and
  `correct_attempts`).
- Two correct answers raise the estimate to 0.85, but the concept is not
  "mastered" yet. The server decides the band: "mastered" needs at least 5
  answers, at least 80% of them correct, and an estimate of at least 0.7.
  Answer 5 (4 of 5 correct) gets there.
- One wrong answer drops the estimate from 0.96 to 0.75 because the model
  accounts for slips and guesses.
- BKT is a standard model from the learning-science literature (Corbett and
  Anderson, 1994). The parameters here are fixed. The transit was chosen in a
  simulation so that the estimate of a learner who does not improve does not
  drift upward; none of the parameters is fitted to learner data.
- `STUDENT_BKT_ENABLED=false` switches back to the linear model.

### Slide 5: What's next (1 min)

Return to the slides. BKT and the reranker are marked as shipped. The
remaining roadmap covers more subjects and deeper evaluation.

---

## Warm-up commands (5 minutes before the demo)

```bash
# 1. Reset the curl calls' learner ("default") for a clean state
curl -X POST http://localhost:8000/api/v1/student/reset

# 2. Warm up OpenSearch, Neo4j, the reranker and Ollama with one call.
#    The first call downloads the reranker model and can take a minute or more;
#    later calls take seconds.
curl -X POST http://localhost:8000/api/v1/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"What was the Stamp Act?","subject":"us_history","top_k":5}'

# 3. Reset that learner again after the warm-up
curl -X POST http://localhost:8000/api/v1/student/reset

# 4. Check that everything is healthy
curl http://localhost:8000/health/ready
curl http://localhost:8000/api/v1/graph/stats
```

These resets reach only the API's `default` learner. The web interface sends a
random learner ID per browser
([#350](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/350)):
to start it fresh, use **Reset Profile (Demo)** on the Assessment page or a
private window.

---

## Fallback options

| Issue | Fallback |
| --- | --- |
| Ollama not responding | Restart Ollama and warm it up again. Only if the audience has approved remote calls: set `PRIVACY_LOCAL_ONLY=false`, `LLM_MODE=remote` and `OPENROUTER_API_KEY` in `.env`, then restart the API. From then on, do not present slide 3 as all local: name the model and the provider that `/demo-status` shows |
| Reranker model download slow | Set `RERANKER_ENABLED=false` and demo without it |
| Frontend not starting | Demo entirely through the Swagger UI at `localhost:8000/docs` |
| Neo4j down | KG expansion is skipped automatically; hybrid search still works |
| OpenSearch down | Q&A cannot be shown (core dependency) |

## Key API endpoints

| Endpoint | Method | Parameters | Purpose |
| --- | --- | --- | --- |
| `/api/v1/ask` | POST | JSON: question, subject, top_k | Q&A with KG-aware RAG and the reranker |
| `/api/v1/ask/stream` | POST | JSON: same as `/ask` | Streaming answer (SSE) |
| `/api/v1/student/mastery` | POST | JSON: concept, correct; query: student_id | BKT mastery update |
| `/api/v1/student/profile` | GET | query: student_id | Mastery levels, answer counts and bands |
| `/api/v1/student/target-difficulty` | GET | query: concept, student_id | Difficulty for a concept |
| `/api/v1/student/reset` | POST | query: student_id | Reset the profile for a demo |
| `/api/v1/quiz/generate-adaptive` | POST | query: topic, subject, num_questions, student_id | Quiz generation with a difficulty band requested by prompt |
| `/api/v1/graph/stats` | GET | none | Knowledge-graph statistics |
| `/api/v1/graph/data` | GET | query: subject, limit | Graph visualization data |
| `/api/v1/subjects` | GET | none | Available subjects |

`student_id` defaults to `default`, the learner of the curl calls above; the
web interface sends its per-browser learner ID.
