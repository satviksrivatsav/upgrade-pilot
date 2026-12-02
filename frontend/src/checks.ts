/** Conditional check toggles; shown only for tools detected in the repo. */
export type CheckKind = 'pytest' | 'typecheck' | 'static' | 'lint' | 'format'

export const ALL_CHECKS: CheckKind[] = ['pytest', 'typecheck', 'static', 'lint', 'format']

export interface CheckToggles {
  pytest: boolean
  typecheck: boolean
  static: boolean
  lint: boolean
  format: boolean
  add_tests: boolean
  c_strict: boolean
  available_checks: CheckKind[]
}

export function conditionalChecks(available?: readonly string[] | null): CheckKind[] {
  if (available == null) return [...ALL_CHECKS]
  return ALL_CHECKS.filter((c) => available.includes(c))
}
