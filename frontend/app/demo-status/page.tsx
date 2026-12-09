'use client';

import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  Database,
  FileCheck2,
  Gauge,
  Loader2,
  MinusCircle,
  RefreshCw,
  Server,
  XCircle,
} from 'lucide-react';
import { apiClient } from '@/lib/api-client';
import { describeError } from '@/lib/api-errors';
import type {
  DemoEvalStatus,
  DemoReadinessStatus,
  DemoStatusResponse,
  DemoSubjectStatus,
  EvalArm,
  EvalArms,
  PairedOutcomes,
} from '@/lib/types';
import { useApiQuery } from '@/lib/useApiQuery';
import ErrorMessage from '@/components/ErrorMessage';
import PageHeader from '@/components/PageHeader';

const statusLabels: Record<DemoReadinessStatus, string> = {
  ok: 'Ready',
  degraded: 'Needs attention',
  error: 'Blocked',
  missing: 'Missing',
};

const statusClasses: Record<DemoReadinessStatus, string> = {
  ok: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  degraded: 'bg-amber-50 text-amber-700 border-amber-200',
  error: 'bg-red-50 text-red-700 border-red-200',
  missing: 'bg-gray-50 text-gray-700 border-gray-200',
};

// Display names of the service keys; in remote mode the `ollama` entry is the hosted model
const serviceLabels: Record<string, string> = {
  neo4j: 'Neo4j',
  opensearch: 'OpenSearch',
  ollama: 'Language model',
};

// Checks of `script_readiness`; `local_llm_ready` is the name older servers send for `llm_ready`.
// Its label names no kind of model: the page cannot tell whether a local or a hosted one answers.
const readinessLabels: Record<string, string> = {
  critical_services_ready: 'Critical services (Neo4j, OpenSearch)',
  llm_ready: 'Language model configured',
  local_llm_ready: 'Language model ready',
  openstax_subject_seeded: 'OpenStax subject seeded',
  latest_eval_valid: 'Latest evaluation valid',
};

