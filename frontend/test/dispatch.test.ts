import { beforeEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import type {
  DispatchChildListView,
  DispatchDraft,
  DispatchListView,
  DispatchRow,
} from '../src/api/dispatch'
import DispatchView from '../src/views/DispatchView.vue'
import { useJobPopup } from '../src/composables/useJobPopup'
import { useSessionStore } from '../src/stores/session'
import {
  bodyOf,
  headersOf,
  jsonResponse,
  mockRoutes,
  mountRouted,
} from './helpers'

const JOB = {
  id: 11,
  job_type: 'generate',
  status: 'queued',
  requester: 'admin',
  attempt: 0,
  cancel_requested: false,
}

function withSeason(admin = true): void {
  const session = useSessionStore()
  session.season = { id: 1, name: '2026', xmas_date: '2026-12-25' }
  session.me = {
    username: 'coordinator',
    roles: [admin ? 'admin' : 'coordinator'],
    csrf_token: 'csrf',
  }
}

function sponsor(overrides: Partial<DispatchRow> = {}): DispatchRow {
  return {
    sponsor_id: 7,
    display_name: 'Ada Lovelace',
    first_name: 'Ada',
    last_name: 'Lovelace',
    organization_name: 'Analytical Engines',
    sponsor_type: 'Business',
    email: 'ada@example.org',
    physical_packet: false,
    num_children: 2,
    assigned_count: 2,
    assigned_angel_ids: ['1A', '1B'],
    sheets_ready_count: 2,
    sheets_total: 2,
    missing_sheet_angel_ids: [],
    packet_status: 'ready',
    packet_pdf_artifact_id: 90,
    packet_created_at: '2026-11-20T10:00:00Z',
    instruction_pdf_artifact_id: 91,
    attachments: [],
    email_status: 'draft_ready',
    email_sent_at: null,
    email_error: null,
    draft_version: 1,
    draft_subject: 'Your sponsor packet',
    packets_dispatched: false,
    packets_dispatched_at: null,
    sponsor_row_version: 3,
    duplicate_recipient_sponsor_ids: [],
    blockers: [],
    ...overrides,
  }
}

function listView(rows: DispatchRow[] = [sponsor()]): DispatchListView {
  return {
    season: '2026',
    mail_configured: true,
    can_send: true,
    totals: {
      sponsors: rows.length,
      assigned_children: 2,
      sheets_ready: 2,
      sheets_missing: 1,
      packets_ready: 1,
      packets_missing: 1,
      dispatched: 0,
    },
    rows,
  }
}

function childrenView(): DispatchChildListView {
  return {
    rows: [
      {
        zite_record_id: 'child-1',
        angel_id: '1A',
        family_id: 1,
        sponsor_id: 7,
        generated_info_sheet: true,
        sheet_artifact_id: 88,
      },
    ],
  }
}

function draft(overrides: Partial<DispatchDraft> = {}): DispatchDraft {
  return {
    sponsor_id: 7,
    version: 1,
    subject: 'Your sponsor packet',
    body_html: '<html><body><strong>Thank you</strong></body></html>',
    note: '',
    to_email: 'ada@example.org',
    from_email: 'angeltree@example.org',
    bcc_emails: ['archive@example.org'],
    attachments: [
      {
        artifact_id: 90,
        role: 'packet_pdf',
        filename: 'ada-packet.pdf',
        content_type: 'application/pdf',
        size_bytes: 4096,
        sha256: 'abc',
      },
    ],
    build_id: 'build-1',
    email_status: 'draft_ready',
    email_error: null,
    blockers: [],
    ...overrides,
  }
}

function sendResult(state: 'sent' | 'failed' | 'unknown') {
  return {
    sponsor_id: 7,
    state,
    attempt_id: 'attempt-1',
    message_id: state === 'sent' ? 'message-1' : '',
    draft_version: 2,
    sent_at: state === 'sent' ? '2026-11-22T10:00:00Z' : null,
    error: state === 'failed' ? 'Mailbox refused the recipient' : null,
  }
}

function baseRoutes(
  list: DispatchListView = listView(),
  loadedDraft: DispatchDraft = draft(),
  children: DispatchChildListView | null = childrenView(),
) {
  return [
    (url: string, init: RequestInit) =>
      children &&
      url.endsWith('/seasons/2026/dispatch/children') &&
      (init.method ?? 'GET') === 'GET'
        ? jsonResponse(200, children)
        : undefined,
    (url: string, init: RequestInit) =>
      url.endsWith('/seasons/2026/dispatch') && (init.method ?? 'GET') === 'GET'
        ? jsonResponse(200, list)
        : undefined,
    (url: string, init: RequestInit) =>
      url.endsWith('/seasons/2026/jobs') && (init.method ?? 'GET') === 'GET'
        ? jsonResponse(200, [])
        : undefined,
    (url: string, init: RequestInit) =>
      url.endsWith('/sponsors/7/draft') && (init.method ?? 'GET') === 'GET'
        ? jsonResponse(200, loadedDraft)
        : undefined,
  ]
}

async function mountDispatch(
  admin = true,
  list = listView(),
  handlers: Parameters<typeof mockRoutes>[0] = baseRoutes(list),
  path = '/dispatch',
) {
  const fetchMock = mockRoutes(handlers)
  const mounted = await mountRouted(DispatchView, {
    path,
    setup: () => withSeason(admin),
  })
  await flushPromises()
  return { ...mounted, fetchMock }
}

async function openDraft(wrapper: Awaited<ReturnType<typeof mountDispatch>>['wrapper']) {
  await wrapper.get('[data-testid="draft-send"]').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  setActivePinia(createPinia())
  useJobPopup().closeJob()
  expect(useJobPopup().jobId.value).toBe(null)
})

