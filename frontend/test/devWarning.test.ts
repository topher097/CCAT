import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import DevWarningModal from '../src/components/DevWarningModal.vue'
import { fetchEnvironment, shouldWarn } from '../src/api/environment'

describe('DevWarningModal', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('renders the warning and closes on acknowledge', async () => {
    const wrapper = mount(DevWarningModal, { props: { open: true } })
    const modal = wrapper.get('[data-testid="dev-warning"]')
    expect(modal.text()).toContain('Development environment')
    expect(modal.text()).toContain('do not propagate to production')
    await wrapper.get('[data-testid="dev-warning-ack"]').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('renders nothing while closed', () => {
    const wrapper = mount(DevWarningModal, { props: { open: false } })
    expect(wrapper.find('[data-testid="dev-warning"]').exists()).toBe(false)
  })
})

describe('environment lookup', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('reports the lane from the API', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(JSON.stringify({ environment: 'development' }), {
          status: 200,
        }),
      ),
    )
    expect(await fetchEnvironment()).toBe('development')
    expect(shouldWarn('development')).toBe(true)
  })

  it('treats production and lookup failures as no warning', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{"status":"ok"}', { status: 200 })),
    )
    expect(await fetchEnvironment()).toBe(null)
    expect(shouldWarn('production')).toBe(false)
    expect(shouldWarn(null)).toBe(false)
    // The endpoint may not exist on an older release: no crash, no warning.
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{"detail":"Not Found"}', { status: 404 })),
    )
    expect(await fetchEnvironment()).toBe(null)
  })
})
