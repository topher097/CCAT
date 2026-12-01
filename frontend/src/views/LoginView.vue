<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { fetchAuthMode, type AuthMode } from '../api/auth'
import { useSessionStore } from '../stores/session'

const session = useSessionStore()
const router = useRouter()
const route = useRoute()

const authMode = ref<AuthMode | null>(null)
const username = ref('')
const email = ref('')
const code = ref('')
const remember = ref(false)
const step = ref<'email' | 'code'>('email')

onMounted(async () => {
  try {
    authMode.value = await fetchAuthMode()
  } catch {
    // Older API without /auth/mode: keep the dev form.
    authMode.value = 'dev'
  }
})

async function redirectAfterLogin(): Promise<void> {
  const requested = route.query.redirect
  const target =
    typeof requested === 'string' &&
    requested.startsWith('/') &&
    !requested.startsWith('//')
      ? requested
      : '/'
  await router.push(target)
}

async function submitDev() {
  const ok = await session.login(username.value)
  if (!ok) return
  await redirectAfterLogin()
}

async function sendCode() {
  const ok = await session.requestLoginCode(email.value)
  if (!ok) return
  step.value = 'code'
}

async function submitCode() {
  const ok = await session.verifyLoginCode(
    email.value,
    code.value,
    remember.value,
  )
  if (!ok) return
  await redirectAfterLogin()
}

/** Keep the code field digits-only (paste, autofill or typing). */
function onCodeInput(event: Event): void {
  const input = event.target as HTMLInputElement
  const digits = input.value.replace(/\D/g, '').slice(0, 6)
  code.value = digits
  input.value = digits
}

function changeEmail(): void {
  step.value = 'email'
  code.value = ''
  session.loginError = null
}
</script>

<template>
  <section class="login card" style="max-width: 26rem; margin: 2rem auto">
    <h1>Sign in</h1>

    <template v-if="authMode === 'otp'">
      <p class="muted">
        Enter the email on your staff account and we will send a one-time code.
      </p>
      <form v-if="step === 'email'" @submit.prevent="sendCode">
        <label for="login-email">Email</label>
        <div style="display: flex; gap: 0.5rem; margin-top: 0.25rem">
          <input
            id="login-email"
            v-model="email"
            type="email"
            name="email"
            autocomplete="email"
            required
            style="flex: 1; padding: 0.35rem 0.5rem"
          />
          <button type="submit" class="primary" :disabled="session.loading">
            Send code
          </button>
        </div>
      </form>
      <form v-else @submit.prevent="submitCode">
        <p class="muted">Code sent to {{ email }}.</p>
        <label for="login-code">6-digit code</label>
        <input
          id="login-code"
          v-model="code"
          type="text"
          name="code"
          inputmode="numeric"
          autocomplete="one-time-code"
          pattern="[0-9]{6}"
          maxlength="6"
          required
          style="display: block; width: 100%; margin-top: 0.25rem; padding: 0.35rem 0.5rem"
          @input="onCodeInput"
        />
        <p>
          <label>
            <input v-model="remember" type="checkbox" name="remember" />
            Remember me for 30 days
          </label>
        </p>
        <div style="display: flex; gap: 0.5rem; align-items: center">
          <button
            type="submit"
            class="primary"
            :disabled="session.loading || code.length !== 6"
          >
            Sign in
          </button>
          <button type="button" @click="changeEmail">
            Use a different email
          </button>
        </div>
      </form>
    </template>

    <template v-else>
      <p class="muted">
        Development mode: enter a staff username (no password). Production
        identity is a follow-up decision; passwordless login only works with
        <code>auth_mode: dev</code>.
      </p>
      <form @submit.prevent="submitDev">
        <label for="login-username">Username</label>
        <div style="display: flex; gap: 0.5rem; margin-top: 0.25rem">
          <input
            id="login-username"
            v-model="username"
            name="username"
            autocomplete="username"
            required
            style="flex: 1; padding: 0.35rem 0.5rem"
          />
          <button type="submit" class="primary" :disabled="session.loading">
            Sign in
          </button>
        </div>
      </form>
    </template>

    <p
      v-if="session.loginError"
      class="error-text"
      role="alert"
      data-testid="login-error"
    >
      {{ session.loginError.message }}
      <template v-if="authMode === 'dev'">
        (HTTP {{ session.loginError.status }})
      </template>
    </p>
  </section>
</template>