describe('dispatch work list and generation', () => {
  it('renders one row per sponsor and explains blockers in text', async () => {
    const rows = [
      sponsor(),
      sponsor({
        sponsor_id: 8,
        display_name: 'Grace Hopper',
        first_name: 'Grace',
        last_name: 'Hopper',
        email: null,
        assigned_count: 1,
        assigned_angel_ids: ['2A'],
        sheets_ready_count: 0,
        sheets_total: 1,
        missing_sheet_angel_ids: ['2A'],
        packet_status: 'missing',
        email_status: 'not_drafted',
        blockers: ['no_email', 'missing_sheets'],
      }),
    ]
    const { wrapper } = await mountDispatch(true, listView(rows))

    expect(wrapper.findAll('[data-testid="dispatch-row"]')).toHaveLength(2)
    const blockers = wrapper
      .get('[data-sponsor-id="8"]')
      .get('[data-testid="dispatch-blockers"]')
    expect(blockers.text()).toContain('No email on file')
    expect(blockers.text()).toContain('Child sheets missing')
    expect(wrapper.get('[data-sponsor-id="8"]').text()).toContain('Missing: 2A')
  })

  it('focuses a sponsor from the route query, including dispatched sponsors', async () => {
    const rows = [
      sponsor({ packets_dispatched: true }),
      sponsor({
        sponsor_id: 42,
        display_name: 'Grace Hopper',
        packets_dispatched: true,
      }),
    ]
    const { wrapper } = await mountDispatch(
      true,
      listView(rows),
      baseRoutes(listView(rows)),
      '/dispatch?sponsor=42',
    )

    const visibleRows = wrapper.findAll('[data-testid="dispatch-row"]')
    expect(visibleRows).toHaveLength(1)
    expect(visibleRows[0]!.attributes('data-sponsor-id')).toBe('42')
    expect(visibleRows[0]!.attributes('data-focused')).toBe('true')
  })

  it('marks a ready packet dispatched with the sponsor version and reloads the list', async () => {
    let dispatched = false
    let listRequests = 0
    const handlers = [
      (url: string, init: RequestInit) => {
        if (
          url.endsWith('/seasons/2026/dispatch') &&
          (init.method ?? 'GET') === 'GET'
        ) {
          listRequests += 1
          return jsonResponse(
            200,
            listView([sponsor({ packets_dispatched: dispatched })]),
          )
        }
        if (
          url.endsWith('/manual-match/dispatch') &&
          init.method === 'POST'
        ) {
          dispatched = true
          return jsonResponse(200, sponsor({ packets_dispatched: true }))
        }
        return undefined
      },
      ...baseRoutes(),
    ]
    const { wrapper, fetchMock } = await mountDispatch(true, listView(), handlers)
    const allSponsors = wrapper
      .findAll('button.chip')
      .find((button) => button.text() === 'All sponsors')!
    await allSponsors.trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="mark-dispatched"]').trigger('click')
    await flushPromises()

    const posts = fetchMock.mock.calls.filter(
      (call) =>
        String(call[0]).endsWith('/manual-match/dispatch') &&
        (call[1] as RequestInit).method === 'POST',
    )
    expect(posts).toHaveLength(1)
    expect(bodyOf(posts[0]!)).toEqual({
      sponsor_id: 7,
      expected_versions: { 'sponsor:7': 3 },
    })
    expect(listRequests).toBeGreaterThan(1)
    expect(wrapper.get('[data-testid="send-notice"]').text()).toBe(
      'Sponsor #7 marked dispatched.',
    )
    expect(wrapper.get('[data-testid="dispatch-row"]').text()).toContain(
      'Dispatched',
    )
  })

  it('disables Mark dispatched when child slots are unfilled', async () => {
    const row = sponsor({ blockers: ['slots_not_filled'] })
    const { wrapper } = await mountDispatch(true, listView([row]))

    const action = wrapper.get('[data-testid="mark-dispatched"]')
    expect(action.attributes('disabled')).toBeDefined()
    expect(action.attributes('title')).toContain('Fill all child slots')
  })

  it('shows the server error when marking dispatched is refused', async () => {
    const { wrapper } = await mountDispatch(true, listView(), [
      ...baseRoutes(),
      (url, init) =>
        url.endsWith('/manual-match/dispatch') && init.method === 'POST'
          ? jsonResponse(409, {
              detail: {
                code: 'stale_version',
                message: 'Sponsor #7 changed; refresh and try again.',
              },
            })
          : undefined,
    ])

    await wrapper.get('[data-testid="mark-dispatched"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="dispatch-action-error"]').text()).toBe(
      'Sponsor #7 changed; refresh and try again.',
    )
  })

  it('enqueues generate jobs with sheet, packet, and overwrite options', async () => {
    const fetchMock = mockRoutes([
      ...baseRoutes(),
      (url, init) =>
        url.endsWith('/seasons/2026/jobs') && init.method === 'POST'
          ? jsonResponse(202, JOB)
          : undefined,
    ])
    const { wrapper, router } = await mountRouted(DispatchView, {
      path: '/dispatch',
      setup: () => withSeason(),
    })
    await flushPromises()

    await wrapper.get('[data-testid="generate-sheets"]').trigger('click')
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()
    expect(useJobPopup().jobId.value).toBe(11)
    expect(router.currentRoute.value.path).toBe('/dispatch')
    await wrapper.get('input[name="overwrite"]').setValue(true)
    await wrapper.get('[data-testid="generate-both"]').trigger('click')
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    const posts = fetchMock.mock.calls.filter(
      (call) =>
        String(call[0]).endsWith('/seasons/2026/jobs') &&
        (call[1] as RequestInit).method === 'POST',
    )
    expect(bodyOf(posts[0]!)).toEqual({
      job_type: 'generate',
      options: { only: 'sheets', overwrite: false },
    })
    expect(bodyOf(posts[1]!)).toEqual({
      job_type: 'generate',
      options: { only: 'both', overwrite: true },
    })
  })

  it('hides the mark-dispatched action from a user without the coordinator role', async () => {
    mockRoutes(baseRoutes())
    const { wrapper } = await mountRouted(DispatchView, {
      path: '/dispatch',
      setup: () => {
        const session = useSessionStore()
        session.season = { id: 1, name: '2026', xmas_date: '2026-12-25' }
        session.me = {
          username: 'auditor',
          roles: ['auditor'],
          csrf_token: 'csrf',
        }
      },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="mark-dispatched"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="generation-bar"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="generate-packet"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="regenerate-packet"]').exists()).toBe(false)
  })

  it('enqueues a one-child sheet job from the collapsed controls', async () => {
    const fetchMock = mockRoutes([
      ...baseRoutes(),
      (url, init) =>
        url.endsWith('/seasons/2026/jobs') && init.method === 'POST'
          ? jsonResponse(202, JOB)
          : undefined,
    ])
    const { wrapper } = await mountRouted(DispatchView, {
      path: '/dispatch',
      setup: () => withSeason(),
    })
    await flushPromises()

    await wrapper.get('input[name="child_id"]').setValue('child-42')
    await wrapper.get('[data-testid="generate-child"]').trigger('click')
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) =>
        String(call[0]).endsWith('/seasons/2026/jobs') &&
        (call[1] as RequestInit).method === 'POST',
    )
    expect(bodyOf(post!)).toEqual({
      job_type: 'generate',
      options: { child: 'child-42', only: 'sheets', overwrite: false },
    })
  })
})

