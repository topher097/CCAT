import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises } from '@vue/test-utils'

import GiftTrackingModal from '../src/views/GiftTrackingModal.vue'
import GiftTrackingView from '../src/views/GiftTrackingView.vue'
import { useSessionStore } from '../src/stores/session'
import {
  bodyOf,
  headersOf,
  jsonResponse,
  mockRoutes,
  mountRouted,
} from './helpers'

beforeEach(() => setActivePinia(createPinia()))

const ROW = {
  family_id: 7,
  primary_first_name: 'Jane',
  primary_last_name: 'Doe',
  primary_email: 'jane@example.com',
  primary_phone: '9065550100',
  secondary_name: 'John Doe',
  secondary_email: 'john@example.com',
  secondary_phone: '9065550101',
  pickup_location: 'Hancock',
  sponsor_ids: [3, 4],
  assigned_angel_ids: ['A1', 'A2'],
  assigned_angels: [
    { angel_id: 'A1', dropped_off: true },
    { angel_id: 'A2', dropped_off: false },
  ],
  num_children: 2,
  calls: [
    {
      id: 1,
      contact: 'primary',
      date: '2026-12-01',
      time: '10:00',
      created_by: 'cmendres',
      created_at: '2026-12-01T10:00:00+00:00',
    },
  ],
  pickup_date: '2026-12-18',
  pickup_time: '14:30',
  id_confirmation: false,
  email_status: 'valid',
  secondary_email_status: 'invalid',
  phone_status: 'valid',
  phone_secondary_status: null,
  row_version: 2,
  last_updated_by: 'cmendres',
  last_updated_at: '2026-12-01T10:00:00+00:00',
  status: 'audited',
  ignore: false,
}

const DETAIL = {
  family: ROW,
  children: [
    {
      zite_record_id: 'c1',
      first_name: 'Kid',
      dob: '2018-05-10',
      age_at_xmas: 8,
      angel_id: 'A1',
      assigned_sponsor_id: 3,
      assigned_sponsor_name: 'Acme',
      dropped_off_date: null,
      dropped_off_time: null,
      ready_date: null,
      ready_time: null,
      row_version: 0,
    },
  ],
}

/** Install the session identity and season the page needs. */
function setSession(roles: string[]): void {
  const session = useSessionStore()
  session.me = {
    authenticated: true,
    username: 'viewer',
    roles,
    csrf_token: 'csrf',
  }
  session.season = { id: 1, name: '2026', xmas_date: '2026-12-25' }
}

/** Deep copy so one test's in-place row update cannot leak into the next. */
function copy<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function listResponse(): Response {
  return jsonResponse(200, {
    items: [copy(ROW)],
    total: 1,
    page: 1,
    page_size: 50,
  })
}

function detailResponse(): Response {
  return jsonResponse(200, copy(DETAIL))
}

