/** Version comparison mirroring backend `app.uv.versions._compare`. */
export type Direction = 'upgrade' | 'downgrade' | 'same'

function vkey(version: string): number[] {
  const afterEpoch = version.split('+', 1)[0].split('!').pop() ?? ''
  const parts: number[] = []
  for (const token of afterEpoch.split(/[.\-_]/)) {
    const m = /^(\d+)/.exec(token)
    if (!m) break
    parts.push(Number.parseInt(m[1], 10))
  }
  return parts.length ? parts : [0]
}

export function compareVersions(left: string, right: string): number {
  const a = vkey(left)
  const b = vkey(right)
  const width = Math.max(a.length, b.length)
  for (let i = 0; i < width; i++) {
    const x = a[i] ?? 0
    const y = b[i] ?? 0
    if (x < y) return -1
    if (x > y) return 1
  }
  return 0
}

export function direction(fromVersion: string, toVersion: string): Direction {
  const cmp = compareVersions(fromVersion, toVersion)
  if (cmp > 0) return 'downgrade'
  if (cmp < 0) return 'upgrade'
  return 'same'
}