describe('undo dispatch', () => {
  async function showAll(
    wrapper: Awaited<ReturnType<typeof mountDispatch>>['wrapper'],
  ): Promise<void> {
    const all = wrapper
      .findAll('button.chip')
      .find((button) => button.text() === 'All sponsors')!
    await all.trigger('click')
    await flushPromises()
  }

  it('offers Undo dispatch only on dispatched rows', async () => {
    const rows = [sponsor({ packets_dispatched: true }), sponsor({ sponsor_id: 8 })]
    const { wrapper } = await mountDispatch(true, listView(rows))
    await showAll(wrapper)

    expect(
      wrapper.get('[data-sponsor-id="7"]').find('[data-testid="undo-dispatch"]').exists(),
    ).toBe(true)
    expect(
      wrapper.get('[data-sponsor-id="8"]').find('[data-testid="undo-dispatch"]').exists(),
    ).toBe(false)
  })

  it('hides Undo dispatch from a coordinator', async () => {
    const { wrapper } = await mountDispatch(
      false,
      listView([sponsor({ packets_dispatched: true })]),
    )
    await showAll(wrapper)

    expect(wrapper.find('[data-testid="undo-dispatch"]').exists()).toBe(false)
  })

  it('confirms, resends the sponsor version, and refetches after undispatch', async () => {
    let dispatched = true
    let listRequests = 0
    const handlers = [
      (url: string, init: RequestInit) => {
        if (
          url.endsWith('/seasons/2026/dispatch') &&
          (init.method ?? 'GET') === 'GET'
        ) {
          listRequests += 1
          return jsonResponse(
            200,
            listView([sponsor({ packets_dispatched: dispatched })]),
          )
        }
        if (
          url.endsWith('/manual-match/undispatch') &&
          init.method === 'POST'
        ) {
          dispatched = false
          return jsonResponse(200, sponsor({ packets_dispatched: false }))
        }
        return undefined
      },
      ...baseRoutes(),
    ]
    const { wrapper, fetchMock } = await mountDispatch(true, listView(), handlers)
    await showAll(wrapper)

    await wrapper.get('[data-testid="undo-dispatch"]').trigger('click')
    expect(wrapper.get('[data-testid="confirm"]').text()).toBe('Undo dispatch')
    expect(wrapper.text()).toContain('already dispatched')
    expect(wrapper.text()).toContain('email has gone out')

    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    const posts = fetchMock.mock.calls.filter(
      (call) =>
        String(call[0]).endsWith('/manual-match/undispatch') &&
        (call[1] as RequestInit).method === 'POST',
    )
    expect(posts).toHaveLength(1)
    expect(bodyOf(posts[0]!)).toEqual({
      sponsor_id: 7,
      expected_versions: { 'sponsor:7': 3 },
    })
    expect(listRequests).toBeGreaterThan(1)
    expect(wrapper.get('[data-testid="send-notice"]').text()).toBe(
      'Sponsor #7 dispatch rescinded. Re-send the packet after changes.',
    )
    expect(wrapper.find('[data-testid="undo-dispatch"]').exists()).toBe(false)
  })

  it.each([409, 412])('surfaces a %i refusal without changing the row', async (status) => {
    const message =
      status === 409
        ? 'A packet email send is in progress; try again later.'
        : 'Sponsor #7 changed; refresh and try again.'
    const { wrapper } = await mountDispatch(
      true,
      listView([sponsor({ packets_dispatched: true })]),
      [
        (url, init) =>
          url.endsWith('/manual-match/undispatch') && init.method === 'POST'
            ? jsonResponse(status, {
                detail: { code: 'refused', message },
              })
            : undefined,
        ...baseRoutes(listView([sponsor({ packets_dispatched: true })])),
      ],
    )
    await showAll(wrapper)

    await wrapper.get('[data-testid="undo-dispatch"]').trigger('click')
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="dispatch-action-error"]').text()).toBe(message)
    expect(wrapper.find('[data-testid="undo-dispatch"]').exists()).toBe(true)
  })
})

