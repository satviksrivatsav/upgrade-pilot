/** Tests for `src/lib/api.ts` inspectRepo mono_repo wiring (Task 4). */

import { afterEach, describe, expect, it, vi } from 'vitest'
import { inspectRepo } from './api'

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

const INSPECT = { id: 'repo1', path: '/tmp/mono', branches: ['main'], libraries: ['pydantic'] }

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('inspectRepo mono_repo wiring', () => {
  it('sends mono_repo: true when enabled', async () => {
    const fetchMock = mockFetch([
      { match: (u) => u.endsWith('/repos/inspect'), json: { ...INSPECT, mono_repo: true, sub_repo_path: '/tmp/mono/backend' } },
    ])
    await inspectRepo('/tmp/mono', true)
    const call = fetchMock.mock.calls[0]
    const body = JSON.parse((call[1] as RequestInit).body as string)
    expect(body).toMatchObject({ path: '/tmp/mono', mono_repo: true })
  })

  it('defaults mono_repo to false', async () => {
    const fetchMock = mockFetch([
      { match: (u) => u.endsWith('/repos/inspect'), json: { ...INSPECT, mono_repo: false, sub_repo_path: '' } },
    ])
    await inspectRepo('/tmp/mono')
    const call = fetchMock.mock.calls[0]
    const body = JSON.parse((call[1] as RequestInit).body as string)
    expect(body).toMatchObject({ path: '/tmp/mono', mono_repo: false })
  })
})
