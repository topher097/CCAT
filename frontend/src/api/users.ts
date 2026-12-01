/** Admin user/role helpers (§7.1.11, §8). */

import { api } from './client'
import type { Schemas } from './client'

/**
 * The `UserView` index signature makes `Omit` collapse to `unknown`, so
 * pick the fields the admin page reads instead (regen-safe either way).
 */
export type User = Pick<
  Schemas['UserView'],
  'id' | 'username' | 'roles' | 'active' | 'dev_no_password'
> & {
  /** Login identity and allowlist entry (null = cannot receive codes). */
  email?: string | null
  /** Last successful login, ISO timestamp (null = never). */
  last_login_at?: string | null
}
export type UserCreate = Omit<Schemas['UserCreate'], 'display_name'> & {
  email?: string | null
}
export type UserPatch = Omit<Schemas['UserPatch'], 'display_name'> & {
  email?: string | null
}

/** The fixed backend role matrix (D1). */
export const ROLES = ['read_only', 'auditor', 'coordinator', 'admin'] as const

/** GET every staff account (admin only). */
export function listUsers(): Promise<User[]> {
  return api.get<User[]>('/api/v1/users')
}

/** POST one new staff account (admin only). */
export function createUser(body: UserCreate): Promise<User> {
  return api.post<User>('/api/v1/users', body)
}

/** PATCH one account's roles/active/display name (admin only). */
export function patchUser(userId: number, body: UserPatch): Promise<User> {
  return api.patch<User>(`/api/v1/users/${userId}`, body)
}
