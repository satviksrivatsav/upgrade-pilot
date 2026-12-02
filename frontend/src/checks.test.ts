import { describe, expect, it } from 'vitest'
import { ALL_CHECKS, conditionalChecks } from './checks'

describe('conditionalChecks', () => {
  it('shows all known checks when discovery data is absent', () => {
    expect(conditionalChecks(undefined)).toEqual(ALL_CHECKS)
    expect(conditionalChecks(null)).toEqual(ALL_CHECKS)
  })

  it('shows only checks present in the repo', () => {
    expect(conditionalChecks(['pytest', 'lint'])).toEqual(['pytest', 'lint'])
  })

  it('hides checks that are not detected', () => {
    expect(conditionalChecks(['pytest'])).not.toContain('format')
    expect(conditionalChecks([])).toEqual([])
  })

  it('ignores unknown tool names', () => {
    expect(conditionalChecks(['pytest', 'cargo'])).toEqual(['pytest'])
  })
})