describe('dispatch downloads', () => {
  it('offers sponsor and page ZIPs, child sheets, and packet PDF downloads', async () => {
    const { wrapper } = await mountDispatch()

    expect(wrapper.get('[data-testid="download-sheets-zip"]').attributes('href')).toBe(
      '/api/v1/seasons/2026/dispatch/sheets.zip?sponsor=7',
    )
    expect(
      wrapper.get('[data-testid="download-all-sheets-zip"]').attributes('href'),
    ).toBe('/api/v1/seasons/2026/dispatch/sheets.zip')
    expect(wrapper.get('[data-testid="download-sheet"]').attributes('href')).toBe(
      '/api/v1/artifacts/88/download',
    )
    expect(
      wrapper.get('[data-testid="download-packet-pdf"]').attributes('href'),
    ).toBe('/api/v1/artifacts/90/download')
  })

  it('hides sponsor ZIP and packet links when unavailable', async () => {
    const row = sponsor({
      sheets_ready_count: 0,
      sheets_total: 1,
      missing_sheet_angel_ids: ['1A'],
      packet_pdf_artifact_id: null,
    })
    const { wrapper } = await mountDispatch(true, listView([row]))

    expect(wrapper.find('[data-testid="download-sheets-zip"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="download-all-sheets-zip"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="download-packet-pdf"]').exists()).toBe(false)
  })

  it('keeps dispatch available when child sheets request returns 404', async () => {
    const { wrapper } = await mountDispatch(true, listView(), baseRoutes(listView(), draft(), null))

    expect(wrapper.find('[data-testid="dispatch-table"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="download-sheet"]').exists()).toBe(false)
  })
})

