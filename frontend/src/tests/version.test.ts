import { describe, expect, it } from 'vitest'
import { compareVersions, direction } from '../lib/version'

describe('compareVersions', () => {
  it('orders numeric dotted versions', () => {
    expect(compareVersions('1.2.3', '1.2.4')).toBe(-1)
    expect(compareVersions('1.2.4', '1.2.3')).toBe(1)
    expect(compareVersions('1.2.3', '1.2.3')).toBe(0)
  })

  it('pads missing segments with zero', () => {
    expect(compareVersions('1.2', '1.2.0')).toBe(0)
    expect(compareVersions('1.2', '1.2.1')).toBe(-1)
    expect(compareVersions('2', '1.9.9')).toBe(1)
  })

  it('handles build metadata and epochs', () => {
    expect(compareVersions('1.0.0+build', '1.0.0')).toBe(0)
    expect(compareVersions('1!1.0', '1.0')).toBe(0)
  })

  it('treats non-numeric leading tokens conservatively', () => {
    expect(compareVersions('notaversion', 'notaversion')).toBe(0)
  })
})

describe('direction', () => {
  it('upgrade when target is newer', () => {
    expect(direction('1.0.0', '1.1.0')).toBe('upgrade')
  })
  it('downgrade when target is older', () => {
    expect(direction('1.1.0', '1.0.0')).toBe('downgrade')
  })
  it('same when equal', () => {
    expect(direction('1.0.0', '1.0.0')).toBe('same')
  })
})