describe('gift tracking page', () => {
  it('renders the live family columns and the call/pickup values', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/gift-tracking') ? listResponse() : undefined,
    ])
    const { wrapper } = await mountRouted(GiftTrackingView, {
      setup: () => setSession(['read_only']),
    })
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('Jane')
    expect(text).toContain('John Doe')
    expect(text).toContain('Hancock')
    const chips = wrapper.findAll('[data-testid="angel-chip"]')
    expect(chips.map((chip) => chip.text())).toEqual(['A1', 'A2'])
    expect(chips[0]?.classes()).toContain('check-ok')
    expect(chips[1]?.classes()).toContain('check-bad')
    expect(text).toContain('primary 2026-12-01 10:00')
    expect(text).toContain('2026-12-18 14:30')
    expect(text).toContain('email: valid')
    expect(text).toContain('email: invalid')
    const emailField = wrapper.get('[data-testid="gift-field-primary-email"]')
    expect(emailField.text()).toContain('jane@example.com')
    expect(emailField.text()).toContain('email: valid')
    const firstUrl = String(fetchMock.mock.calls[0]?.[0])
    expect(firstUrl).toContain('/api/v1/seasons/2026/gift-tracking')
    expect(firstUrl).toContain('sort=family_id&order=asc')
  })

  it('sorts by the selected column and flips the direction', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/gift-tracking') ? listResponse() : undefined,
    ])
    const { wrapper } = await mountRouted(GiftTrackingView, {
      setup: () => setSession(['read_only']),
    })
    await flushPromises()

    await wrapper.get('select[name="sort"]').setValue('primary_last_name')
    await flushPromises()

    let urls = fetchMock.mock.calls.map(([url]) => String(url))
    expect(urls[urls.length - 1] ?? '').toContain(
      'sort=primary_last_name&order=asc',
    )

    await wrapper.get('[data-testid="gift-sort-order"]').trigger('click')
    await flushPromises()

    urls = fetchMock.mock.calls.map(([url]) => String(url))
    expect(urls[urls.length - 1] ?? '').toContain(
      'sort=primary_last_name&order=desc',
    )
    expect(
      wrapper.get('[data-testid="gift-sort-order"]').text(),
    ).toContain('Descending')
  })

  it('sends the progress filters as done/pending and the boolean filters as true/false', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/gift-tracking') ? listResponse() : undefined,
    ])
    const { wrapper } = await mountRouted(GiftTrackingView, {
      setup: () => setSession(['coordinator']),
    })
    await flushPromises()

    await wrapper.get('select[name="status"]').setValue('audited')
    await wrapper.get('select[name="ignore"]').setValue('yes')
    await wrapper.get('select[name="sponsored"]').setValue('no')
    await wrapper.get('select[name="location"]').setValue('calumet')
    await wrapper.get('select[name="drop_off"]').setValue('done')
    await wrapper.get('select[name="ready"]').setValue('pending')
    await wrapper.get('select[name="pickup"]').setValue('done')
    await flushPromises()

    const urls = fetchMock.mock.calls.map(([url]) => String(url))
    const last = urls[urls.length - 1] ?? ''
    expect(last).toContain('status=audited')
    expect(last).toContain('ignore=true')
    expect(last).toContain('sponsored=false')
    expect(last).toContain('location=calumet')
    expect(last).toContain('drop_off=done')
    expect(last).toContain('ready=pending')
    expect(last).toContain('pickup=done')
  })

  it('toggles ID confirmation with the row version', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (url.includes('/gift-tracking/7') && init.method === 'PATCH') {
          return jsonResponse(200, {
            family: { ...ROW, id_confirmation: true, row_version: 3 },
            children: [],
          })
        }
        if (url.includes('/gift-tracking')) return listResponse()
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(GiftTrackingView, {
      setup: () => setSession(['coordinator']),
    })
    await flushPromises()

    await wrapper.get('input[type="checkbox"]').setValue(true)
    await flushPromises()

    const patch = fetchMock.mock.calls.find(
      ([url, init]) =>
        String(url).includes('/gift-tracking/7') &&
        (init as RequestInit).method === 'PATCH',
    )
    expect(patch).toBeTruthy()
    expect(bodyOf(patch as unknown[])).toEqual({ id_confirmation: true })
    expect(headersOf(patch as unknown[])['If-Match']).toBe('2')
  })
})