describe('packet PDF popup', () => {
  it('opens the sponsor packet inline in a titled iframe', async () => {
    const { wrapper } = await mountDispatch()

    await wrapper.get('[data-testid="view-packet"]').trigger('click')

    const frame = wrapper.get('.popup-frame iframe')
    expect(frame.attributes('src')).toBe('/api/v1/artifacts/90/download?inline=true')
    expect(frame.attributes('title')).toBe('Sponsor #7 packet — Ada Lovelace')
    expect(wrapper.get('[role="dialog"]').attributes('aria-label')).toBe(
      'Sponsor #7 packet — Ada Lovelace',
    )
  })

  it('hides the packet button when the packet is missing', async () => {
    const row = sponsor({ packet_status: 'missing' })
    const { wrapper } = await mountDispatch(true, listView([row]))

    expect(wrapper.find('[data-testid="view-packet"]').exists()).toBe(false)
  })

  it('closes from the close button', async () => {
    const { wrapper } = await mountDispatch()
    await wrapper.get('[data-testid="view-packet"]').trigger('click')
    await wrapper.get('[data-testid="popup-frame-close"]').trigger('click')

    expect(wrapper.find('.popup-frame').exists()).toBe(false)
  })

  it('closes on Escape', async () => {
    const { wrapper } = await mountDispatch()
    await wrapper.get('[data-testid="view-packet"]').trigger('click')
    await wrapper.get('[role="dialog"]').trigger('keydown', { key: 'Escape' })

    expect(wrapper.find('.popup-frame').exists()).toBe(false)
  })
})

