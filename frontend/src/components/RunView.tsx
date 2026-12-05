import { useCallback, useEffect, useRef, useState } from 'react'
import {
  approveGate,
  cancelRun,
  connectEvents,
  downloadPatch,
  getEvidence,
  getRun,
  listArtifacts,
  resolvePreExisting,
  type ArtifactsResponse,
  type Evidence,
  type GateDecision,
  type PreExistingDecision,
  type RunStatus,
} from '../lib/api'

/** Gate kinds; pre-existing is a separate modal (Q11), not one of the two gates. */
const GATE1 = 'gate1'
const GATE2 = 'gate2'
const PRE_EXISTING = 'pre_existing'

type GateKind = typeof GATE1 | typeof GATE2

interface PendingGate {
  gate: GateKind
  kind: string
  payload: Record<string, unknown>
}

interface PendingPreExisting {
  preExisting: unknown[]
  count: number
  message: string
}

const TERMINAL: RunStatus[] = ['success', 'success-with-warnings', 'needs-manual-review', 'cancelled', 'error']

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' ? (v as Record<string, unknown>) : {}
}

/** Persistent warning label — always shown, never dismissible, never hidden. */
export function WarningLabel() {
  return (
    <p className="warning-label" role="note" aria-label="warning" data-testid="warning-label">
      <strong>Persistent warning:</strong> automated migration; existing tests are byte-identical and not
      modified; pre-existing failures are not counted as regressions but are not hidden; unresolved/dynamic
      usages count as gaps; <code>needs-manual-review</code> means manual review is required. Never silent.
    </p>
  )
}

function GateModal({
  title,
  kind,
  payload,
  onDecision,
}: {
  title: string
  kind: string
  payload: Record<string, unknown>
  onDecision: (d: GateDecision) => void
}) {
  const message = typeof payload.message === 'string' ? payload.message : ''
  return (
    <div className="modal-backdrop" role="presentation">
      <div className="modal" role="dialog" aria-modal="true" aria-label={title}>
        <h2>{title}</h2>
        <p className="hint">{kind}</p>
        {message && <p>{message}</p>}
        <WarningLabel />
        <div className="modal-actions">
          <button type="button" onClick={() => onDecision('reject')}>
            Reject
          </button>
          <button type="button" className="primary" onClick={() => onDecision('approve')}>
            Approve
          </button>
        </div>
      </div>
    </div>
  )
}

function PreExistingModal({
  info,
  onDecision,
}: {
  info: PendingPreExisting
  onDecision: (d: PreExistingDecision) => void
}) {
  return (
    <div className="modal-backdrop" role="presentation">
      <div className="modal" role="dialog" aria-modal="true" aria-label="Pre-existing failures">
        <h2>Pre-existing failures on clean baseline</h2>
        <p>
          {info.count} pre-existing failure(s) on the original <code>main</code>. These are{' '}
          <strong>not counted as regressions</strong> and are <strong>not hidden</strong>.
        </p>
        <p className="hint">{info.message}</p>
        <WarningLabel />
        {info.preExisting.length > 0 && (
          <ul className="pre-existing-list">
            {info.preExisting.map((f, i) => {
              const r = asRecord(f)
              const label =
                (typeof r.root_cause === 'string' && r.root_cause) ||
                (typeof r.check === 'string' && r.check) ||
                (typeof r.location === 'string' && r.location) ||
                `failure ${i + 1}`
              return <li key={i}>{String(label)}</li>
            })}
          </ul>
        )}
        <div className="modal-actions">
          <button type="button" onClick={() => onDecision('abort')}>
            Abort
          </button>
          <button type="button" className="primary" onClick={() => onDecision('proceed')}>
            Proceed
          </button>
        </div>
        <p className="hint">abort → cancelled / proceed → continue</p>
      </div>
    </div>
  )
}

