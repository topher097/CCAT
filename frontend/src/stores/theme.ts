/** Light/dark/system appearance — saved per user on the session row. */

import { ref } from 'vue'
import { defineStore } from 'pinia'

import { api } from '../api/client'
import { useSessionStore } from './session'

export type Theme = 'light' | 'dark' | 'system'

const THEMES: readonly Theme[] = ['light', 'dark', 'system']

/** Anything the API sends outside the three known values is ignored. */
export function isTheme(value: unknown): value is Theme {
  return (
    typeof value === 'string' && (THEMES as readonly string[]).includes(value)
  )
}

/** The OS preference; absent in a bare test/jsdom environment. */
function prefersDark(): boolean {
  if (
    typeof window === 'undefined' ||
    typeof window.matchMedia !== 'function'
  ) {
    return false
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches
}

/** 'system' resolves through the OS, the other two speak for themselves. */
function resolve(theme: Theme): 'light' | 'dark' {
  return theme === 'system' ? (prefersDark() ? 'dark' : 'light') : theme
}

export const useThemeStore = defineStore('theme', () => {
  const theme = ref<Theme>('system')
  let media: MediaQueryList | null = null

  /** Paint the resolved theme onto <html data-theme>. */
  function apply(): void {
    if (typeof document === 'undefined') return
    document.documentElement.dataset.theme = resolve(theme.value)
  }

  /** Follow the OS while 'system' is selected. */
  function onSystemChange(): void {
    if (theme.value === 'system') apply()
  }

  function listen(): void {
    if (
      media ||
      typeof window === 'undefined' ||
      typeof window.matchMedia !== 'function'
    ) {
      return
    }
    media = window.matchMedia('(prefers-color-scheme: dark)')
    media.addEventListener('change', onSystemChange)
  }

  /** Choose a theme; a signed-in user's choice is saved server-side. */
  function setTheme(next: Theme): void {
    theme.value = next
    apply()
    if (useSessionStore().authenticated) {
      // Fire-and-forget: a failed save must not change the chosen theme.
      void api.patch('/api/v1/auth/me', { theme: next }).catch(() => {})
    }
  }

  /** Adopt the theme saved on the session, without writing it back. */
  function syncFromSession(): void {
    const session = useSessionStore()
    const saved = (session.me as { theme?: unknown } | null)?.theme
    if (session.authenticated && isTheme(saved)) {
      theme.value = saved
      apply()
    }
  }

  /** Apply, follow the OS and adopt any saved preference (App mount). */
  function init(): void {
    listen()
    apply()
    syncFromSession()
  }

  return { theme, setTheme, syncFromSession, apply, init }
})