describe('sponsor email popup', () => {
  it('opens with the draft subject, recipient, attachments, and sandboxed body', async () => {
    const { wrapper } = await mountDispatch()
    await openDraft(wrapper)

    expect(
      (wrapper.get('[data-testid="draft-subject"]').element as HTMLInputElement)
        .value,
    ).toBe('Your sponsor packet')
    expect(wrapper.get('[data-testid="draft-recipient"]').text()).toBe(
      'ada@example.org',
    )
    expect(wrapper.get('[data-testid="draft-attachments"]').text()).toContain(
      'ada-packet.pdf',
    )
    expect(wrapper.get('[data-testid="draft-attachments"] a').attributes('href')).toBe(
      '/api/v1/artifacts/90/download',
    )
    const frame = wrapper.get('[data-testid="draft-body"]')
    expect(frame.attributes('sandbox')).toBe('')
    expect(frame.attributes('srcdoc')).toContain('<strong>Thank you</strong>')
  })

  it('saves subject edits with the draft version in If-Match', async () => {
    const { wrapper, fetchMock } = await mountDispatch(true, listView(), [
      ...baseRoutes(),
      (url, init) =>
        url.endsWith('/sponsors/7/draft') && init.method === 'PATCH'
          ? jsonResponse(200, draft({ subject: 'Edited subject', version: 2 }))
          : undefined,
    ])
    await openDraft(wrapper)
    await wrapper.get('[data-testid="draft-subject"]').setValue('Edited subject')
    await wrapper.get('[data-testid="save-draft"]').trigger('click')
    await flushPromises()

    const patch = fetchMock.mock.calls.find(
      (call) =>
        String(call[0]).endsWith('/sponsors/7/draft') &&
        (call[1] as RequestInit).method === 'PATCH',
    )
    expect(patch).toBeDefined()
    expect(bodyOf(patch!)).toEqual({ subject: 'Edited subject', note: '' })
    expect(headersOf(patch!)['If-Match']).toBe('1')
  })

  it('sends the typed subject and note, then closes with a dispatched notice', async () => {
    const { wrapper, fetchMock } = await mountDispatch(true, listView(), [
      ...baseRoutes(),
      (url, init) =>
        url.endsWith('/sponsors/7/send') && init.method === 'POST'
          ? jsonResponse(200, sendResult('sent'))
          : undefined,
    ])
    await openDraft(wrapper)
    await wrapper.get('[data-testid="draft-subject"]').setValue('Packet ready now')
    await wrapper.get('[data-testid="draft-note"]').setValue('Call me with questions')
    await wrapper.get('[data-testid="send-email"]').trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) =>
        String(call[0]).endsWith('/sponsors/7/send') &&
        (call[1] as RequestInit).method === 'POST',
    )
    expect(bodyOf(post!)).toEqual({
      version: 1,
      subject: 'Packet ready now',
      note: 'Call me with questions',
    })
    expect(wrapper.find('[data-testid="sponsor-email-modal"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="send-notice"]').text()).toBe(
      'Sent packet email to Ada Lovelace (ada@example.org). Sponsor #7 is now marked dispatched.',
    )
  })

  it('keeps a refused send open with its error and a Retry send button', async () => {
    mockRoutes([
      ...baseRoutes(),
      (url, init) =>
        url.endsWith('/sponsors/7/send') && init.method === 'POST'
          ? jsonResponse(200, sendResult('failed'))
          : undefined,
    ])
    const { wrapper } = await mountRouted(DispatchView, {
      path: '/dispatch',
      setup: () => withSeason(),
    })
    await flushPromises()
    await openDraft(wrapper)
    await wrapper.get('[data-testid="send-email"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="sponsor-email-modal"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="send-error"]').text()).toContain(
      'Mailbox refused the recipient',
    )
    expect(wrapper.get('[data-testid="send-email"]').text()).toBe('Retry send')
  })

  it('does not offer a retry after an unknown send outcome', async () => {
    mockRoutes([
      ...baseRoutes(),
      (url, init) =>
        url.endsWith('/sponsors/7/send') && init.method === 'POST'
          ? jsonResponse(200, sendResult('unknown'))
          : undefined,
    ])
    const { wrapper } = await mountRouted(DispatchView, {
      path: '/dispatch',
      setup: () => withSeason(),
    })
    await flushPromises()
    await openDraft(wrapper)
    await wrapper.get('[data-testid="send-email"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="send-error"]').text()).toBe(
      'We do not know whether this email was accepted. Check the sent mail before sending again.',
    )
    expect(wrapper.find('[data-testid="send-email"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Retry send')
  })

  it('omits the send action for a user who cannot send', async () => {
    const list = { ...listView(), can_send: false }
    const { wrapper } = await mountDispatch(false, list)

    expect(wrapper.find('[data-testid="draft-send"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="dispatch-row"]').text()).toContain(
      'Sending requires an administrator',
    )
  })
})

