/**
 * The About page says which language model answers (#362). It reads `GET /demo/deployment`:
 * outside production the server names the model, the hosted provider's host and the app
 * version; with APP_ENV=production it says only whether the model is local or hosted.
 */
import { fireEvent, render, screen, within } from '@testing-library/react';
import AboutPage from '@/app/about/page';
import { apiClient } from '@/lib/api-client';
import { ApiError } from '@/lib/api-errors';
import type { DeploymentResponse } from '@/lib/types';

jest.mock('@/lib/api-client', () => ({
  apiClient: {
    getDeployment: jest.fn(),
  },
}));

const getDeployment = apiClient.getDeployment as jest.Mock;

const hosted: DeploymentResponse = {
  llm_mode: 'remote',
  hosted_llm: true,
  model: 'vendor/hosted-model-x',
  provider_host: 'llm.example.test',
  app_version: '0.4.0',
};

const local: DeploymentResponse = {
  llm_mode: 'local',
  hosted_llm: false,
  model: 'llama3.1:8b-instruct-q4_K_M',
  app_version: '0.4.0',
};

const deploymentSection = () => screen.getByRole('region', { name: 'This Deployment' });

/** Render the page and wait until the deployment details are shown. */
async function renderAbout(deployment: DeploymentResponse) {
  getDeployment.mockResolvedValue(deployment);
  render(<AboutPage />);
  await within(deploymentSection()).findByText('Answering model');
  return deploymentSection();
}

/** The value shown next to a term of the deployment list. */
const valueOf = (section: HTMLElement, term: string) =>
  within(section).getByText(term).nextSibling?.textContent;

describe('About page deployment details', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('names the hosted model, its provider and the app version, with no local claim', async () => {
    const section = await renderAbout(hosted);

    expect(valueOf(section, 'Answering model')).toBe(
      'vendor/hosted-model-x, a hosted model via llm.example.test'
    );
    expect(valueOf(section, 'App version')).toBe('0.4.0');
    expect(section).toHaveTextContent(
      'Questions, quiz topics and the retrieved textbook excerpts are sent to the hosted provider (llm.example.test).'
    );
    expect(section.textContent).not.toMatch(/\blocal\b/i);
    expect(getDeployment).toHaveBeenCalledTimes(1);
  });

  it('says only "a hosted model" in production', async () => {
    const section = await renderAbout({ llm_mode: 'remote', hosted_llm: true });

    expect(valueOf(section, 'Answering model')).toBe('A hosted model');
    expect(within(section).queryByText('App version')).not.toBeInTheDocument();
    expect(section).toHaveTextContent(
      'Questions, quiz topics and the retrieved textbook excerpts are sent to the hosted provider.'
    );
    expect(section.textContent).not.toMatch(/\blocal\b/i);
  });

  it('names the local model and the app version', async () => {
    const section = await renderAbout(local);

    expect(valueOf(section, 'Answering model')).toBe(
      'llama3.1:8b-instruct-q4_K_M, a local model run by Ollama'
    );
    expect(valueOf(section, 'App version')).toBe('0.4.0');
    expect(section).toHaveTextContent('No hosted model provider is used.');
  });

  it('says only "a local model" in production', async () => {
    const section = await renderAbout({ llm_mode: 'local', hosted_llm: false });

    expect(valueOf(section, 'Answering model')).toBe('A local model run by Ollama');
    expect(within(section).queryByText('App version')).not.toBeInTheDocument();
  });

  it('names the hosted fallback of hybrid mode', async () => {
    const section = await renderAbout({
      ...local,
      llm_mode: 'hybrid',
      hosted_llm: true,
      provider_host: 'llm.example.test',
    });

    expect(valueOf(section, 'Answering model')).toBe(
      'llama3.1:8b-instruct-q4_K_M, a local model run by Ollama, with a hosted model via llm.example.test as fallback'
    );
    expect(section).toHaveTextContent(
      'Questions, quiz topics and the retrieved textbook excerpts are sent to the hosted provider (llm.example.test) when Ollama cannot answer.'
    );
  });

  it('reports a failed request and retries it', async () => {
    getDeployment
      .mockRejectedValueOnce(new ApiError('network', 'Could not reach the API'))
      .mockResolvedValueOnce(hosted);
    render(<AboutPage />);

    const alert = await within(deploymentSection()).findByRole('alert');
    expect(alert).toHaveTextContent('Unable to load the deployment details.');
    expect(alert).toHaveTextContent('Could not reach the API');

    fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));

    expect(await within(deploymentSection()).findByText('App version')).toBeInTheDocument();
    expect(getDeployment).toHaveBeenCalledTimes(2);
  });

  it('describes the language model in mode-neutral static copy', async () => {
    await renderAbout(hosted);
    const main = screen.getByRole('main');

    expect(main).toHaveTextContent(
      'a language model (local by default, or a hosted one you configure)'
    );
    expect(main).toHaveTextContent(
      'A local model via Ollama (Llama 3.1 8B by default) or a hosted provider you configure'
    );
    expect(main).not.toHaveTextContent(/Local LLMs/);
  });
});
