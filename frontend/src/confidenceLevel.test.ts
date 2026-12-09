import { describe, expect, it } from 'vitest'
import { confidenceLevel } from './confidenceLevel.ts'

const read = (confidence: number) => ({ value: 'x', confidence, method: 'rule' as const })

describe('confidence ranges per field', () => {
  it('asks more of amounts than of a document type', () => {
    expect(confidenceLevel(read(0.8), false, 'total').key).toBe('check')
    expect(confidenceLevel(read(0.8), false, 'doc_type').key).toBe('safe')
    expect(confidenceLevel(read(0.65), false, 'total').key).toBe('doubt')
    expect(confidenceLevel(read(0.65), false, 'category').key).toBe('check')
    expect(confidenceLevel(read(0.8), true, 'total').key).toBe('safe')
  })
})
