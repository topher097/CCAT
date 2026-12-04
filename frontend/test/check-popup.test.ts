import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises } from '@vue/test-utils'

import CheckInfoPopup from '../src/components/CheckInfoPopup.vue'
import { useSessionStore } from '../src/stores/session'
import { jsonResponse, mockRoutes, mountRouted } from './helpers'

const EMAIL_CHECK = {
  source_sheet: 'family_submissions',
  zite_record_id: 'rec_f1',
  field: 'primary_email',
  email: 'fam@example.com',
  status: 'valid',
  sub_status: '',
  did_you_mean: '',
  response_json: '{"status": "valid"}',
  checked_at: '2026-01-01T00:00:00+00:00',
}

const PHONE_CHECK = {
  source_sheet: 'family_submissions',
  zite_record_id: 'rec_f1',
  field: 'phone',
  phone: '(906) 555-9876',
  status: 'valid',
  validation_errors: '',
  line_type: 'mobile',
  caller_name: 'JANE DOE',
  line_status: 'active',
  response_json: '{}',
  checked_at: '2026-01-01T00:00:00+00:00',
}

beforeEach(() => setActivePinia(createPinia()))

describe('check info popup', () => {
  it('renders the row check info and provider payload when opened', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/diagnostics/checks/family/1')
          ? jsonResponse(200, {
              email: [EMAIL_CHECK],
              address: [],
              phone: [PHONE_CHECK],
            })
          : undefined,
    ])
    const { wrapper } = await mountRouted(CheckInfoPopup, {
      path: '/registry/families/1',
      props: { open: true, entity: 'family', entityKey: '1' },
      setup: () => {
        useSessionStore().season = {
          id: 1,
          name: '2026',
          xmas_date: '2026-12-25',
        }
      },
    })
    await flushPromises()

    const popup = wrapper.get('[data-testid="checks-popup"]')
    expect(popup.text()).toContain('Email (ZeroBounce)')
    expect(popup.text()).toContain('fam@example.com')
    expect(popup.text()).toContain('Phone (Twilio)')
    expect(popup.text()).toContain('JANE DOE')
    expect(popup.text()).toContain('active')
    expect(popup.text()).toContain('No checks recorded')
    // The full provider payload is one click away.
    expect(popup.text()).toContain('Provider response')
    expect(
      fetchMock.mock.calls.some(([url]) =>
        String(url).includes('include_payload=true'),
      ),
    ).toBe(true)
  })

  it('does not request anything while closed', async () => {
    const fetchMock = mockRoutes([])
    await mountRouted(CheckInfoPopup, {
      path: '/registry/families/1',
      props: { open: false, entity: 'family', entityKey: '1' },
      setup: () => {
        useSessionStore().season = {
          id: 1,
          name: '2026',
          xmas_date: '2026-12-25',
        }
      },
    })
    await flushPromises()
    expect(fetchMock.mock.calls).toHaveLength(0)
  })
})
