import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { useSettingsStore } from '../src/stores/settings'
import { bodyOf, jsonResponse, mockRoutes } from './helpers'

const CONFIG = {
  path: 'config/ccat_2026.json',
  config: {
    season: '2026',
    vocabularies: { sponsor_affiliation: ['Individual', 'Organization'] },
    tables: {
      sponsor: { columns: { email: { type: 'email' }, name: { type: 'name' } } },
    },
  },
  row_version: 3,
}

/** GET the loaded tree; PUT echoes it back with the next row_version. */
function configRoutes(): ReturnType<typeof mockRoutes> {
  return mockRoutes([
    (url, init) => {
      if (!url.endsWith('/api/v1/config') || init.method !== 'PUT') {
        return undefined
      }
      const body = bodyOf([url, init]) as {
        config: Record<string, unknown>
        row_version: number
      }
      return jsonResponse(200, {
        path: null,
        config: body.config,
        row_version: body.row_version + 1,
      })
    },
    (url, init) =>
      url.endsWith('/api/v1/config') && init.method === 'GET'
        ? jsonResponse(200, CONFIG)
        : undefined,
  ])
}

function puts(fetchMock: ReturnType<typeof mockRoutes>) {
  return fetchMock.mock.calls.filter(
    (entry) =>
      String(entry[0]).endsWith('/api/v1/config') &&
      String((entry[1] as RequestInit).method) === 'PUT',
  )
}

beforeEach(() => setActivePinia(createPinia()))

describe('settings store', () => {
  it('loads the configuration tree and starts clean', async () => {
    configRoutes()
    const store = useSettingsStore()

    await store.load()

    expect(store.filePath).toBe(CONFIG.path)
    expect(store.rowVersion).toBe(3)
    expect(store.draft).toEqual(CONFIG.config)
    expect(store.dirty).toBe(false)
  })

  it('tolerates a missing path and row_version', async () => {
    mockRoutes([
      (url, init) =>
        url.endsWith('/api/v1/config') && init.method === 'GET'
          ? jsonResponse(200, { config: CONFIG.config })
          : undefined,
    ])
    const store = useSettingsStore()

    await store.load()

    expect(store.filePath).toBeNull()
    expect(store.rowVersion).toBeNull()
    expect(store.draft).toEqual(CONFIG.config)
  })

  it('sends row_version back and adopts the new one', async () => {
    const fetchMock = configRoutes()
    const store = useSettingsStore()
    await store.load()

    store.setValue(['season'], '2027')
    expect(store.dirty).toBe(true)

    await store.save()

    const [call] = puts(fetchMock)
    expect(bodyOf(call)).toMatchObject({
      config: { season: '2027' },
      row_version: 3,
    })
    expect(store.rowVersion).toBe(4)
    expect(store.dirty).toBe(false)
  })

  it('keeps the draft and adopts the server tree on a stale save', async () => {
    const serverTree = {
      ...CONFIG.config,
      season: '2028',
      vocabularies: { sponsor_affiliation: ['Individual'] },
    }
    let saves = 0
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.endsWith('/api/v1/config') || init.method !== 'PUT') {
          return undefined
        }
        saves += 1
        if (saves === 1) {
          return jsonResponse(409, {
            detail: {
              code: 'stale_version',
              message: 'Settings were changed by someone else',
              config: serverTree,
              row_version: 5,
              errors: [],
            },
          })
        }
        const body = bodyOf([url, init]) as {
          config: Record<string, unknown>
          row_version: number
        }
        return jsonResponse(200, {
          path: null,
          config: body.config,
          row_version: body.row_version + 1,
        })
      },
      (url, init) =>
        url.endsWith('/api/v1/config') && init.method === 'GET'
          ? jsonResponse(200, CONFIG)
          : undefined,
    ])
    const store = useSettingsStore()
    await store.load()

    store.setValue(['season'], '2027')
    await store.save()

    expect(store.error).toContain('changed on the server')
    expect(store.saved).toEqual(serverTree)
    expect(store.rowVersion).toBe(5)
    expect(store.draft).toMatchObject({ season: '2027' })
    expect(store.dirty).toBe(true)

    // Reapply: the kept draft saves over the winner's tree, no reload.
    await store.save()

    const [, retry] = puts(fetchMock)
    expect(bodyOf(retry)).toMatchObject({
      config: { season: '2027' },
      row_version: 5,
    })
    expect(store.rowVersion).toBe(6)
    expect(store.error).toBeNull()
    expect(store.dirty).toBe(false)
  })

  it('adds and removes list items', async () => {
    configRoutes()
    const store = useSettingsStore()
    await store.load()

    store.appendItem(['vocabularies', 'sponsor_affiliation'], 'Walmart')
    expect(store.draft).toMatchObject({
      vocabularies: { sponsor_affiliation: ['Individual', 'Organization', 'Walmart'] },
    })

    store.removeNode(['vocabularies', 'sponsor_affiliation', '0'])
    expect(store.draft).toMatchObject({
      vocabularies: { sponsor_affiliation: ['Organization', 'Walmart'] },
    })
  })

  it('adds and renames map entries without reordering the keys', async () => {
    configRoutes()
    const store = useSettingsStore()
    await store.load()

    store.addEntry(['vocabularies'], 'child_gender', ['Male'])
    store.renameKey(['vocabularies', 'child_gender'], 'child_sex')

    expect(Object.keys(store.draft!.vocabularies as object)).toEqual([
      'sponsor_affiliation',
      'child_sex',
    ])
  })

  it('reports contract violations by path', async () => {
    mockRoutes([
      (url, init) =>
        url.endsWith('/api/v1/config') && init.method === 'PUT'
          ? jsonResponse(422, {
              detail: {
                code: 'invalid_config',
                message: 'Configuration is invalid',
                errors: [
                  { path: 'api.port', message: 'Input should be an integer' },
                ],
              },
            })
          : undefined,
      (url, init) =>
        url.endsWith('/api/v1/config') && init.method === 'GET'
          ? jsonResponse(200, CONFIG)
          : undefined,
    ])
    const store = useSettingsStore()
    await store.load()

    await store.save()

    expect(store.error).toBe('Configuration is invalid')
    expect(store.errorAt(['api', 'port'])).toBe('Input should be an integer')
    expect(store.errorAt(['api', 'host'])).toBeUndefined()
  })

  it('discards the edits back to the loaded tree', async () => {
    configRoutes()
    const store = useSettingsStore()
    await store.load()

    store.setValue(['season'], '2027')
    store.discard()

    expect(store.draft).toEqual(CONFIG.config)
    expect(store.dirty).toBe(false)
  })
})
