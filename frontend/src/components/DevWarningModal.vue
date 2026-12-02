<script setup lang="ts">
defineProps<{
  /** Whether the modal is on screen. */
  open: boolean
}>()

const emit = defineEmits<{ close: [] }>()
</script>

<template>
  <div v-if="open" class="dialog-backdrop" @click.self="emit('close')">
    <div
      class="dialog dev-warning"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="dev-warning-title"
      data-testid="dev-warning"
    >
      <h2 id="dev-warning-title">Development environment</h2>
      <p>
        You are working in the <strong>development</strong> deployment.
        Changes made here stay here — <strong>they do not propagate to
        production</strong> — and the data can be replaced at any time.
      </p>
      <div class="dialog-actions">
        <button
          type="button"
          data-testid="dev-warning-ack"
          @click="emit('close')"
        >
          I understand
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.dev-warning h2 {
  margin-top: 0;
}
</style>
