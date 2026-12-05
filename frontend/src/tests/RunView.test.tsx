import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RunView } from '../components/RunView'

afterEach(cleanup)

// --- EventSource stub (jsdom has none; SSE is tested via emitted events) ---
type Listener = (ev: { data: string }) => void

class FakeEventSource {
  static instances: FakeEventSource[] = []
  url: string
  closed = false
  listeners = new Map<string, Listener[]>()
  onmessage: Listener | null = null
  onerror: (() => void) | null = null

  constructor(url: string) {
    this.url = url
    FakeEventSource.instances.push(this)
  }

  addEventListener(type: string, cb: Listener) {
    const arr = this.listeners.get(type) ?? []
    arr.push(cb)
    this.listeners.set(type, arr)
  }

  removeEventListener() {}

  close() {
    this.closed = true
  }

  emit(type: string, data: unknown) {
    const payload = { data: JSON.stringify(data) }
    for (const cb of this.listeners.get(type) ?? []) cb(payload)
    if (type === 'message') this.onmessage?.(payload)
  }
}

interface MockRoute {
  match: (url: string, init?: RequestInit) => boolean
  json?: unknown
  text?: string
  ok?: boolean
}

function mockFetch(routes: MockRoute[] = []) {
  const fn = vi.fn((url: string, init?: RequestInit) => {
    const route = routes.find((r) => r.match(url, init))
    if (!route) {
      return Promise.resolve({
        ok: false,
        status: 404,
        json: async () => ({ detail: `no mock for ${url}` }),
        text: async () => '',
      } as Response)
    }
    return Promise.resolve({
      ok: route.ok ?? true,
      status: route.ok === false ? 400 : 200,
      json: async () => route.json,
      text: async () => route.text ?? JSON.stringify(route.json ?? ''),
    } as Response)
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

const RUN = {
  run_id: 'r1',
  repo_path: '/tmp/x',
  dep: 'pydantic',
  from_version: '1.0.0',
  to_version: '2.0.0',
  direction: 'upgrade',
  status: null,
  error: null,
}

const EVIDENCE = [
  {
    breaking_change: 'removed parse_obj',
    citation: { url_or_path: 'https://example/c', kind: 'changelog', version: '2.0.0', snippet: 'removed', accessed_at: '2026-01-01T00:00:00Z' },
    usage: { file: 'app.py', line: 3, symbol: 'parse_obj', kind: 'call', confidence: 'high', unresolved: false, snippet: 'parse_obj(' },
    confidence: 'high',
    before_after: 'parse_obj -> model_validate',
    why_safe: 'drop-in',
    tests_added: ['test_new.py'],
    verification_result: 'passed',
  },
]

function lastSSE(): FakeEventSource {
  const s = FakeEventSource.instances.at(-1)
  if (!s) throw new Error('no EventSource created')
  return s
}

beforeEach(() => {
  vi.unstubAllGlobals()
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

describe('RunView', () => {
  it('opens SSE with follow=true and shows live progress', async () => {
    mockFetch([{ match: (u) => u.includes('/runs/r1') && !u.includes('/events'), json: RUN }])
    render(<RunView runId="r1" />)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    expect(lastSSE().url).toContain('/runs/r1/events')
    expect(lastSSE().url).toContain('follow=true')
    lastSSE().emit('verification', { node: 'verification' })
    await screen.findByText(/verification/i)
  })

  it('always shows a persistent warning label', async () => {
    mockFetch([{ match: (u) => u.includes('/runs/r1'), json: RUN }])
    render(<RunView runId="r1" />)
    expect(screen.getByRole('note', { name: /warning/i })).toBeTruthy()
    expect(screen.getByText(/persistent warning/i)).toBeTruthy()
  })

  it('gate1 pre-migration modal approve -> POST approvals approve', async () => {
    const fetchMock = mockFetch([
      { match: (u) => u.includes('/runs/r1') && !u.includes('approvals'), json: RUN },
      { match: (u, i) => u.includes('/approvals') && i?.method === 'POST', json: { decision: 'approve' } },
    ])
    render(<RunView runId="r1" />)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    lastSSE().emit('gate.requested', { gate: 'gate1', payload: { gate: 'gate1', kind: 'pre-migration-report' } })
    const dlg = await screen.findByRole('dialog', { name: /pre-migration/i })
    expect(dlg).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /approve/i }))
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) => String(u).includes('/approvals'))
      expect(call).toBeTruthy()
    })
    const call = fetchMock.mock.calls.find(([u]) => String(u).includes('/approvals'))!
    expect(String(call[0])).toContain('/runs/r1/approvals')
    const body = JSON.parse((call[1] as RequestInit).body as string)
    expect(body.gate).toBe('gate1')
    expect(body.decision).toBe('approve')
  })

  it('gate2 post-patch modal reject -> POST approvals reject', async () => {
    const fetchMock = mockFetch([
      { match: (u) => u.includes('/runs/r1') && !u.includes('approvals'), json: RUN },
      { match: (u, i) => u.includes('/approvals') && i?.method === 'POST', json: { decision: 'reject' } },
    ])
    render(<RunView runId="r1" />)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    lastSSE().emit('gate.requested', { gate: 'gate2', payload: { gate: 'gate2', kind: 'post-patch' } })
    await screen.findByRole('dialog', { name: /post-patch/i })
    fireEvent.click(screen.getByRole('button', { name: /reject/i }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/approvals'))).toBe(true))
    const call = fetchMock.mock.calls.find(([u]) => String(u).includes('/approvals'))!
    const body = JSON.parse((call[1] as RequestInit).body as string)
    expect(body.gate).toBe('gate2')
    expect(body.decision).toBe('reject')
  })

  it('pre-existing-failures modal lists failures; abort -> cancelled; proceed -> continue', async () => {
    const fetchMock = mockFetch([
      { match: (u) => u.includes('/runs/r1') && !u.includes('pre-existing'), json: RUN },
      { match: (u, i) => u.includes('/pre-existing') && i?.method === 'POST', json: { decision: 'abort' } },
    ])
    render(<RunView runId="r1" />)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    lastSSE().emit('gate.requested', {
      gate: 'pre_existing',
      payload: { gate: 'pre_existing', kind: 'pre-existing-failures', count: 1, pre_existing: [{ check: 'pytest', root_cause: 'flaky baseline' }], options: ['abort', 'proceed'], persistent_warning: true },
    })
    const dlg = await screen.findByRole('dialog', { name: /pre-existing/i })
    expect(dlg.textContent).toMatch(/flaky baseline/i)
    fireEvent.click(screen.getByRole('button', { name: /abort/i }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/pre-existing'))).toBe(true))
    const call = fetchMock.mock.calls.find(([u]) => String(u).includes('/pre-existing'))!
    expect(JSON.parse((call[1] as RequestInit).body as string).decision).toBe('abort')
  })

  it('pre-existing proceed -> POST decision proceed', async () => {
    const fetchMock = mockFetch([
      { match: (u) => u.includes('/runs/r1') && !u.includes('pre-existing'), json: RUN },
      { match: (u, i) => u.includes('/pre-existing') && i?.method === 'POST', json: { decision: 'proceed' } },
    ])
    render(<RunView runId="r1" />)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    lastSSE().emit('gate.requested', { gate: 'pre_existing', payload: { gate: 'pre_existing', pre_existing: [], count: 0 } })
    await screen.findByRole('dialog', { name: /pre-existing/i })
    fireEvent.click(screen.getByRole('button', { name: /proceed/i }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/pre-existing'))).toBe(true))
    const call = fetchMock.mock.calls.find(([u]) => String(u).includes('/pre-existing'))!
    expect(JSON.parse((call[1] as RequestInit).body as string).decision).toBe('proceed')
  })

  it('shows needs-manual-review status and persistent label', async () => {
    mockFetch([{ match: (u) => u.includes('/runs/r1'), json: RUN }])
    render(<RunView runId="r1" />)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    lastSSE().emit('run.completed', { status: 'needs-manual-review' })
    await screen.findByText(/needs-manual-review/i)
  })

  it('renders per-change evidence', async () => {
    mockFetch([
      { match: (u) => u.includes('/runs/r1/evidence'), json: { run_id: 'r1', evidence: EVIDENCE } },
      { match: (u) => u.includes('/runs/r1'), json: { ...RUN, status: 'success' } },
    ])
    render(<RunView runId="r1" />)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    lastSSE().emit('run.completed', { status: 'success' })
    await screen.findByText(/removed parse_obj/i)
    expect(screen.getByText(/parse_obj -> model_validate/i)).toBeTruthy()
    expect(screen.getByText(/drop-in/i)).toBeTruthy()
  })

  it('downloads the patch', async () => {
    const fetchMock = mockFetch([
      { match: (u) => u.includes('/runs/r1') && !u.includes('/patch'), json: { ...RUN, status: 'success' } },
      { match: (u) => u.includes('/runs/r1/patch'), text: 'diff --git a/x b/x\n', json: '' },
    ])
    render(<RunView runId="r1" />)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    lastSSE().emit('run.completed', { status: 'success' })
    const btn = await screen.findByRole('button', { name: /download patch/i })
    // stub object URLs for jsdom
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() })
    fireEvent.click(btn)
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/runs/r1/patch'))).toBe(true))
  })

  it('cancel -> POST /cancel', async () => {
    const fetchMock = mockFetch([
      { match: (u) => u.includes('/runs/r1') && !u.includes('cancel'), json: RUN },
      { match: (u, i) => u.includes('/cancel') && i?.method === 'POST', json: { status: 'cancelled' } },
    ])
    render(<RunView runId="r1" />)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    fireEvent.click(screen.getByRole('button', { name: /cancel run/i }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/cancel'))).toBe(true))
  })
})
