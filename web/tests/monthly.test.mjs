import assert from 'node:assert/strict'
import test from 'node:test'
import { parseReport, seriesFor } from '../src/monthly.js'

const month = (month, login, commits) => ({ month, login, commits, prs: 0, issues: 0, reviews: 0 })
const repos = [
  { name: 'org/one', truncated: false, months: [month('2026-01', 'Dev', 2), month('2026-03', null, 1)] },
  { name: 'org/two', truncated: false, months: [month('2026-01', 'dev', 3), month('2025-12', 'dev', 8)] },
]

test('filters accounts and repositories, fills empty months and excludes future months', () => {
  const counts = (which, login) => seriesFor(which, login, '2026', '2026-03').map(row => row.total)
  assert.deepEqual(counts(repos, '*'), [5, 0, 1])
  assert.deepEqual(counts(repos, 'dev'), [5, 0, 0])
  assert.deepEqual(counts(repos.slice(0, 1), 'dev'), [2, 0, 0])
  assert.deepEqual(counts(repos, ''), [0, 0, 1])
})

test('rejects invalid months or counts before displaying a report', () => {
  const read = repositories => parseReport(JSON.stringify({ version: 1, generated_at: '2026-03-01T00:00:00Z', repositories }))
  assert.equal(read(repos).repositories.length, 2)
  for (const invalid of [month('2026-13', 'dev', 1), month('2026-02', null, -1)]) {
    assert.throws(() => read([{ ...repos[0], months: [invalid] }]))
  }
})
