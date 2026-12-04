<script setup lang="ts">
/** AI section tools: live model list (free ones marked) and a prompt test. */

import { computed, ref } from 'vue'

import { ApiError } from '../../api/client'
import { fetchAiModels, testAiPrompt, type AiModel } from '../../api/ai'
import { getAt } from '../../settings/tree'
import { useSettingsStore } from '../../stores/settings'

const store = useSettingsStore()

/** Model configured for screening — the default test target. */
const configuredModel = computed(() => {
  const value = store.draft
    ? getAt(store.draft, ['ai_screening', 'model'])
    : undefined
  return typeof value === 'string' ? value : ''
})

const models = ref<AiModel[] | null>(null)
const modelsBusy = ref(false)
const modelsError = ref<string | null>(null)

const testModel = ref('')
const testPrompt = ref('Reply with exactly one word: OK')
const testBusy = ref(false)
const testError = ref<string | null>(null)
const testReply = ref<string | null>(null)

async function loadModels(): Promise<void> {
  modelsBusy.value = true
  modelsError.value = null
  try {
    models.value = (await fetchAiModels()).models
  } catch (failure) {
    models.value = null
    modelsError.value =
      failure instanceof ApiError ? failure.message : 'model fetch failed'
  } finally {
    modelsBusy.value = false
  }
}

async function sendTest(): Promise<void> {
  const model = testModel.value.trim() || configuredModel.value
  if (!model) {
    testError.value = 'no model set (ai_screening.model is empty)'
    return
  }
  testBusy.value = true
  testError.value = null
  testReply.value = null
  try {
    testReply.value = (await testAiPrompt(model, testPrompt.value)).reply
  } catch (failure) {
    testError.value =
      failure instanceof ApiError ? failure.message : 'prompt test failed'
  } finally {
    testBusy.value = false
  }
}

function freeLabel(entry: AiModel): string {
  return entry.free ? 'free' : 'paid'
}
</script>

<template>
  <div class="card ai-panel" data-testid="ai-panel">
    <div class="panel-row">
      <div class="tools">
        <button
          type="button"
          :disabled="modelsBusy"
          data-testid="ai-fetch-models"
          @click="loadModels"
        >
          {{ modelsBusy ? 'Fetching…' : 'Fetch models' }}
        </button>
        <button
          type="button"
          class="primary"
          :disabled="testBusy"
          data-testid="ai-test-prompt"
          @click="sendTest"
        >
          {{ testBusy ? 'Testing…' : 'Test prompt' }}
        </button>
      </div>
      <p class="muted hint">
        Live checks against the opencode server; the saved file, not this
        draft, is what the pipeline runs with.
      </p>
    </div>

    <div class="test-form">
      <label>
        Model
        <input
          v-model="testModel"
          type="text"
          list="ai-model-options"
          :placeholder="configuredModel"
          spellcheck="false"
          data-testid="ai-test-model"
        />
      </label>
      <label>
        Prompt
        <textarea
          v-model="testPrompt"
          rows="3"
          data-testid="ai-test-prompt-text"
        ></textarea>
      </label>
    </div>
    <p v-if="testError" class="muted error" data-testid="ai-test-error">
      {{ testError }}
    </p>
    <pre v-else-if="testReply" class="reply" data-testid="ai-test-reply">{{
      testReply
    }}</pre>

    <datalist v-if="models" id="ai-model-options">
      <option v-for="entry in models" :key="entry.id" :value="entry.id" />
    </datalist>
    <p v-if="modelsError" class="muted error" data-testid="ai-models-error">
      {{ modelsError }}
    </p>
    <div
      v-else-if="models"
      class="model-list"
      data-testid="ai-model-list"
    >
      <div
        v-for="entry in models"
        :key="entry.id"
        class="model-row"
      >
        <code>{{ entry.id }}</code>
        <span
          class="badge"
          :class="entry.free ? 'status-new' : ''"
          data-testid="ai-model-free"
        >{{ freeLabel(entry) }}</span>
        <span v-if="!entry.enabled" class="muted">not enabled</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.ai-panel {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}
.panel-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 1rem;
}
.tools {
  display: flex;
  gap: 0.5rem;
}
.hint {
  margin: 0;
  font-size: 0.85rem;
}
.test-form {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}
.test-form label {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  font-size: 0.9rem;
}
.test-form input,
.test-form textarea {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas,
    'Liberation Mono', monospace;
  font-size: 0.9rem;
}
.error {
  margin: 0;
  color: var(--danger);
}
.reply {
  margin: 0;
  padding: 0.6rem;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--surface-alt);
  white-space: pre-wrap;
  font-size: 0.9rem;
}
.model-list {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  max-height: 18rem;
  overflow-y: auto;
}
.model-row {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  font-size: 0.9rem;
}
</style>
