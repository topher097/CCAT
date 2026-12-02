/** AI diagnostics API (admin only): live model list and prompt test. */

import { api } from './client'

export type AiModel = {
  id: string
  name: string
  provider: string
  free: boolean
  enabled: boolean
}

/** GET the models the opencode server offers, free ones marked. */
export function fetchAiModels(): Promise<{ models: AiModel[] }> {
  return api.get<{ models: AiModel[] }>('/api/v1/ai/models')
}

/** Send one test prompt to one model; resolves with the model's reply. */
export function testAiPrompt(
  model: string,
  prompt: string,
): Promise<{ model: string; prompt: string; reply: string }> {
  return api.post('/api/v1/ai/test', { model, prompt })
}