describe('gift tracking modal', () => {
  it('shows the read-only disclaimer and hides Save for non-coordinators', async () => {
    mockRoutes([(url) => (url.includes('/gift-tracking/7') ? detailResponse() : undefined)])
    const { wrapper } = await mountRouted(GiftTrackingModal, {
      props: { open: true, familyId: 7 },
      setup: () => setSession(['read_only']),
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="gift-readonly"]').text()).toContain(
      'contact an admin',
    )
    expect(wrapper.find('[data-testid="gift-save"]').exists()).toBe(false)
  })

  it('hides Save for an auditor, who has no gift-tracking write role', async () => {
    mockRoutes([
      (url) => (url.includes('/gift-tracking/7') ? detailResponse() : undefined),
    ])
    const { wrapper } = await mountRouted(GiftTrackingModal, {
      props: { open: true, familyId: 7 },
      setup: () => setSession(['auditor']),
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="gift-readonly"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="gift-save"]').exists()).toBe(false)
    const pickup = wrapper.get('[data-testid="gift-pickup-date"]')
      .element as HTMLInputElement
    expect(pickup.disabled).toBe(true)
  })

  it('labels the primary and secondary contacts and names each call contact', async () => {
    mockRoutes([(url) => (url.includes('/gift-tracking/7') ? detailResponse() : undefined)])
    const { wrapper } = await mountRouted(GiftTrackingModal, {
      props: { open: true, familyId: 7 },
      setup: () => setSession(['coordinator']),
    })
    await flushPromises()

    const primary = wrapper.get('[data-testid="gift-contact-primary"]')
    expect(primary.text()).toContain('Primary contact')
    expect(primary.text()).toContain('Jane Doe')
    expect(primary.text()).toContain('jane@example.com')
    expect(primary.text()).toContain('email: valid')
    expect(primary.text()).toContain('9065550100')

    const secondary = wrapper.get('[data-testid="gift-contact-secondary"]')
    expect(secondary.text()).toContain('Secondary contact')
    expect(secondary.text()).toContain('John Doe')
    expect(secondary.text()).toContain('john@example.com')
    expect(secondary.text()).toContain('email 2: invalid')

    // The family header no longer carries the secondary name.
    const familyLine = wrapper
      .findAll('span.muted')
      .find((node) => node.text().startsWith('Family #'))
    expect(familyLine?.text()).toBe('Family #7')
    expect(wrapper.text()).not.toContain('· John Doe')

    // Existing calls read as the person, not the stored contact token.
    expect(wrapper.text()).toContain('Jane Doe 2026-12-01 10:00')
    expect(wrapper.text()).not.toContain('primary 2026-12-01 10:00')

    const options = wrapper.findAll('select option')
    expect(options.map((option) => option.text())).toEqual([
      'Primary — Jane Doe',
      'Secondary — John Doe',
    ])
    expect(
      options.map((option) => (option.element as HTMLOptionElement).value),
    ).toEqual(['primary', 'secondary'])
  })

  it('saves the family dates, children and staged calls with If-Match', async () => {
    const captured: { body?: Record<string, unknown> } = {}
    const fetchMock = mockRoutes([
      (url, init) => {
        if (url.includes('/gift-tracking/7') && init.method === 'PATCH') {
          captured.body = bodyOf([url, init])
          return jsonResponse(200, DETAIL)
        }
        if (url.includes('/gift-tracking/7')) return detailResponse()
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(GiftTrackingModal, {
      props: { open: true, familyId: 7 },
      setup: () => setSession(['coordinator']),
    })
    await flushPromises()

    await wrapper.get('[data-testid="gift-pickup-date"]').setValue('2026-12-19')
    await wrapper.get('input[aria-label="Kid dropped off date"]').setValue('2026-12-20')
    await wrapper.get('input[name="new_call_date"]').setValue('2026-12-21')
    await wrapper.get('[data-testid="gift-add-call"]').trigger('click')
    await wrapper.get('[data-testid="gift-save"]').trigger('click')
    await flushPromises()

    expect(captured.body).toBeTruthy()
    expect(captured.body?.pickup_date).toBe('2026-12-19')
    expect((captured.body?.new_calls as unknown[]).length).toBe(1)
    const patch = fetchMock.mock.calls.find(
      ([url, init]) =>
        String(url).includes('/gift-tracking/7') &&
        (init as RequestInit).method === 'PATCH',
    )
    expect(headersOf(patch as unknown[])['If-Match']).toBe('2')
  })
})
