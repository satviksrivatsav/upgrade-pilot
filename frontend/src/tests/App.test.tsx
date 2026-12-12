import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'

afterEach(cleanup)

interface MockRoute {
  match: (url: string, init?: RequestInit) => boolean
  json: unknown
  ok?: boolean
}

function mockFetch(routes: MockRoute[]) {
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
      text: async () => JSON.stringify(route.json),
    } as Response)
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

const REPO = { id: 'repo1', path: '/tmp/x', main_branch: 'main', current_branch: 'main', branches: ['main', 'dev'], head: 'abc', libraries: ['pydantic', 'httpx'] }

function baseRoutes(extra: MockRoute[] = []): MockRoute[] {
  return [
    { match: (u) => u.includes('/repos/inspect'), json: REPO },
    { match: (u) => u.includes('/libraries') && u.endsWith('/libraries'), json: { repo_id: 'repo1', libraries: ['pydantic', 'httpx'] } },
    { match: (u) => u.includes('/libraries/pydantic/current'), json: { dep: 'pydantic', repo_id: 'repo1', current: '1.0.0' } },
    { match: (u) => u.includes('/libraries/pydantic/versions'), json: { dep: 'pydantic', versions: ['1.0.0', '1.1.0', '2.0.0'], cached: false, index: '' } },
    { match: (u) => u.includes('/libraries/httpx/current'), json: { dep: 'httpx', repo_id: 'repo1', current: '0.1.0' } },
    { match: (u) => u.includes('/libraries/httpx/versions'), json: { dep: 'httpx', versions: ['0.1.0', '0.2.0'], cached: false, index: '' } },
    ...extra,
  ]
}

async function inspectRepo() {
  fireEvent.change(screen.getByLabelText(/repo path/i), { target: { value: '/tmp/x' } })
  fireEvent.click(screen.getByRole('button', { name: /inspect/i }))
  await screen.findByText(/uv project/i)
}

async function selectLibrary(name: string) {
  const select = screen.getByLabelText(/library/i) as HTMLSelectElement
  fireEvent.change(select, { target: { value: name } })
  await waitFor(() => expect((screen.getByLabelText(/target/i) as HTMLSelectElement).value).not.toBe(''))
}

beforeEach(() => {
  vi.unstubAllGlobals()
})