describe('physical packet warning', () => {
  it('warns before opening a physical-packet sponsor and continues on confirmation', async () => {
    const list = listView([sponsor({ physical_packet: true })])
    const { wrapper, fetchMock } = await mountDispatch(true, list)

    await wrapper.get('[data-testid="draft-send"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="confirm"]').text()).toBe(
      'Continue to draft',
    )
    expect(wrapper.text()).toContain('flagged for a physical packet')
    expect(wrapper.text()).toContain('Ada Lovelace')
    expect(wrapper.find('[data-testid="sponsor-email-modal"]').exists()).toBe(false)

    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    // The draft window opens exactly as for a sponsor with no physical
    // packet; the confirmation itself sends nothing.
    expect(wrapper.find('[data-testid="sponsor-email-modal"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="draft-recipient"]').text()).toBe(
      'ada@example.org',
    )
    expect(
      fetchMock.mock.calls.some(
        (call) =>
          String(call[0]).endsWith('/sponsors/7/send') &&
          (call[1] as RequestInit).method === 'POST',
      ),
    ).toBe(false)
  })

  it('abandons the send when the warning is cancelled', async () => {
    const list = listView([sponsor({ physical_packet: true })])
    const { wrapper, fetchMock } = await mountDispatch(true, list)

    await wrapper.get('[data-testid="draft-send"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.get('[role="dialog"]')
    await dialog.findAll('button')[0]!.trigger('click') // Cancel

    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="sponsor-email-modal"]').exists()).toBe(false)
    expect(
      fetchMock.mock.calls.some(
        (call) =>
          String(call[0]).includes('/drafts') &&
          (call[1] as RequestInit).method === 'POST',
      ),
    ).toBe(false)
  })

  it('opens without a warning for a sponsor with no physical packet', async () => {
    const { wrapper } = await mountDispatch()

    await wrapper.get('[data-testid="draft-send"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="sponsor-email-modal"]').exists()).toBe(true)
  })

  it('does not warn when a sent sponsor opens its email read-only', async () => {
    const list = listView([
      sponsor({ physical_packet: true, email_status: 'sent' }),
    ])
    const { wrapper } = await mountDispatch(true, list)

    const allChip = wrapper
      .findAll('button')
      .find((button) => button.text().includes('All sponsors'))!
    await allChip.trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="view-email"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="sponsor-email-modal"]').exists()).toBe(true)
  })
})
