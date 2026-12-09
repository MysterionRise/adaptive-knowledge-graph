# Roadmap

Adaptive Knowledge Graph is a proof of concept and pilot prototype. From
October 2026 the work follows a domain-at-a-time knowledge method: each body
of knowledge (a "domain"; a `subject` in the configuration) goes through one
cycle of define, map, implement and validate, and evidence, correctness and
operational basics stay ahead of broad new features. Work is tracked in
[GitHub issues](https://github.com/MysterionRise/adaptive-knowledge-graph/issues)
with the
[`program`](https://github.com/MysterionRise/adaptive-knowledge-graph/issues?q=is%3Aissue+is%3Aopen+label%3Aprogram)
label and one tracker issue per milestone; issues labelled
[help wanted](https://github.com/MysterionRise/adaptive-knowledge-graph/issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22)
are good places to contribute.

## The method in one paragraph

Answers fail on two information problems: *distribution* (facts spread across
systems and documents) and *meaning* (the same thing under different names,
and the same name for different things). Each domain cycle (1) defines the
taxonomy: golden questions and a reviewed domain dictionary with synonyms;
(2) maps the ontology: a source inventory and relationships grounded in the
sources; (3) implements: the knowledge structure on the real sources, a
conversational layer whose answers trace to their source, and governance with
a person in the loop; (4) validates on unseen questions against an accuracy
bar set before building, then folds the domain in and picks the next one.
`docs/method/` (from v0.6.0) describes the cycle, the vocabulary and the pilot
playbook.

## Done

- The golden evaluation set covers 57 questions across US History and
  Economics, including unsupported-claim and prompt-injection cases.
- The adversarial (tribunal) tests run as their own suite (`-m tribunal`,
  `make test-tribunal`) and CI job, separate from the regular tests.
- Documentation claims about IRT, teacher editing, a mock-data fallback and
  production readiness were removed or corrected.
- The workstreams of the v0.3.0 quality sprint
  ([#105](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/105))
  merged: patched dependencies with both lockfiles scanned in CI, production mode and
  enforced `PRIVACY_LOCAL_ONLY`, read-only graph queries, correct API
  contracts, a one-command local stack, the frontend platform upgrade, a 75%
  backend coverage floor, evaluation provenance and `make eval-compare`,
  transformers 5 and langchain 1.x.
- **v0.3.0, the first tagged release (October 2026,
  [#104](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/104)):**
  a scorer that counts refusals correctly
  ([#202](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/202)),
  per-arm rates with win/tie/loss counts instead of a bare delta
  ([#203](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/203)),
  the stale committed graph files retired
  ([#204](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/204)),
  CPU-only torch in CI
  ([#205](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/205)),
  the first valid evaluation run on golden set v2 reported in the README,
  containers that report their version, and the tribunal, E2E, link-check and
  shellcheck jobs promoted to required checks.
- **v0.4.0, evidence and graph quality (December 2026,
  [#164](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/164)):**
  golden set v3 with strata, a rehearsal/final split and a frozen protocol
  ([#206](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/206));
  bootstrap intervals, a generated sentence for the primary endpoint and a
  noise-floor rule
  ([#209](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/209));
  KG expansion that feeds the keyword channel only, with graph neighbours
  shown as related concepts
  ([#282](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/282));
  concept names and aliases resolved at query time, without generic-word
  matches
  ([#212](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/212)),
  and builder fixes
  ([#213](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/213)),
  closing
  [#158](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/158);
  RELATED edges by association strength
  ([#291](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/291));
  a retrieval trace per request and KG attribution in evaluation reports
  ([#216](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/216));
  the two-label wording for learner-state behaviour and the counterfactual
  and BKT property tests
  ([#210](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/210));
  tests that back the dev-only advisory allowlist
  ([#254](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/254)),
  and the `braces` entry removed after its advisory was withdrawn
  ([#166](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/166));
  `make release-check` with a tag-time gate in the Release workflow
  ([#253](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/253));
  a policy interface with decision records, with the difficulty rule as the
  policy `band-v1`
  ([#306](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/306));
  the minimum Python raised to 3.11.5 for the fixed `soupsieve` releases
  ([#326](https://github.com/MysterionRise/adaptive-knowledge-graph/pull/326));
  `neo4j-graphrag` 1.24, whose schema helpers Cypher QA uses
  ([#252](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/252));
  from the QA pass of 16 November, a chat that no longer scrolls the window
  to a blank page
  ([#341](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/341)),
  US History chat starters that the tutor answers, a stopgap for
  [#340](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/340)
  ([#419](https://github.com/MysterionRise/adaptive-knowledge-graph/pull/419)),
  learning paths that list each concept once
  ([#351](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/351)),
  no variable values or API key in error tracebacks (part C049 of
  [#370](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/370)),
  quizzes tied to their topic, with shuffled options and no references
  to "the text"
  ([#347](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/347),
  [#348](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/348),
  [#349](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/349)),
  a chat that keeps its conversation across navigation, Back and reload
  ([#355](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/355)),
  both answers' sources on Compare, marked as shared or only on one side
  ([#358](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/358)),
  navigation that works on phones and tablets
  ([#359](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/359)),
  a demo gate that checks what the scripted answers say
  ([#361](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/361)),
  a chat that says each question is answered on its own
  ([#356](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/356)),
  matching cards for both sides on Compare
  ([#357](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/357)),
  the evaluated model, the date and differences in words on Demo Status
  (the display half of
  [#360](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/360), via
  [#436](https://github.com/MysterionRise/adaptive-knowledge-graph/pull/436)),
  a hosted-model deployment described truthfully
  ([#362](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/362)),
  a rejected LLM key or unknown model reported in readiness
  ([#353](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/353)),
  a mastery estimate that no longer drifts upward
  ([#399](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/399))
  and a learner per browser, with "Mastered" only with evidence
  ([#350](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/350));
  and the first final-split run under the protocol, reported in the README.
  <!-- FILL (confirm after the release session, then delete this comment: the final-split run exists and the README table reports it; "December 2026" above is the month of the tag; and anything else that merged before the tag and belongs in this entry is named, for example a fix from the v0.4.1 entry below, which then moves to that entry's "Already in v0.4.0" sentence) -->

## Now: v0.4.1, QA follow-ups (December 2026)

Fixes from the QA pass of 16 November 2026, and
[#255](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/255), in the
[v0.4.1 milestone](https://github.com/MysterionRise/adaptive-knowledge-graph/milestone/6).
A fix that merges before the v0.4.0 tag ships in v0.4.0. Already in v0.4.0:
[#350](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/350),
[#351](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/351),
[#353](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/353),
[#355](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/355),
[#356](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/356),
[#357](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/357),
[#358](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/358),
[#359](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/359),
the display half of
[#360](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/360),
[#361](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/361),
[#362](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/362),
[#399](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/399),
part C049 of
[#370](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/370)
and the code changes for
[#347](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/347),
[#348](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/348)
and
[#349](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/349).
Those three stay open for their remaining criteria: checks over samples of
generated quizzes, the American Revolution quiz preset and, for
[#347](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/347),
varied base chunks across repeat quizzes.

- The demo and its evidence: Demo Status applying the gate's checkout and
  build checks, and not ready without `GIT_SHA` (the gate half of
  [#360](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/360)),
  remote-mode reports that can pass the gate
  ([#354](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/354))
  and reports that no longer claim a temperature that is never sent
  ([#369](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/369)).
- Backend: Neo4j calls bounded by timeouts, so KG expansion fails fast
  ([#352](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/352));
  answers, quizzes and deep dives no longer cut at `max_tokens`
  ([#342](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/342));
  fewer LLM calls per recommendations request
  ([#396](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/396));
  and parts C021, C047 and C050 of
  [#370](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/370).
- Frontend and tooling: rendering of model output
  ([#375](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/375)),
  per-subject examples and presets from the configuration
  ([#377](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/377)),
  learner-facing error messages
  ([#378](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/378)),
  accessibility
  ([#380](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/380),
  [#381](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/381)),
  the graph view
  ([#382](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/382),
  [#383](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/383)),
  responsive layout
  ([#384](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/384)),
  setup docs
  ([#385](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/385)),
  `make seed` and `make doctor`
  ([#386](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/386)),
  the frontend test suites
  ([#387](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/387))
  and the frontend image in the Docker Build workflow
  ([#255](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/255)).

## Now: v0.5.0, meaning and lineage (December 2026)

Waves W3 and W4, tracked in
[#236](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/236).

- Versioned domain artifacts: dictionary, relationship map and source
  inventory with a validated loader and an idempotent overlay
  ([#211](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/211)).
  Telling the senses of an ambiguous alias apart, which v0.4.0 leaves out,
  builds on them.
- Curated US History and Economics dictionaries, AI-drafted and
  steward-reviewed
  ([#214](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/214)).
- A source inventory with licences and content hashes, chunk-level lineage
  and an origin per citation
  ([#215](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/215)),
  the one planned re-seed.
- Positioning docs
  ([#217](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/217))
  and the review log with governance docs
  ([#218](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/218)).
- The evidence-state index and the advisory evaluation-delta check
  ([#208](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/208),
  closing
  [#156](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/156))
  and the Cypher QA smoke test
  ([#72](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/72)).
- torch 2.13 and the CUDA 13 GPU image, gated on embedding parity
  ([#207](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/207)),
  merged right before the re-seed.
- Seven advisory allowlist entries remain: two for torch in `osv-scanner.toml`
  and five for dev-only frontend tooling in `frontend/osv-scanner.toml` (three
  advisories for `glob`, two for `minimatch`). The torch pair expires on 31
  December 2026
  ([#207](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/207)),
  and the five frontend entries on 31 January 2027
  ([#279](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/279)).
  An entry is removed when its fix lands and is not extended without
  re-checking the advisory.

## Next: v0.6.0, showcase domain and playbook (January 2027)

Waves W5 to W7, tracked in
[#237](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/237).

- Local-file connectors
  ([#219](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/219))
  and the `knowledge_base` subject kind
  ([#220](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/220)).
- A synthetic research-and-patent showcase domain with planted meaning and
  distribution conflicts, validated against a bar set before the final run
  ([#221](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/221)).
- The domain-cycle docs
  ([#222](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/222)),
  the pilot playbook with a handover export
  ([#225](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/225)),
  the per-domain validation gate
  ([#224](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/224))
  and the curated prerequisite layer
  ([#223](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/223)).
- "Why these sources?" in the chat and per-domain status on the Demo Status
  page
  ([#226](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/226)),
  structured definitional answers
  ([#227](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/227))
  and the five-step demo narrative
  ([#228](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/228)).

## Later: v0.7.0, assessment integrity and governance (February 2027)

Waves W8 and W9, tracked in
[#238](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/238).

- Quiz topics from the dictionary with concept validation on
  ([#108](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/108));
  server-side grading and an answer-submission endpoint
  ([#74](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/74)).
- The 0 to 4 answer rubric with a calibrated judge
  ([#229](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/229))
  and the quiz quality audit
  ([#230](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/230)).
- The review queue with an append-only audit log
  ([#231](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/231))
  and its page
  ([#232](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/232),
  after
  [#77](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/77)),
  incremental re-ingestion
  ([#233](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/233)),
  platform hygiene
  ([#234](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/234))
  and the decisions-and-limitations case study
  ([#235](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/235)).

## Learner track (v0.4.0 to v0.7.0)

[docs/adaptivity/README.md](docs/adaptivity/README.md) sets out what the
project may call adaptive and which activities the evidence favours. The track
is tracked in [#313](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/313). Its items are Should items in the milestones below:
they may slip, and no domain tag waits for them.

- **Today.** No behaviour passes the two tests for "adaptive": the
  difficulty band is only requested in the prompt, and the BKT mastery
  estimate is unfitted and client-reported.
- **v0.4.0, done.** The counterfactual tests and the wording rule
  ([#210](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/210)),
  a policy interface with decision records
  ([#306](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/306)),
  BKT constants chosen in a seeded simulation so that the estimate no longer
  drifts upward ([#399](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/399)),
  and "mastered" only with evidence, for a learner of its own per browser
  ([#350](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/350)).
  The difficulty band still asks for "hard" after two correct answers
  ([#440](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/440)).
- **v0.5.0.** A proposal for the re-seed
  ([#215](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/215)):
  keep the textbook's question sections, which carry their answer keys, out
  of retrieval, by dropping them or by tagging and filtering.
- **v0.6.0.** A seeded learner simulator built as a robust evaluation matrix,
  with a frozen protocol and decision rule ([#307](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/307)). It runs before the curated
  prerequisite layer, so the cost of wrong edges is known when #223 starts.
- **v0.7.0.** An attempt log with a server-set `assisted` flag
  ([#308](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/308)), next to server-side grading
  ([#74](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/74)).
  The textbook's review items as a held-out measurement pool ([#309](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/309)).
  Per-distractor rationales with rendered citations and a correctness gate
  ([#310](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/310)). The simulator's robustness worlds ([#311](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/311)).

## Later: unscheduled

- A `frontier-v1` mastery loop over the curated prerequisite graph
  ([#312](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/312)), built only if the simulator's decision rule supports it; then
  a placement probe, an opt-in practice mode for the tutor and a pilot
  protocol (checklist in [#313](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/313)).
- Per-learner identity, roles and scoped permissions
  ([#73](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/73)),
  required before any pilot with learners.
- Biology 2e
  ([#75](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/75))
  and World History
  ([#160](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/160))
  as the next textbook domains, run through the playbook; a connector for a
  real public research or patent source as the next knowledge-base domain.
- Async Neo4j and OpenSearch clients
  ([#78](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/78)),
  Python 3.14
  ([#76](https://github.com/MysterionRise/adaptive-knowledge-graph/issues/76)),
  Tailwind 4, OpenTelemetry spans, tenant and cohort data boundaries,
  database migrations and backups, browser tests against a live staging stack.

## Explicit non-goals for now

- No production certification issuance.
- No proctoring.
- No enterprise dashboard until identity, tenancy and audit logging exist.
- No claim that LLM-estimated difficulty equals psychometric calibration.
- No "adaptive" for a behaviour that fails the decision and validity tests in
  [docs/adaptivity/README.md](docs/adaptivity/README.md), and no "beneficial"
  without its evidence level ("in simulation" or "in a pilot").
- No learning-gain claim without a pilot run under a frozen protocol;
  performance with hints, sources or the tutor open is never reported as
  learning.
- No "expert-validated" claim for a domain without a recorded steward review.
- No accuracy figure without a final-split run on the published golden set.
- No "enterprise-ready", multi-tenant or compliance claim.
- "Living" means re-ingestion on demand; there is no automatic source sync.
- No claim that the knowledge graph improves answers in general: only
  per-domain, per-case deltas, with the cases where it was worse listed.
