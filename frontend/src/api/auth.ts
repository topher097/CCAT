/** Login-mode probe + email one-time-code helpers (no session yet). */

import { api } from './client'

export type AuthMode = 'dev' | 'otp'

/** GET the deployment's login mode. */
export async function fetchAuthMode(): Promise<AuthMode> {
  const body = await api.get<{ auth_mode: AuthMode }>('/api/v1/auth/mode')
  return body.auth_mode
}

/** Ask for a one-time code; 403 means the email is not on the allowlist. */
export function requestLoginCode(email: string): Promise<void> {
  return api.post<void>('/api/v1/auth/request-code', { email: email.trim() })
}

/** Exchange a code for a session; remembers it for 30 days when asked. */
export function verifyLoginCode(
  email: string,
  code: string,
  remember: boolean,
): Promise<void> {
  return api.post<void>('/api/v1/auth/verify-code', {
    email: email.trim(),
    code: code.trim(),
    remember,
  })
}