function EvidenceList({ evidence }: { evidence: Evidence[] }) {
  if (evidence.length === 0) return <p className="hint">No per-change evidence recorded.</p>
  return (
    <ul className="evidence-list">
      {evidence.map((e, i) => (
        <li key={i} className="evidence-item">
          <strong>{e.breaking_change}</strong>
          <div className="hint">
            {e.usage.file}:{e.usage.line} <code>{e.usage.symbol}</code> ({e.usage.kind}, confidence {e.confidence};
            usage {e.usage.confidence}
            {e.usage.unresolved ? ', unresolved' : ''})
          </div>
          {e.usage.snippet && (
            <div className="hint">
              usage snippet: <code>{e.usage.snippet}</code>
            </div>
          )}
          <div>
            <code>{e.before_after}</code>
          </div>
          <div className="hint">why safe: {e.why_safe}</div>
          <div className="hint">verification: {e.verification_result}</div>
          {e.tests_added.length > 0 && <div className="hint">tests added: {e.tests_added.join(', ')}</div>}
          <div className="hint">
            citation: {e.citation.url_or_path} ({e.citation.kind}, {e.citation.version}
            {e.citation.accessed_at ? `, accessed ${e.citation.accessed_at}` : ''})
          </div>
          {e.citation.snippet && <div className="hint">citation snippet: {e.citation.snippet}</div>}
        </li>
      ))}
    </ul>
  )
}

export interface RunViewProps {
  runId: string
}

