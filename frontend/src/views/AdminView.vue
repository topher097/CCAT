<script setup lang="ts">
/** /admin: staff accounts and roles (admin only; §7.1.11, §8). */

import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { RouterLink } from 'vue-router'

import { ApiError } from '../api/client'
import {
  ROLES,
  createUser,
  deleteUser,
  listRolePermissions,
  listUsers,
  patchUser,
  type RolePermissions,
  type User,
  type UserCreate,
  type UserPatch,
} from '../api/users'
import { useSessionStore } from '../stores/session'
import { useDirtyGuard } from '../composables/useDirtyGuard'

type RowDraft = {
  roles: string[]
  active: boolean
  devNo: boolean
  username: string
}

const session = useSessionStore()
const isAdmin = computed(() => session.hasRole('admin'))

const users = ref<User[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const permissions = ref<RolePermissions[]>([])
const permissionsError = ref<string | null>(null)
const showInactive = ref(false)
const drafts = reactive<Record<number, RowDraft>>({})
const rowError = ref<Record<number, string>>({})
const savingId = ref<number | null>(null)

const creating = ref(false)
const createError = ref<string | null>(null)
const createMessage = ref<string | null>(null)
const newUser = reactive({
  username: '',
  email: '',
  roles: [] as string[],
  active: true,
})

function seedDrafts(rows: User[]): void {
  for (const user of rows) {
    drafts[user.id] = {
      roles: [...(user.roles ?? [])],
      active: user.active,
      devNo: user.dev_no_password,
      username: user.username,
    }
  }
}

/** Locale date-time for the last login, or an em dash when never. */
function lastLogin(user: User): string {
  return user.last_login_at
    ? new Date(user.last_login_at).toLocaleString()
    : '—'
}

/** Role order is irrelevant; compare the sets. */
function sameRoles(a: string[], b: string[]): boolean {
  return (
    a.length === b.length &&
    [...a].sort().join('\u0000') === [...b].sort().join('\u0000')
  )
}

/** A row is dirty when its draft differs from the last-saved user. */
function isDirtyRow(user: User): boolean {
  const draft = drafts[user.id]
  if (!draft) return false
  return (
    draft.username !== user.username ||
    draft.active !== user.active ||
    draft.devNo !== user.dev_no_password ||
    !sameRoles(draft.roles, user.roles ?? [])
  )
}

const dirtyIds = computed(
  () => new Set(users.value.filter(isDirtyRow).map((user) => user.id)),
)
const isDirty = computed(() => dirtyIds.value.size > 0)

useDirtyGuard(isDirty)

/** Browser navigation cannot be guarded by the router; ask before the unload. */
function onBeforeUnload(event: BeforeUnloadEvent): void {
  if (!isDirty.value) return
  event.preventDefault()
  event.returnValue = ''
}

/** Rows shown in the table: everything, or only active accounts. */
const visibleUsers = computed(() =>
  showInactive.value ? users.value : users.value.filter((u) => u.active),
)

async function loadPermissions(): Promise<void> {
  permissionsError.value = null
  try {
    permissions.value = await listRolePermissions()
  } catch (failure) {
    permissionsError.value =
      failure instanceof ApiError
        ? failure.message
        : 'permission request failed'
  }
}

async function load(): Promise<void> {
  if (!isAdmin.value) return
  loading.value = true
  error.value = null
  try {
    const [rows] = await Promise.all([listUsers(), loadPermissions()])
    users.value = rows
    seedDrafts(users.value)
  } catch (failure) {
    error.value =
      failure instanceof ApiError ? failure.message : 'user request failed'
  } finally {
    loading.value = false
  }
}

function toggleRole(list: string[], role: string): void {
  const index = list.indexOf(role)
  if (index >= 0) list.splice(index, 1)
  else list.push(role)
}

async function create(): Promise<void> {
  createError.value = null
  createMessage.value = null
  creating.value = true
  try {
    const user = await createUser({
      username: newUser.username.trim(),
      email: newUser.email.trim() || null,
      roles: [...newUser.roles] as UserCreate['roles'],
      active: newUser.active,
    })
    users.value = [...users.value, user]
    seedDrafts([user])
    createMessage.value = `Created ${user.username}.`
    newUser.username = ''
    newUser.email = ''
    newUser.roles = []
    newUser.active = true
  } catch (failure) {
    createError.value =
      failure instanceof ApiError ? failure.message : 'create request failed'
  } finally {
    creating.value = false
  }
}

async function save(user: User): Promise<void> {
  const draft = drafts[user.id]
  if (!draft) return
  savingId.value = user.id
  rowError.value = { ...rowError.value, [user.id]: '' }
  try {
    const updated = await patchUser(user.id, {
      username: draft.username.trim(),
      active: draft.active,
      roles: [...draft.roles] as UserPatch['roles'],
      dev_no_password: draft.devNo,
    })
    users.value = users.value.map((row) =>
      row.id === updated.id ? updated : row,
    )
    seedDrafts([updated])
  } catch (failure) {
    rowError.value = {
      ...rowError.value,
      [user.id]:
        failure instanceof ApiError ? failure.message : 'save request failed',
    }
  } finally {
    savingId.value = null
  }
}

onMounted(() => {
  window.addEventListener('beforeunload', onBeforeUnload)
  void load()
})

onUnmounted(() => window.removeEventListener('beforeunload', onBeforeUnload))

async function remove(user: User): Promise<void> {
  if (!window.confirm(`Delete ${user.username}?`)) return
  savingId.value = user.id
  rowError.value = { ...rowError.value, [user.id]: '' }
  try {
    await deleteUser(user.id)
    users.value = users.value.filter((row) => row.id !== user.id)
    delete drafts[user.id]
  } catch (failure) {
    rowError.value = {
      ...rowError.value,
      [user.id]:
        failure instanceof ApiError ? failure.message : 'delete request failed',
    }
  } finally {
    savingId.value = null
  }
}
</script>

<template>
  <section>
    <h1 style="margin-top: 0">Admin</h1>

    <p v-if="!isAdmin" class="muted" data-testid="admin-forbidden">
      Admin role required. <RouterLink to="/">Back to overview</RouterLink>
    </p>

    <template v-else>
      <p class="muted">
        Staff accounts and the fixed role matrix. The API enforces the same
        admin gate.
      </p>

      <section class="card" data-testid="admin-permissions">
        <h2 style="margin-top: 0">Role permissions</h2>
        <p class="muted">Rendered from the backend role matrix.</p>
        <p
          v-if="permissionsError"
          class="error-text"
          role="alert"
          data-testid="admin-permissions-error"
        >
          {{ permissionsError }}
        </p>
        <div v-for="entry in permissions" :key="entry.role">
          <h3>{{ entry.role.replaceAll('_', ' ') }}</h3>
          <ul>
            <li v-for="feature in entry.features" :key="feature">
              {{ feature }}
            </li>
          </ul>
        </div>
      </section>

      <section class="card">
        <h2 style="margin-top: 0">Create user</h2>
        <form @submit.prevent="create">
          <p>
            <label>
              Username
              <input v-model="newUser.username" type="text" name="username" />
            </label>
          </p>
          <p>
            <label>
              Email (login allowlist)
              <input v-model="newUser.email" type="email" name="email" />
            </label>
          </p>
          <fieldset style="border: 0; padding: 0">
            <legend class="muted">Roles</legend>
            <label v-for="role in ROLES" :key="role" style="margin-right: 1rem">
              <input
                type="checkbox"
                :value="role"
                :checked="newUser.roles.includes(role)"
                @change="toggleRole(newUser.roles, role)"
              />
              {{ role.replaceAll('_', ' ') }}
            </label>
          </fieldset>
          <p>
            <label>
              <input v-model="newUser.active" type="checkbox" />
              Active
            </label>
          </p>
          <p v-if="createError" class="error-text" role="alert">
            {{ createError }}
          </p>
          <p v-if="createMessage" class="notice" role="status">
            {{ createMessage }}
          </p>
          <button
            type="submit"
            class="primary"
            :disabled="creating || !newUser.username.trim()"
          >
            {{ creating ? 'Creating…' : 'Create user' }}
          </button>
        </form>
      </section>

      <p v-if="loading" role="status">Loading users…</p>
      <p v-else-if="error" class="error-text" role="alert" data-testid="admin-error">
        {{ error }} <button type="button" @click="load">Retry</button>
      </p>
      <p v-else-if="users.length === 0" class="muted">No users stored.</p>
      <template v-else>
        <p class="muted">
          <label>
            <input
              v-model="showInactive"
              type="checkbox"
              data-testid="admin-show-inactive"
            />
            Show inactive
          </label>
        </p>
        <p v-if="visibleUsers.length === 0" class="muted">
          No active accounts.
        </p>
        <table v-else class="data" data-testid="admin-users">
        <thead>
          <tr>
            <th>User</th>
            <th>Email</th>
            <th>Roles</th>
            <th>Active</th>
            <th>dev</th>
            <th>Last login</th>
            <th>Save</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="user in visibleUsers" :key="user.id">
            <td>
              <label>
                <span class="muted">Username</span>
                <input
                  v-if="drafts[user.id]"
                  v-model="drafts[user.id]!.username"
                  type="text"
                  data-testid="admin-username"
                />
              </label>
              <span v-if="user.dev_no_password" class="badge check-warn">dev</span>
              <span
                v-if="dirtyIds.has(user.id)"
                class="badge check-warn"
                data-testid="admin-dirty"
              >
                unsaved
              </span>
            </td>
            <td>
              <span data-testid="admin-email">{{ user.email ?? '—' }}</span>
            </td>
            <td>
              <span
                v-for="role in ROLES"
                :key="role"
                style="display: block; white-space: nowrap"
              >
                <label>
                  <input
                    type="checkbox"
                    :value="role"
                    :checked="drafts[user.id]?.roles.includes(role) ?? false"
                    @change="
                      drafts[user.id] &&
                        toggleRole(drafts[user.id]!.roles, role)
                    "
                  />
                  {{ role.replaceAll('_', ' ') }}
                </label>
              </span>
            </td>
            <td>
              <label>
                <input
                  v-if="drafts[user.id]"
                  v-model="drafts[user.id]!.active"
                  type="checkbox"
                  data-testid="admin-active-toggle"
                />
                active
              </label>
            </td>
            <td>
              <label title="Dev accounts can sign in without a password">
                <input
                  v-if="drafts[user.id]"
                  v-model="drafts[user.id]!.devNo"
                  type="checkbox"
                  data-testid="admin-dev-toggle"
                />
                dev
              </label>
              <span class="muted" style="display: block; font-size: 0.8em">
                no-password sign-in
              </span>
            </td>
            <td data-testid="admin-last-login">{{ lastLogin(user) }}</td>
            <td>
              <button
                type="button"
                :disabled="
                  savingId === user.id || !drafts[user.id]?.username.trim()
                "
                @click="save(user)"
              >
                {{ savingId === user.id ? 'Saving…' : 'Save' }}
              </button>
              <button
                v-if="!user.active"
                type="button"
                class="danger"
                data-testid="admin-delete"
                :disabled="savingId === user.id"
                @click="remove(user)"
              >
                Delete
              </button>
              <p v-if="rowError[user.id]" class="error-text" role="alert">
                {{ rowError[user.id] }}
              </p>
            </td>
          </tr>
        </tbody>
        </table>
      </template>
    </template>
  </section>
</template>