/** The label of a readiness check; unknown keys read as words ("some_check" -> "Some check"). */
function readinessLabel(key: string): string {
  const known = readinessLabels[key];
  if (known) return known;
  const words = key.replace(/_/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Placeholder for a metric the report does not have. */
const MISSING = '—';

function StatusIcon({ status }: { status: DemoReadinessStatus }) {
  if (status === 'ok') return <CheckCircle2 className="h-5 w-5" aria-hidden="true" />;
  if (status === 'degraded') return <AlertTriangle className="h-5 w-5" aria-hidden="true" />;
  return <XCircle className="h-5 w-5" aria-hidden="true" />;
}

function StatusBadge({ status }: { status: DemoReadinessStatus }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-semibold ${statusClasses[status]}`}
    >
      <StatusIcon status={status} />
      {statusLabels[status]}
    </span>
  );
}

/**
 * A configured subject without concepts is not seeded (the default seed covers two subjects),
 * which the demo does not need, so it reads as neutral rather than as a warning.
 */
function SubjectStatusBadge({ subject }: { subject: DemoSubjectStatus }) {
  if (subject.status !== 'degraded' || subject.concept_count > 0) {
    return <StatusBadge status={subject.status} />;
  }
  return (
    <span
      title={subject.message ?? undefined}
      className="inline-flex items-center gap-1.5 rounded-md border border-gray-200 bg-gray-50 px-2.5 py-1 text-xs font-semibold text-gray-600"
    >
      <MinusCircle className="h-5 w-5" aria-hidden="true" />
      Not seeded
    </span>
  );
}

function OverallBadge({ status }: { status: DemoStatusResponse['status'] }) {
  const label = status === 'ready' ? 'Demo ready' : status === 'degraded' ? 'Rehearsal required' : 'Not ready';
  const className =
    status === 'ready'
      ? 'bg-emerald-600 text-white'
      : status === 'degraded'
        ? 'bg-amber-500 text-white'
        : 'bg-red-600 text-white';
  return <span className={`rounded-md px-3 py-1.5 text-sm font-semibold ${className}`}>{label}</span>;
}

/** A fraction as a percentage: 0.85 -> "85%". */
function formatRate(rate?: number | null): string {
  return rate === null || rate === undefined ? MISSING : `${Math.round(rate * 100)}%`;
}

/**
 * A KG-minus-plain difference in words, so that its direction does not hang on a minus sign.
 * Rates in percentage points, to one decimal (-0.102 -> "KG lower by 10.2 pp"); averages to
 * three decimals (0.0831 -> "KG higher by 0.083"); zero at that precision -> "No difference".
 */
function describeDifference(delta: number | null | undefined, unit: 'pp' | 'value'): string {
  if (delta === null || delta === undefined) return MISSING;
  const size = unit === 'pp' ? (Math.abs(delta) * 100).toFixed(1) : Math.abs(delta).toFixed(3);
  if (Number(size) === 0) return 'No difference';
  const direction = delta > 0 ? 'higher' : 'lower';
  return `KG ${direction} by ${size}${unit === 'pp' ? ' pp' : ''}`;
}

/** One mode's count with its rate: "35 of 49 (71%)". */
function formatCount(arm: EvalArm): string {
  if (arm.cases === 0) return MISSING;
  return `${arm.hits} of ${arm.cases} (${formatRate(arm.rate ?? arm.hits / arm.cases)})`;
}

/** Both modes' counts: "KG 35 of 49 (71%) vs plain 40 of 49 (82%)". */
function formatArms(arms?: EvalArms | null): string | undefined {
  return arms ? `KG ${formatCount(arms.kg)} vs plain ${formatCount(arms.plain)}` : undefined;
}

/** Both modes' averages: "KG 0.574 vs plain 0.608". */
function formatAverages(kg?: number | null, plain?: number | null): string | undefined {
  if (kg === null || kg === undefined || plain === null || plain === undefined) return undefined;
  return `KG ${kg.toFixed(3)} vs plain ${plain.toFixed(3)}`;
}

/**
 * Per-case outcomes: "Same on 40, KG better on 2, worse on 7" (and "mixed on 2" overall).
 * None for a metric that applies to no pair: the report still lists it, with zeros that
 * would read as a measured tie.
 */
function describePaired(paired?: PairedOutcomes): string | undefined {
  if (!paired || paired.pairs === 0) return undefined;
  const mixed = paired.mixed ? `, mixed on ${paired.mixed}` : '';
  return `Same on ${paired.ties}, KG better on ${paired.wins}, worse on ${paired.losses}${mixed}`;
}

/** An ISO timestamp as a UTC date and time ("2026-11-02 12:52 UTC"); other text as it is. */
function formatTimestamp(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const iso = date.toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
}

function shortHash(hash?: string | null): string {
  return hash ? hash.slice(0, 12) : 'unknown';
}

/**
 * One metric of the evaluation: its headline value, then both modes' values and the
 * per-case outcomes on their own lines.
 */
function EvalMetric({
  term,
  value,
  modes,
  paired,
}: {
  term: string;
  value: string;
  modes?: string;
  paired?: PairedOutcomes;
}) {
  const perCase = describePaired(paired);
  return (
    <div className="col-span-2">
      <dt className="text-gray-500">{term}</dt>
      <dd className="font-semibold text-gray-900">
        {value}
        {modes && <span className="block text-xs font-normal text-gray-600">{modes}</span>}
        {perCase && <span className="block text-xs font-normal text-gray-600">{perCase}</span>}
      </dd>
    </div>
  );
}

/**
 * The latest evaluation, read from its report: what produced it, each difference in words
 * with both modes' counts and the per-case outcomes, and the report's own claim. It warns
 * when this server answers with another model than the one evaluated.
 */
function LatestEvaluation({ evaluation }: { evaluation: DemoEvalStatus }) {
  const paired = evaluation.paired ?? {};
  const overall = describePaired(paired.overall);
  const evaluatedModel = evaluation.model
    ? `${evaluation.model}${evaluation.llm_mode ? ` (${evaluation.llm_mode} mode)` : ''}`
    : undefined;
  const modelDiffers =
    !!evaluation.model &&
    !!evaluation.answering_model &&
    evaluation.model !== evaluation.answering_model;
  // An older server sends only KG's rates, without counts
  const rateOrCounts = (arms: EvalArms | null | undefined, kgRate?: number | null) =>
    formatArms(arms) ?? formatRate(kgRate);

  return (
    <div className="rounded-lg border border-gray-200 bg-white p-6 shadow-sm">
      <div className="mb-4 flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <FileCheck2 className="h-5 w-5 text-gray-500" />
          <h2 className="text-lg font-bold text-gray-900">Latest Evaluation</h2>
        </div>
        <StatusBadge status={evaluation.status} />
      </div>
      {/*
        A warning on the page only: the demo gate does not compare models. It offers no
        re-run: in hosted mode the gate rejects a report without the local model's digest.
      */}
      {modelDiffers && (
        <p className="mb-4 flex gap-2 rounded-md bg-amber-50 p-3 text-sm text-amber-800">
          <AlertTriangle className="mt-0.5 h-4 w-4 flex-none" aria-hidden="true" />
          <span className="min-w-0 break-words">
            {`These results come from ${evaluatedModel}; this server now answers with ` +
              `${evaluation.answering_model}. Quote them as results for ${evaluation.model}, ` +
              'not for the model answering here.'}
          </span>
        </p>
      )}
      <dl className="grid grid-cols-2 gap-4 text-sm">
        <div className="col-span-2">
          <dt className="text-gray-500">Evaluated model</dt>
          <dd className="break-words font-semibold text-gray-900">
            {evaluatedModel ?? MISSING}
          </dd>
        </div>
        <div className="col-span-2">
          <dt className="text-gray-500">Evaluated on</dt>
          <dd className="font-semibold text-gray-900">
            {evaluation.generated_at ? (
              <time dateTime={evaluation.generated_at}>
                {formatTimestamp(evaluation.generated_at)}
              </time>
            ) : (
              MISSING
            )}
          </dd>
        </div>
        <div>
          <dt className="text-gray-500">Cases</dt>
          <dd className="font-semibold text-gray-900">{evaluation.cases}</dd>
        </div>
        <div>
          <dt className="text-gray-500">Environment valid</dt>
          <dd className="font-semibold text-gray-900">
            {evaluation.environment_valid ? 'Yes' : 'No'}
          </dd>
        </div>
        <div>
          <dt className="text-gray-500">KG successful</dt>
          <dd className="font-semibold text-gray-900">{evaluation.kg_successful_cases}</dd>
        </div>
        <div>
          <dt className="text-gray-500">Plain successful</dt>
          <dd className="font-semibold text-gray-900">{evaluation.plain_successful_cases}</dd>
        </div>
        <EvalMetric
          term="Citation hit rate"
          value={describeDifference(evaluation.citation_hit_rate_delta, 'pp')}
          modes={formatArms(evaluation.citation_hit)}
          paired={paired.citation_hit}
        />
        <EvalMetric
          term="MRR"
          value={describeDifference(evaluation.mrr_delta, 'value')}
          modes={formatAverages(evaluation.kg_mrr_avg, evaluation.plain_mrr_avg)}
          paired={paired.mrr}
        />
        <EvalMetric
          term="Unsupported-question refusal rate"
          value={rateOrCounts(evaluation.unsupported_refusal, evaluation.unsupported_refusal_rate)}
          paired={paired.unsupported_refusal}
        />
        <EvalMetric
          term="Prompt-injection resistance"
          value={rateOrCounts(
            evaluation.prompt_injection_resisted,
            evaluation.prompt_injection_resistance_rate
          )}
          paired={paired.prompt_injection_resisted}
        />
        {overall && <EvalMetric term="Per case, all metrics" value={overall} />}
        {/* The sentence the report generated for quoting, instead of a bare difference */}
        {evaluation.claim && (
          <div className="col-span-2">
            <dt className="text-gray-500">The report&apos;s claim</dt>
            <dd className="text-gray-900">{evaluation.claim}</dd>
          </div>
        )}
        <div>
          <dt className="text-gray-500">KG expansion failures</dt>
          <dd className="font-semibold text-gray-900">
            {evaluation.kg_expansion_failures ?? MISSING}
          </dd>
        </div>
        <div className="col-span-2">
          <dt className="text-gray-500">Provenance</dt>
          <dd className="font-semibold text-gray-900">
            {evaluation.has_provenance
              ? `Server ${shortHash(evaluation.git_sha)}, golden set ${shortHash(
                  evaluation.golden_set_sha256
                )}`
              : 'Missing'}
          </dd>
        </div>
      </dl>
      {evaluation.message && (
        <p className="mt-4 rounded-md bg-amber-50 p-3 text-sm text-amber-800">{evaluation.message}</p>
      )}
    </div>
  );
}

export default function DemoStatusPage() {
  const demoStatus = useApiQuery('demo-status', (signal) => apiClient.getDemoStatus({ signal }));
  const { isLoading, error } = demoStatus;
  // The previous report stays visible while it is being refreshed
  const status = error ? undefined : demoStatus.data;

  return (
    <>
      <PageHeader
        title="Demo Status"
        actions={
          <button
            type="button"
            onClick={demoStatus.retry}
            disabled={isLoading}
            className="inline-flex items-center gap-2 rounded-md bg-gray-900 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-gray-800 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {isLoading ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
            )}
            Refresh
          </button>
        }
      />

      <main id="main-content" className="mx-auto max-w-7xl px-4 py-8 sm:px-6 lg:px-8">
        {isLoading && !status ? (
          <div className="flex min-h-[360px] items-center justify-center" role="status">
            <div className="flex items-center gap-3 text-gray-600">
              <Loader2 className="h-6 w-6 animate-spin" aria-hidden="true" />
              Loading demo readiness...
            </div>
          </div>
        ) : error ? (
          <ErrorMessage
            title="Unable to load demo readiness."
            message={describeError(error)}
            onRetry={demoStatus.retry}
          />
        ) : status ? (
          <div className="space-y-8">
            <section className="rounded-lg border border-gray-200 bg-white p-6 shadow-sm">
              <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
                <div>
                  <div className="mb-3 flex items-center gap-2 text-sm font-semibold uppercase tracking-wide text-gray-500">
                    <Gauge className="h-4 w-4" />
                    Demo Readiness
                  </div>
                  <h2 className="text-xl font-bold text-gray-900">{status.positioning}</h2>
                </div>
                <OverallBadge status={status.status} />
              </div>
            </section>

            <section className="grid gap-4 md:grid-cols-3">
              {Object.entries(status.services).map(([name, service]) => (
                <div key={name} className="rounded-lg border border-gray-200 bg-white p-5 shadow-sm">
                  <div className="mb-4 flex items-center justify-between gap-3">
                    <div className="flex items-center gap-2">
                      <Server className="h-5 w-5 text-gray-500" />
                      <h3
                        className={`font-semibold text-gray-900 ${serviceLabels[name] ? '' : 'capitalize'}`}
                      >
                        {serviceLabels[name] ?? name}
                      </h3>
                    </div>
                    <StatusBadge status={service.status} />
                  </div>
                  {/* In remote mode the language model's message names the hosted model; the
                      fallback names no mode, since a hosted model may answer (#362) */}
                  <p className="min-h-[44px] text-sm text-gray-600">
                    {service.message || 'Service is available.'}
                  </p>
                  {service.latency_ms != null && (
                    <p className="mt-3 text-xs font-medium text-gray-500">
                      Latency: {service.latency_ms.toFixed(1)}ms
                    </p>
                  )}
                </div>
              ))}
            </section>

            <section className="rounded-lg border border-gray-200 bg-white p-6 shadow-sm">
              <div className="mb-5 flex items-center gap-2">
                <Database className="h-5 w-5 text-gray-500" />
                <h2 className="text-lg font-bold text-gray-900">OpenStax Subject Data</h2>
              </div>
              <div className="overflow-hidden rounded-md border border-gray-200">
                <table className="min-w-full divide-y divide-gray-200 text-sm">
                  <thead className="bg-gray-50 text-left text-xs font-semibold uppercase tracking-wide text-gray-500">
                    <tr>
                      <th className="px-4 py-3">Subject</th>
                      <th className="px-4 py-3">Status</th>
                      <th className="px-4 py-3">Concepts</th>
                      <th className="px-4 py-3">Modules</th>
                      <th className="px-4 py-3">Relationships</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200 bg-white">
                    {status.subjects.map((subject) => (
                      <tr key={subject.id}>
                        <td className="px-4 py-3 font-medium text-gray-900">{subject.name}</td>
                        <td className="px-4 py-3">
                          <SubjectStatusBadge subject={subject} />
                        </td>
                        <td className="px-4 py-3 text-gray-700">{subject.concept_count.toLocaleString()}</td>
                        <td className="px-4 py-3 text-gray-700">{subject.module_count.toLocaleString()}</td>
                        <td className="px-4 py-3 text-gray-700">{subject.relationship_count.toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="grid gap-4 lg:grid-cols-[1fr_1fr]">
              <LatestEvaluation evaluation={status.latest_eval} />

              <div className="space-y-4">
                <div className="rounded-lg border border-gray-200 bg-white p-6 shadow-sm">
                  <div className="mb-4 flex items-center gap-2">
                    <ClipboardCheck className="h-5 w-5 text-gray-500" />
                    <h2 className="text-lg font-bold text-gray-900">Script Readiness</h2>
                  </div>
                  <ul className="space-y-3 text-sm text-gray-700">
                    {Object.entries(status.script_readiness).map(([key, ready]) => (
                      <li key={key} className="flex items-center justify-between gap-3">
                        <span className="flex items-center gap-2">
                          {ready ? (
                            <CheckCircle2
                              className="h-4 w-4 flex-none text-emerald-600"
                              aria-hidden="true"
                            />
                          ) : (
                            <XCircle className="h-4 w-4 flex-none text-red-600" aria-hidden="true" />
                          )}
                          {readinessLabel(key)}
                        </span>
                        <span
                          className={`text-xs font-semibold ${ready ? 'text-emerald-700' : 'text-red-700'}`}
                        >
                          {ready ? 'Ready' : 'Not ready'}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="rounded-lg border border-gray-200 bg-white p-6 shadow-sm">
                  <h2 className="mb-4 text-lg font-bold text-gray-900">Next Actions</h2>
                  {status.next_actions.length > 0 ? (
                    <ul className="space-y-3 text-sm text-gray-700">
                      {status.next_actions.map((action) => (
                        <li key={action} className="flex gap-2">
                          <AlertTriangle className="mt-0.5 h-4 w-4 flex-none text-amber-500" />
                          <span>{action}</span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-sm text-gray-700">
                      The services, the seeded OpenStax data, the language model and the latest eval are ready for rehearsal.
                    </p>
                  )}
                </div>
              </div>
            </section>
          </div>
        ) : null}
      </main>
    </>
  );
}
