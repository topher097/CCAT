<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import { useSessionStore } from './stores/session'
import { useThemeStore, type Theme } from './stores/theme'
import { useOverviewStore } from './stores/overview'
import { fetchEnvironment, shouldWarn } from './api/environment'
import JobPopup from './components/JobPopup.vue'
import DevWarningModal from './components/DevWarningModal.vue'

const session = useSessionStore()
const theme = useThemeStore()
const overview = useOverviewStore()
const router = useRouter()
const route = useRoute()
const online = ref(typeof navigator === 'undefined' ? true : navigator.onLine)
/** Dev (or any non-production lane) warns its users on every app open. */
const devWarning = ref(false)

const nav = [
  { to: '/', label: 'Overview' },
  { to: '/registry', label: 'Registry' },
  { to: '/match', label: 'Match' },
  { to: '/dispatch', label: 'Dispatch' },
  { to: '/gift-tracking', label: 'Gift Tracking' },
  { to: '/stats', label: 'Stats' },
  { to: '/clarify', label: 'Clarify' },
  { to: '/jobs', label: 'Jobs' },
  { to: '/admin', label: 'Admin', admin: true },
  { to: '/admin/database', label: 'Database', admin: true },
  { to: '/settings', label: 'Settings', admin: true },
] as const

/** Admin-only entries stay hidden for every other role (§7.1.11). */
const visibleNav = computed(() =>
  nav.filter((item) => !('admin' in item) || session.hasRole('admin')),
)

/** The simulator is offered to real admins only, never a simulated one. */
const isRealAdmin = computed(() => session.roles.includes('admin'))

const SIMULATED_OPTIONS = [
  { role: 'read_only', label: 'Read only' },
  { role: 'auditor', label: 'Auditor' },
  { role: 'coordinator', label: 'Coordinator' },
] as const

/** An embedded view (the job pop-up) shows no section navigation. */
const embedded = computed(() => route.query.embed === '1')

const seasonName = computed(() => session.season?.name ?? '—')

function onOnline() {
  online.value = true
}

function onOffline() {
  online.value = false
}

function onThemeChange(event: Event) {
  theme.setTheme((event.target as HTMLSelectElement).value as Theme)
}

async function logout() {
  await session.logout()
  overview.clear()
  await router.push('/login')
}

onMounted(() => {
  theme.init()
  window.addEventListener('online', onOnline)
  window.addEventListener('offline', onOffline)
  if (session.authenticated && !session.season) void session.loadSeason()
  void fetchEnvironment().then((lane) => {
    if (shouldWarn(lane)) devWarning.value = true
  })
})

onUnmounted(() => {
  window.removeEventListener('online', onOnline)
  window.removeEventListener('offline', onOffline)
})
</script>

<template>
  <div class="app">
    <header v-if="session.authenticated && !embedded" class="app-header">
      <div class="brand">
        <strong>CCAT</strong>
        <span class="season" data-testid="header-season">{{ seasonName }}</span>
      </div>
      <div class="identity">
        <span data-testid="header-user">{{ session.username }}</span>
        <span class="roles">{{ session.roles.join(', ') || 'no role' }}</span>
        <span
          v-if="session.simulating"
          class="badge"
          data-testid="simulating-badge"
        >
          simulating
        </span>
        <details v-if="isRealAdmin" data-testid="role-simulator">
          <summary>Simulate roles</summary>
          <label
            v-for="option in SIMULATED_OPTIONS"
            :key="option.role"
            class="muted"
          >
            <input
              type="checkbox"
              :value="option.role"
              :checked="session.simulatedRoles.includes(option.role)"
              @change="session.toggleSimulatedRole(option.role)"
            />
            {{ option.label }}
          </label>
        </details>
        <label class="theme-picker">
          Theme
          <select
            aria-label="Theme"
            data-testid="theme-picker"
            :value="theme.theme"
            @change="onThemeChange"
          >
            <option value="system">System</option>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
        </label>
        <button type="button" data-testid="logout" @click="logout">Log out</button>
      </div>
    </header>

    <nav
      v-if="session.authenticated && !embedded"
      class="app-nav"
      aria-label="Sections"
    >
      <RouterLink v-for="item in visibleNav" :key="item.to" :to="item.to">
        {{ item.label }}
      </RouterLink>
    </nav>

    <div v-if="!online" class="banner banner-offline" role="status">
      Offline — showing the last loaded data; changes will fail to save.
    </div>
    <div v-if="session.loading" class="banner banner-loading" role="status">
      Loading…
    </div>

    <main class="app-main" :class="{ 'app-main--wide': route.meta.wide }">
      <RouterView />
    </main>
    <DevWarningModal :open="devWarning" @close="devWarning = false" />
    <JobPopup />
  </div>
</template>