describe('App repo picker + version selection', () => {
  it('inspects a repo path and shows libraries', async () => {
    mockFetch(baseRoutes())
    render(<App />)
    await inspectRepo()
    const lib = screen.getByLabelText(/library/i) as HTMLSelectElement
    expect(Array.from(lib.options).map((o) => o.value)).toContain('pydantic')
    expect(Array.from(lib.options).map((o) => o.value)).toContain('httpx')
  })

  it('auto-shows current version after picking a library', async () => {
    mockFetch(baseRoutes())
    render(<App />)
    await inspectRepo()
    // base branch selectable (never hardcoded)
    const base = screen.getByLabelText(/base branch/i) as HTMLSelectElement
    expect(Array.from(base.options).map((o) => o.value)).toContain('main')
    expect(Array.from(base.options).map((o) => o.value)).toContain('dev')
    expect(base.value).toBe('main')
    await selectLibrary('pydantic')
    await screen.findByLabelText(/current version/i)
    expect(screen.getByLabelText(/current version/i).textContent).toMatch(/1\.0\.0/)
  })

  it('offers fetched target versions plus a manual option', async () => {
    mockFetch(baseRoutes())
    render(<App />)
    await inspectRepo()
    await selectLibrary('pydantic')
    const target = screen.getByLabelText(/target/i) as HTMLSelectElement
    const values = Array.from(target.options).map((o) => o.value)
    expect(values).toContain('2.0.0')
    expect(values).toContain('__manual__')
  })

  it('shows a manual entry field when manual is chosen and validates it', async () => {
    mockFetch(baseRoutes())
    render(<App />)
    await inspectRepo()
    await selectLibrary('pydantic')
    const target = screen.getByLabelText(/target/i) as HTMLSelectElement
    fireEvent.change(target, { target: { value: '__manual__' } })
    const manual = screen.getByLabelText(/manual/i) as HTMLInputElement
    fireEvent.change(manual, { target: { value: '' } })
    expect((screen.getByRole('button', { name: /review/i }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.change(manual, { target: { value: '9.9.9' } })
    expect((screen.getByRole('button', { name: /review/i }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('renders add-tests toggle and conditional check toggles', async () => {
    mockFetch(
      baseRoutes([
        { match: (u) => u.includes('/repos/repo1/checks'), json: { repo_id: 'repo1', available_checks: ['pytest', 'typecheck', 'static', 'lint', 'format'] } },
      ]),
    )
    render(<App />)
    await inspectRepo()
    await selectLibrary('pydantic')
    expect(screen.getByLabelText(/add tests/i)).toBeTruthy()
    expect(screen.getByLabelText(/^pytest$/i)).toBeTruthy()
    expect(screen.getByLabelText(/typecheck/i)).toBeTruthy()
    expect(screen.getByLabelText(/lint/i)).toBeTruthy()
  })

  it('shows conditional check toggles only for detected tools', async () => {
    mockFetch(
      baseRoutes([
        { match: (u) => u.includes('/repos/repo1/checks'), json: { repo_id: 'repo1', available_checks: ['pytest', 'lint'] } },
      ]),
    )
    render(<App />)
    await inspectRepo()
    await selectLibrary('pydantic')
    await screen.findByLabelText(/^pytest$/i)
    expect(screen.getByLabelText(/^lint$/i)).toBeTruthy()
    expect(screen.queryByLabelText(/^typecheck$/i)).toBeNull()
    expect(screen.queryByLabelText(/^format$/i)).toBeNull()
    expect(screen.getByLabelText(/add tests/i)).toBeTruthy()
  })

  it('opens confirmation modal labeling upgrade, then POSTs /runs on confirm', async () => {
    const fetchMock = mockFetch(
      baseRoutes([
        {
          match: (u, init) => u.endsWith('/runs') && init?.method === 'POST',
          json: { run_id: 'r1', status: 'queued' },
        },
      ]),
    )
    render(<App />)
    await inspectRepo()
    await selectLibrary('pydantic')
    const target = screen.getByLabelText(/target/i) as HTMLSelectElement
    fireEvent.change(target, { target: { value: '2.0.0' } })
    fireEvent.click(screen.getByRole('button', { name: /review/i }))
    // modal
    await screen.findByRole('dialog')
    fireEvent.click(screen.getByRole('button', { name: /confirm upgrade/i }))
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([u, init]) => typeof u === 'string' && u.endsWith('/runs') && (init as RequestInit)?.method === 'POST',
      )
      expect(call).toBeTruthy()
    })
    const postCall = fetchMock.mock.calls.find(
      ([u, init]) => typeof u === 'string' && u.endsWith('/runs') && (init as RequestInit)?.method === 'POST',
    )!
    const body = JSON.parse((postCall[1] as RequestInit).body as string)
    expect(body.confirm_direction).toBe(true)
    expect(body.dep).toBe('pydantic')
    expect(body.to_version).toBe('2.0.0')
    expect(body.from_version).toBe('1.0.0')
    expect(body.direction).toBe('upgrade')
    expect(body.confirmation).toMatchObject({ dep: 'pydantic', from_version: '1.0.0', to_version: '2.0.0', direction: 'upgrade' })
    expect(body.toggles).toBeTruthy()
    expect(body.base_branch).toBe('main')
  })

  it('labels a downgrade in the modal for an older target', async () => {
    mockFetch(baseRoutes())
    render(<App />)
    await inspectRepo()
    await selectLibrary('pydantic')
    // pick a current higher than target by switching repo current... target 1.0.0 equals current; choose older via manual
    const target = screen.getByLabelText(/target/i) as HTMLSelectElement
    fireEvent.change(target, { target: { value: '__manual__' } })
    fireEvent.change(screen.getByLabelText(/manual/i), { target: { value: '0.5.0' } })
    fireEvent.click(screen.getByRole('button', { name: /review/i }))
    await screen.findByRole('dialog')
    expect(screen.getByRole('button', { name: /confirm downgrade/i })).toBeTruthy()
  })

  it('mono toggle sends mono_repo: true and shows the sub-repo hint', async () => {
    const fetchMock = mockFetch([
      {
        match: (u) => u.includes('/repos/inspect'),
        json: { ...REPO, mono_repo: true, sub_repo_path: '/tmp/x/backend' },
      },
    ])
    render(<App />)
    // toggle Mono repo on
    fireEvent.click(screen.getByLabelText(/mono repo/i))
    await inspectRepo()
    const call = fetchMock.mock.calls.find(
      ([u]) => typeof u === 'string' && u.includes('/repos/inspect'),
    )
    expect(call).toBeTruthy()
    const body = JSON.parse((call![1] as RequestInit).body as string)
    expect(body.mono_repo).toBe(true)
    expect(screen.getByText(/using sub-repo:/i)).toBeTruthy()
    expect(screen.getByText('/tmp/x/backend')).toBeTruthy()
  })

  it('mono toggle off sends mono_repo: false by default', async () => {
    const fetchMock = mockFetch([
      {
        match: (u) => u.includes('/repos/inspect'),
        json: { ...REPO, mono_repo: false, sub_repo_path: '' },
      },
    ])
    render(<App />)
    await inspectRepo()
    const call = fetchMock.mock.calls.find(
      ([u]) => typeof u === 'string' && u.includes('/repos/inspect'),
    )
    expect(call).toBeTruthy()
    const body = JSON.parse((call![1] as RequestInit).body as string)
    expect(body.mono_repo).toBe(false)
  })
})
