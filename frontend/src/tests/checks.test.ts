import { describe, expect, it } from 'vitest'
import { conditionalChecks } from '../lib/checks'

describe('conditionalChecks', () => {
  it('shows no checks when discovery data is absent', () => {
    expect(conditionalChecks(undefined)).toEqual([])
    expect(conditionalChecks(null)).toEqual([])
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
