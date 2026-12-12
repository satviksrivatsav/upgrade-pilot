/** Task 19 API client. */
import { ALL_CHECKS, type CheckKind, type CheckToggles } from './checks'
import type { Direction } from './version'

const API_BASE: string =
  (import.meta.env?.VITE_API_BASE as string | undefined)?.replace(/\/$/, '') ?? 'http://localhost:8000'

export interface RepoInfo {
  id: string
  path: string
  main_branch: string
  head: string
  current_branch: string
  branches: string[]
  libraries: string[]
  /** Whether sub-repo (monorepo) discovery was used. */
  mono_repo?: boolean
  /** Absolute resolved path of the discovered sub-repo (when mono_repo). */
  sub_repo_path?: string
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
  base_branch?: string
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

export async function inspectRepo(
  path: string,
  mono_repo = false
): Promise<RepoInfo> {
  return req<RepoInfo>('/repos/inspect', {
    method: 'POST',
    body: JSON.stringify({ path, mono_repo }),
  })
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

// --- Task 21: run view + SSE + gates + pre-existing + evidence + patch ------

export type RunStatus = 'success' | 'success-with-warnings' | 'needs-manual-review' | 'cancelled' | 'error'

export interface RunEvent {
  id: number
  run_id: string
  kind: string
  payload: unknown
  created_at: string
}

export interface RunRecord {
  run_id: string
  repo_path: string
  dep: string
  from_version: string
  to_version: string
  direction: Direction
  status: RunStatus | null
  error: string | null
}

export interface Citation {
  url_or_path: string
  kind: string
  version: string
  snippet: string
  accessed_at: string
}

export interface Usage {
  file: string
  line: number
  symbol: string
  kind: string
  confidence: string
  unresolved: boolean
  snippet: string
}

export interface Evidence {
  breaking_change: string
  citation: Citation
  usage: Usage
  confidence: string
  before_after: string
  why_safe: string
  tests_added: string[]
  verification_result: string
}

export type GateDecision = 'approve' | 'reject'
export type PreExistingDecision = 'abort' | 'proceed'

export async function getRun(runId: string): Promise<RunRecord> {
  return req<RunRecord>(`/runs/${encodeURIComponent(runId)}`)
}

export async function approveGate(runId: string, gate: string, decision: GateDecision, notes = ''): Promise<unknown> {
  return req(`/runs/${encodeURIComponent(runId)}/approvals`, {
    method: 'POST',
    body: JSON.stringify({ gate, decision, user: 'local', notes }),
  })
}

export async function resolvePreExisting(runId: string, decision: PreExistingDecision, notes = ''): Promise<unknown> {
  return req(`/runs/${encodeURIComponent(runId)}/pre-existing`, {
    method: 'POST',
    body: JSON.stringify({ decision, user: 'local', notes }),
  })
}

export async function cancelRun(runId: string, reason = ''): Promise<unknown> {
  return req(`/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST', body: JSON.stringify({ reason }) })
}

export interface ArtifactsResponse {
  run_id: string
  artifacts_root: string
  artifacts: { name: string; path: string; size: number }[]
  report_path: string | null
  evidence_path: string | null
  patch_path: string | null
  status: string | null
}

export async function listArtifacts(runId: string): Promise<ArtifactsResponse> {
  return req<ArtifactsResponse>(`/runs/${encodeURIComponent(runId)}/artifacts`)
}

export async function getEvidence(runId: string): Promise<Evidence[]> {
  const r = await req<{ run_id: string; evidence: Evidence[] }>(`/runs/${encodeURIComponent(runId)}/evidence`)
  return r.evidence ?? []
}

export async function fetchPatch(runId: string): Promise<string> {
  const resp = await fetch(`${API_BASE}/runs/${encodeURIComponent(runId)}/patch`)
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
  return resp.text()
}

/** Download the reviewable `.patch`; non-silent on error. */
export async function downloadPatch(runId: string, filename = `upgrade-pilot-${runId}.patch`): Promise<void> {
  const text = await fetchPatch(runId)
  const blob = new Blob([text], { type: 'text/x-diff' })
  const url = URL.createObjectURL(blob)
  try {
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
  } finally {
    URL.revokeObjectURL(url)
  }
}

export const SSE_KINDS = [
  'run.created',
  'gate.requested',
  'gate.resumed',
  'pre-existing.resumed',
  'run.completed',
  'run.cancelled',
  'run.error',
  'validate',
  'baseline',
  'research',
  'repo_analysis',
  'impact',
  'sufficient_evidence',
  'request_more_evidence',
  'generate_migration_plan',
  'pre_existing',
  'gate1',
  'gate2',
  'migration',
  'verification',
  'analyze_failures',
  'needs_manual_review',
  'report',
  'cancelled',
  'node',
] as const

/** Connect SSE `follow=true`; returns close(). Events delivered to onEvent. */
export function connectEvents(runId: string, onEvent: (kind: string, data: unknown) => void): () => void {
  if (typeof EventSource === 'undefined') {
    // no SSE in this environment; not silently pretending live progress exists
    onEvent('sse.unavailable', { run_id: runId })
    return () => {}
  }
  const es = new EventSource(`${API_BASE}/runs/${encodeURIComponent(runId)}/events?follow=true`)
  const handler = (kind: string) => (ev: MessageEvent) => {
    let data: unknown
    try {
      data = JSON.parse(ev.data)
    } catch {
      data = ev.data
    }
    onEvent(kind, data)
  }
  const fns = SSE_KINDS.map((k) => {
    const fn = handler(k)
    es.addEventListener(k, fn as EventListener)
    return [k, fn] as const
  })
  es.onmessage = handler('message') as (ev: MessageEvent) => void
  // no silent anything: surface transport errors to the run view
  es.onerror = () => onEvent('sse.error', { run_id: runId, message: 'SSE transport error; live progress may be stale' })
  return () => {
    for (const [k, fn] of fns) es.removeEventListener(k, fn as EventListener)
    es.close()
  }
}
