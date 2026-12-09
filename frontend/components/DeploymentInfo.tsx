'use client';

import { apiClient } from '@/lib/api-client';
import { describeError } from '@/lib/api-errors';
import type { DeploymentResponse } from '@/lib/types';
import { useApiQuery } from '@/lib/useApiQuery';
import ErrorMessage from '@/components/ErrorMessage';

/**
 * The answering model in words. Outside production the server names the model and the hosted
 * provider's host; in production it says only whether the model is local or hosted.
 */
function describeModel({ llm_mode, model, provider_host }: DeploymentResponse): string {
  const via = provider_host ? ` via ${provider_host}` : '';
  if (llm_mode === 'remote') {
    return model ? `${model}, a hosted model${via}` : 'A hosted model';
  }
  const local = model ? `${model}, a local model run by Ollama` : 'A local model run by Ollama';
  return llm_mode === 'hybrid' ? `${local}, with a hosted model${via} as fallback` : local;
}

/** Where questions and textbook excerpts go. */
function describeDataFlow({ llm_mode, provider_host }: DeploymentResponse): string {
  if (llm_mode === 'local') return 'No hosted model provider is used.';
  const provider = provider_host ? `the hosted provider (${provider_host})` : 'the hosted provider';
  const sent = `Questions, quiz topics and the retrieved textbook excerpts are sent to ${provider}`;
  return llm_mode === 'hybrid' ? `${sent} when Ollama cannot answer.` : `${sent}.`;
}

/**
 * Which language model answers on this deployment, read from `GET /demo/deployment`, and the
 * app version (outside production only).
 */
export default function DeploymentInfo() {
  const deployment = useApiQuery('deployment', (signal) => apiClient.getDeployment({ signal }));
  const { data, error, retry } = deployment;

  return (
    <section
      aria-labelledby="deployment-heading"
      className="bg-white rounded-lg shadow-md p-8 border border-gray-200"
    >
      <h2 id="deployment-heading" className="text-2xl font-bold text-gray-900 mb-4">
        This Deployment
      </h2>
      {error ? (
        <ErrorMessage
          title="Unable to load the deployment details."
          message={describeError(error)}
          onRetry={retry}
        />
      ) : data ? (
        <>
          <dl className="grid grid-cols-1 gap-4 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-gray-500">Answering model</dt>
              <dd className="font-semibold text-gray-900 break-words">{describeModel(data)}</dd>
            </div>
            {data.app_version && (
              <div>
                <dt className="text-gray-500">App version</dt>
                <dd className="font-semibold text-gray-900">{data.app_version}</dd>
              </div>
            )}
          </dl>
          <p className="mt-4 text-sm text-gray-700">{describeDataFlow(data)}</p>
        </>
      ) : (
        <p role="status" className="text-sm text-gray-600">
          Loading the deployment details...
        </p>
      )}
    </section>
  );
}