/** Task 21 run view: live SSE, gates, pre-existing modal, warning, evidence, patch. */
export function RunView({ runId }: RunViewProps) {
  const [events, setEvents] = useState<{ kind: string; data: unknown }[]>([])
  const [status, setStatus] = useState<RunStatus | null>(null)
  const [pendingGate, setPendingGate] = useState<PendingGate | null>(null)
  const [pendingPreExisting, setPendingPreExisting] = useState<PendingPreExisting | null>(null)
  const [evidence, setEvidence] = useState<Evidence[]>([])
  const [artifacts, setArtifacts] = useState<ArtifactsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const mounted = useRef(true)
  const closeEvents = useRef<(() => void) | null>(null)

  const refreshEvidence = useCallback(async () => {
    try {
      const ev = await getEvidence(runId)
      if (mounted.current) setEvidence(ev)
    } catch (e) {
      // non-silent: surface, but absence of evidence isn't a crash
      if (mounted.current) setNotice(`evidence unavailable: ${e instanceof Error ? e.message : String(e)}`)
    }
    try {
      const arts = await listArtifacts(runId)
      if (mounted.current) setArtifacts(arts)
    } catch (e) {
      // no silent anything: surface artifacts listing failure (patch still non-silent on click)
      if (mounted.current) setNotice(`artifacts listing failed: ${e instanceof Error ? e.message : String(e)}`)
    }
  }, [runId])

  const onEvent = useCallback(
    (kind: string, data: unknown) => {
      setEvents((prev) => [...prev, { kind, data }].slice(-200))
      const d = asRecord(data)
      if (kind === 'gate.requested') {
        const gate = typeof d.gate === 'string' ? d.gate : ''
        const payload = asRecord(d.payload ?? d)
        if (gate === PRE_EXISTING) {
          const list = Array.isArray(payload.pre_existing) ? payload.pre_existing : []
          setPendingPreExisting({
            preExisting: list,
            count: typeof payload.count === 'number' ? payload.count : list.length,
            message: typeof payload.message === 'string' ? payload.message : '',
          })
        } else if (gate === GATE1 || gate === GATE2) {
          setPendingGate({ gate, kind: typeof payload.kind === 'string' ? payload.kind : gate, payload })
        }
      } else if (kind === 'gate.resumed' || kind === 'pre-existing.resumed') {
        setPendingGate(null)
        setPendingPreExisting(null)
      } else if (kind === 'run.completed') {
        const s = typeof d.status === 'string' ? (d.status as RunStatus) : null
        setStatus(s)
        setPendingGate(null)
        setPendingPreExisting(null)
        void refreshEvidence()
        closeEvents.current?.() // terminal: stop SSE
      } else if (kind === 'run.cancelled') {
        setStatus('cancelled')
        setPendingGate(null)
        setPendingPreExisting(null)
        closeEvents.current?.()
      } else if (kind === 'run.error') {
        setStatus('error')
        setError(typeof d.error === 'string' ? d.error : 'run error')
        setPendingGate(null)
        setPendingPreExisting(null)
        closeEvents.current?.()
      } else if (kind === 'needs_manual_review') {
        setStatus('needs-manual-review')
      } else if (kind === 'sse.error') {
        // no silent anything: live SSE transport issue surfaced
        setNotice(typeof d.message === 'string' ? d.message : 'SSE transport error; live progress may be stale')
      }
    },
    [refreshEvidence],
  )

  useEffect(() => {
    mounted.current = true
    // sync current status once (non-silent)
    getRun(runId)
      .then((r) => {
        if (mounted.current && r.status) {
          setStatus(r.status)
          if (TERMINAL.includes(r.status)) void refreshEvidence()
        }
      })
      .catch((e) => {
        if (mounted.current) setError(e instanceof Error ? e.message : String(e))
      })
    const close = connectEvents(runId, onEvent)
    closeEvents.current = close
    return () => {
      mounted.current = false
      close()
      closeEvents.current = null
    }
  }, [runId, onEvent, refreshEvidence])

  const onGateDecision = useCallback(
    async (gate: GateKind, decision: GateDecision) => {
      setError(null)
      try {
        await approveGate(runId, gate, decision)
        setPendingGate(null)
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e))
      }
    },
    [runId],
  )

  const onPreExisting = useCallback(
    async (decision: PreExistingDecision) => {
      setError(null)
      try {
        await resolvePreExisting(runId, decision)
        setPendingPreExisting(null)
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e))
      }
    },
    [runId],
  )

  const onCancel = useCallback(async () => {
    setError(null)
    try {
      await cancelRun(runId, 'cancelled by user')
      setStatus('cancelled')
      setPendingGate(null)
      setPendingPreExisting(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [runId])

  const onDownloadPatch = useCallback(async () => {
    setError(null)
    try {
      await downloadPatch(runId)
      setNotice('patch download started')
    } catch (e) {
      setError(`patch download failed: ${e instanceof Error ? e.message : String(e)}`)
    }
  }, [runId])

  const terminal = status != null && TERMINAL.includes(status)

  return (
    <section className="panel run-view" aria-label="Run view">
      <h2>Run {runId}</h2>
      <WarningLabel />

      <p aria-label="Run status">
        Status: <strong data-testid="run-status">{status ?? 'in-progress'}</strong>
      </p>
      {status === 'needs-manual-review' && (
        <p className="error" role="alert">
          needs-manual-review: verification could not confirm safety; manual review required. Not success.
        </p>
      )}
      {status === 'cancelled' && <p role="status">Run cancelled.</p>}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {notice && <p role="status">{notice}</p>}

      <div className="row">
        <button type="button" onClick={onCancel} disabled={terminal} aria-label="Cancel run">
          Cancel run
        </button>
        <button type="button" className="primary" onClick={onDownloadPatch} aria-label="Download patch">
          Download patch
        </button>
      </div>

      <section aria-label="Live progress">
        <h3>Progress</h3>
        <ol className="events">
          {events.map((e, i) => (
            <li key={i}>
              <code>{e.kind}</code>
            </li>
          ))}
        </ol>
      </section>

      <section aria-label="Per-change evidence">
        <h3>Per-change evidence</h3>
        <EvidenceList evidence={evidence} />
      </section>

      {artifacts && (artifacts.artifacts?.length ?? 0) > 0 && (
        <section aria-label="Artifacts">
          <h3>Artifacts</h3>
          <ul>
            {(artifacts.artifacts ?? []).map((a) => (
              <li key={a.name}>
                <code>{a.name}</code> ({a.size} bytes)
              </li>
            ))}
          </ul>
        </section>
      )}

      {pendingGate && (
        <GateModal
          title={pendingGate.gate === GATE1 ? 'Pre-migration report' : 'Post-patch verification'}
          kind={pendingGate.kind}
          payload={pendingGate.payload}
          onDecision={(d) => void onGateDecision(pendingGate.gate, d)}
        />
      )}

      {pendingPreExisting && <PreExistingModal info={pendingPreExisting} onDecision={(d) => void onPreExisting(d)} />}
    </section>
  )
}

export default RunView
