/** Task 19 API client. */
import { ALL_CHECKS, type CheckKind, type CheckToggles } from './checks'
import type { Direction } from './version'

const API_BASE: string =
  (import.meta.env?.VITE_API_BASE as string | undefined)?.replace(/\/$/, '') ?? ''

export interface RepoInfo {
  id: string
  path: string
  main_branch: string
  head: string
  libraries: string[]
}

export interface VersionsResponse {
  dep: string
  versions: string[]
  cached: boolean
  index: string
}

export interface SelectionConfirmation {
  dep: string
  from_version: string
  to_version: string
  direction: Direction
}

export interface RunCreateRequest {
  repo_id: string
  dep: string
  to_version: string
  from_version: string
  direction: Direction
  confirm_direction: true
  confirmation: SelectionConfirmation
  toggles: CheckToggles
  add_tests?: boolean
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${url}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!resp.ok) {
    let detail = `${resp.status}`
    try {
      const body = (await resp.json()) as { detail?: unknown }
      if (body && body.detail != null) detail = String(body.detail)
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }
  return (await resp.json()) as T
}

export async function inspectRepo(path: string): Promise<RepoInfo> {
  return req<RepoInfo>('/repos/inspect', { method: 'POST', body: JSON.stringify({ path }) })
}

export async function listAvailableChecks(repoId: string): Promise<CheckKind[]> {
  const r = await req<{ repo_id: string; available_checks: string[] }>(`/repos/${repoId}/checks`)
  return r.available_checks.filter((c): c is CheckKind =>
    (ALL_CHECKS as string[]).includes(c),
  )
}

export async function listLibraries(repoId: string): Promise<string[]> {
  const r = await req<{ repo_id: string; libraries: string[] }>(`/repos/${repoId}/libraries`)
  return r.libraries
}

export async function listVersions(dep: string): Promise<string[]> {
  const r = await req<VersionsResponse>(`/libraries/${encodeURIComponent(dep)}/versions`)
  return r.versions
}

export async function currentVersion(repoId: string, dep: string): Promise<string> {
  const r = await req<{ current: string }>(
    `/libraries/${encodeURIComponent(dep)}/current?repo_id=${encodeURIComponent(repoId)}`,
  )
  return r.current
}

export async function startRun(body: RunCreateRequest): Promise<{ run_id: string; status?: string }> {
  return req('/runs', { method: 'POST', body: JSON.stringify(body) })
}
