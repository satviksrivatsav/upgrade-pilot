import { useCallback, useEffect, useMemo, useState } from 'react'
import './App.css'
import { currentVersion, inspectRepo, listAvailableChecks, listLibraries, listVersions, startRun } from './lib/api'
import type { RepoInfo } from './lib/api'
import { conditionalChecks, type CheckKind, type CheckToggles } from './lib/checks'
import { ConfirmationModal } from './modals/ConfirmationModal'
import { RunView } from './components/RunView'
import { direction as computeDirection, type Direction } from './lib/version'

const MANUAL = '__manual__'
const DEFAULT_CHECKS: Record<CheckKind, boolean> = {
  pytest: true,
  typecheck: true,
  static: true,
  lint: true,
  format: true,
}

/** Manual target validation (backend re-validates on POST /runs). */
function isValidManualTarget(raw: string, current: string): boolean {
  const v = raw.trim()
  if (!v) return false
  if (/\s/.test(v)) return false
  return computeDirection(current, v) !== 'same'
}

function App() {
  const [repoPath, setRepoPath] = useState('')
  const [monoRepo, setMonoRepo] = useState(false)
  const [repoId, setRepoId] = useState<string | null>(null)
  const [repoName, setRepoName] = useState('')
  const [repoInfo, setRepoInfo] = useState<RepoInfo | null>(null)
  const [branches, setBranches] = useState<string[]>([])
  const [baseBranch, setBaseBranch] = useState('')
  const [libraries, setLibraries] = useState<string[]>([])
  const [dep, setDep] = useState('')

  const [current, setCurrent] = useState<string | null>(null)
  const [versions, setVersions] = useState<string[]>([])
  const [targetChoice, setTargetChoice] = useState('')
  const [manualTarget, setManualTarget] = useState('')

  const [availableChecks, setAvailableChecks] = useState<CheckKind[] | null>(null)
  const [checksWarning, setChecksWarning] = useState<string | null>(null)
  const [checks, setChecks] = useState<Record<CheckKind, boolean>>({ ...DEFAULT_CHECKS })
  const [addTests, setAddTests] = useState(false)

  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [showModal, setShowModal] = useState(false)
  const [started, setStarted] = useState<string | null>(null)

  const onInspect = useCallback(async () => {
    setError(null)
    setChecksWarning(null)
    setBusy(true)
    try {
      const info = await inspectRepo(repoPath.trim(), monoRepo)
      setRepoId(info.id)
      setRepoName(info.path)
      setRepoInfo(info)
      const nextBranches = info.branches ?? []
      setBranches(nextBranches)
      setBaseBranch(info.current_branch || info.main_branch || nextBranches[0] || '')
      // library dropdown from GET /repos/{id}/libraries (fall back to inspect list)
      let libs = info.libraries ?? []
      try {
        libs = await listLibraries(info.id)
      } catch (e) {
        // no silent anything: surface, keep inspect-provided list
        setChecksWarning(`library listing failed: ${e instanceof Error ? e.message : String(e)}`)
      }
      setLibraries(libs)
      setDep('')
      setCurrent(null)
      setVersions([])
      setTargetChoice('')
      setManualTarget('')
      // reset + rediscover conditional checks (no silent anything)
      setAvailableChecks(null)
      try {
        setAvailableChecks(await listAvailableChecks(info.id))
      } catch (e) {
        // do NOT silently show all toggles; hide + surface
        setAvailableChecks([])
        setChecksWarning(`check discovery failed: ${e instanceof Error ? e.message : String(e)}`)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      setRepoId(null)
    } finally {
      setBusy(false)
    }
  }, [repoPath, monoRepo])

  // pick library -> auto-fetch current + available target versions
  useEffect(() => {
    if (!repoId || !dep) return
    let cancelled = false
    void (async () => {
      try {
        const [cur, vers] = await Promise.all([currentVersion(repoId, dep), listVersions(dep)])
        if (cancelled) return
        setCurrent(cur)
        setVersions(vers)
        // default target: newest version that isn't current
        const pick = vers.filter((v) => v !== cur).at(-1) ?? vers[0] ?? ''
        setTargetChoice(pick)
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [repoId, dep])

  const target = useMemo(() => {
    if (targetChoice === MANUAL) return manualTarget.trim()
    return targetChoice
  }, [targetChoice, manualTarget])

  const dir: Direction | null = useMemo(() => {
    if (!current || !target) return null
    return computeDirection(current, target)
  }, [current, target])

  const targetValid = useMemo(() => {
    if (!current) return false
    if (targetChoice === MANUAL) return isValidManualTarget(manualTarget, current)
    return Boolean(targetChoice) && dir !== 'same'
  }, [current, targetChoice, manualTarget, dir])

  const shownChecks = useMemo(() => conditionalChecks(availableChecks), [availableChecks])

  const canReview = Boolean(repoId && baseBranch && dep && current && targetValid)

  const toggles = useMemo<CheckToggles>(() => {
    const enabled = new Set(shownChecks.filter((c) => checks[c]))
    return {
      pytest: enabled.has('pytest'),
      typecheck: enabled.has('typecheck'),
      static: enabled.has('static'),
      lint: enabled.has('lint'),
      format: enabled.has('format'),
      add_tests: addTests,
      c_strict: false,
      available_checks: shownChecks,
    }
  }, [shownChecks, checks, addTests])

  const onConfirm = useCallback(async () => {
    if (!repoId || !baseBranch || !dep || !current || !target || !dir || dir === 'same') return
    setShowModal(false)
    setError(null)
    setBusy(true)
    try {
      const run = await startRun({
        repo_id: repoId,
        dep,
        to_version: target,
        from_version: current,
        direction: dir,
        confirm_direction: true,
        confirmation: { dep, from_version: current, to_version: target, direction: dir },
        toggles,
        add_tests: addTests,
        base_branch: baseBranch,
      })
      setStarted(run.run_id)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }, [repoId, dep, current, target, dir, toggles, addTests])

  return (
    <main className="app">
      <h1>UpgradePilot</h1>
      <p className="subtitle">Upgrade or downgrade one dependency in a local Python <code>uv</code> project.</p>

      <section className="panel" aria-label="Repository">
        <label htmlFor="repo-path">Repo path</label>
        <div className="row">
          <input
            id="repo-path"
            type="text"
            value={repoPath}
            placeholder="/path/to/local/uv/project"
            onChange={(e) => setRepoPath(e.target.value)}
          />
          <button type="button" onClick={onInspect} disabled={!repoPath.trim() || busy}>
            Inspect
          </button>
          <label style={{ marginLeft: 12 }}>
            <input
              id="mono-repo"
              type="checkbox"
              checked={monoRepo}
              onChange={(e) => setMonoRepo(e.target.checked)}
            />
            &nbsp;Mono repo
          </label>
        </div>
        {repoId && repoInfo && (
          <p className="hint">
            ✓ uv project (git, clean working tree):
            <code>{repoName}</code>
            {repoInfo.mono_repo && (
              <span>
                &nbsp;→ using sub-repo: <code>{repoInfo.sub_repo_path}</code>
              </span>
            )}
          </p>
        )}
      </section>

      {repoId && (
        <section className="panel" aria-label="Selection">
          <label htmlFor="base-branch">Base branch</label>
          <select
            id="base-branch"
            aria-label="Base branch"
            value={baseBranch}
            onChange={(e) => setBaseBranch(e.target.value)}
          >
            <option value="" disabled>
              Choose a base branch…
            </option>
            {branches.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>

          <label htmlFor="library">Library</label>
          <select
            id="library"
            value={dep}
            onChange={(e) => {
              setDep(e.target.value)
              setCurrent(null)
              setVersions([])
              setTargetChoice('')
              setManualTarget('')
            }}
          >
            <option value="" disabled>
              Choose a dependency…
            </option>
            {libraries.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>

          {dep && (
            <p className="hint" aria-label="Current version">
              Current version: <strong>{current ?? '…'}</strong>
            </p>
          )}

          {dep && (
            <>
              <label htmlFor="target">Target version</label>
              <select
                id="target"
                value={targetChoice}
                onChange={(e) => setTargetChoice(e.target.value)}
              >
                <option value="" disabled>
                  Choose a target…
                </option>
                {versions.map((v) => (
                  <option key={v} value={v}>
                    {v}
                    {v === current ? ' (current)' : ''}
                  </option>
                ))}
                <option value={MANUAL}>Manual entry…</option>
              </select>

              {targetChoice === MANUAL && (
                <>
                  <label htmlFor="manual-target">Manual version</label>
                  <input
                    id="manual-target"
                    type="text"
                    value={manualTarget}
                    placeholder="e.g. 2.0.0"
                    onChange={(e) => setManualTarget(e.target.value)}
                    aria-invalid={manualTarget.trim() !== '' && !isValidManualTarget(manualTarget, current ?? '')}
                  />
                  {manualTarget.trim() !== '' && current && !isValidManualTarget(manualTarget, current) && (
                    <p className="error" role="alert">
                      Enter a valid version different from current ({current}).
                    </p>
                  )}
                </>
              )}

              {checksWarning && (
                <p className="error" role="alert">
                  {checksWarning}
                </p>
              )}
              <fieldset className="toggles">
                <legend>Checks</legend>
                <label>
                  <input
                    type="checkbox"
                    aria-label="Add tests"
                    checked={addTests}
                    onChange={(e) => setAddTests(e.target.checked)}
                  />
                  Add tests (new test files only)
                </label>
                {shownChecks.map((c) => (
                  <label key={c}>
                    <input
                      type="checkbox"
                      aria-label={c}
                      checked={checks[c]}
                      onChange={(e) => setChecks((prev) => ({ ...prev, [c]: e.target.checked }))}
                    />
                    {c}
                  </label>
                ))}
              </fieldset>

              <button type="button" className="primary" disabled={!canReview} onClick={() => setShowModal(true)}>
                Review
              </button>
              {dir === 'same' && targetChoice && !(targetChoice === MANUAL && !manualTarget.trim()) && (
                <p className="error">Target equals current version; choose a different version.</p>
              )}
            </>
          )}
        </section>
      )}

      {started && <RunView runId={started} />}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {showModal && repoId && dep && current && target && dir && (
        <ConfirmationModal
          dep={dep}
          fromVersion={current}
          toVersion={target}
          direction={dir}
          onConfirm={onConfirm}
          onCancel={() => setShowModal(false)}
        />
      )}
    </main>
  )
}

export default App
